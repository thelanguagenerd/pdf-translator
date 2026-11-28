from __future__ import annotations

import logging
import os
import subprocess
import unicodedata
from typing import List

from .jobs import JOBS_DIR
from .models import LANGUAGES, Block

logger = logging.getLogger("pdf_translator.latex_build")

_SPECIAL_CHARS = {
    "\\": r"\textbackslash{}",
    "{": r"\{",
    "}": r"\}",
    "&": r"\&",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
    '"': r"\textquotedbl{}",
    # In T1 fonts << and >> are ligatures for guillemets.
    "<": r"\textless{}",
    ">": r"\textgreater{}",
}

_MATH_NAMES = {
    "α": "alpha", "β": "beta", "γ": "gamma", "δ": "delta", "ε": "varepsilon",
    "ζ": "zeta", "η": "eta", "θ": "theta", "ι": "iota", "κ": "kappa",
    "λ": "lambda", "μ": "mu", "ν": "nu", "ξ": "xi", "π": "pi", "ρ": "rho",
    "σ": "sigma", "ς": "varsigma", "τ": "tau", "υ": "upsilon", "φ": "varphi",
    "χ": "chi", "ψ": "psi", "ω": "omega", "ϑ": "vartheta", "ϕ": "phi",
    "ϵ": "epsilon",
    "Γ": "Gamma", "Δ": "Delta", "Θ": "Theta", "Λ": "Lambda", "Ξ": "Xi",
    "Π": "Pi", "Σ": "Sigma", "Υ": "Upsilon", "Φ": "Phi", "Ψ": "Psi",
    "Ω": "Omega",
    "≤": "leq", "≥": "geq", "≠": "neq", "≈": "approx", "≡": "equiv",
    "∼": "sim", "∝": "propto", "∞": "infty", "∂": "partial", "∇": "nabla",
    "∑": "sum", "∏": "prod", "∫": "int", "√": "surd", "∈": "in",
    "∉": "notin", "⊂": "subset", "⊆": "subseteq", "∪": "cup", "∩": "cap",
    "∀": "forall", "∃": "exists", "→": "rightarrow", "←": "leftarrow",
    "↔": "leftrightarrow", "⇒": "Rightarrow", "⇐": "Leftarrow",
    "⇔": "Leftrightarrow", "⋅": "cdot", "∙": "cdot", "∗": "ast",
}

def _math_symbol(latex: str, is_letter: bool = True) -> str:
    symbol = rf"\ensuremath{{{latex}}}"
    # Letters get a group so they stay one argument, as in "\hat x" or "x^a".
    return f"{{{symbol}}}" if is_letter else symbol


# Characters that pdflatex with inputenc/T1 rejects, mapped to LaTeX that works
# in both text and math mode.
_UNICODE_REPLACEMENTS = {
    **{char: _math_symbol(rf"\{name}", char.isalpha()) for char, name in _MATH_NAMES.items()},
    "−": r"\ensuremath{-}",
    "′": r"\ensuremath{'}",
    "″": r"\ensuremath{''}",
    "\ufffd": "?",
}


_SUBSCRIPT_DIGITS = {char: str(digit) for digit, char in enumerate("₀₁₂₃₄₅₆₇₈₉")}
_SUPERSCRIPT_DIGITS = {char: str(digit) for digit, char in enumerate("⁰¹²³⁴⁵⁶⁷⁸⁹")}

# Styles of the Mathematical Alphanumeric Symbols block, by Unicode name.
_MATH_STYLES = (
    ("BOLD", "mathbf"),
    ("DOUBLE-STRUCK", "mathbb"),
    ("FRAKTUR", "mathfrak"),
    ("SCRIPT", "mathcal"),
    ("SANS-SERIF", "mathsf"),
    ("MONOSPACE", "mathtt"),
)


def _math_alphanumeric(char: str) -> str:
    """Keep the style of characters such as a bold math "v"."""
    base = unicodedata.normalize("NFKC", char)
    if base in _MATH_NAMES:
        return _math_symbol(rf"\{_MATH_NAMES[base]}")
    if not base.isascii():
        return base
    name = unicodedata.name(char, "")
    for keyword, command in _MATH_STYLES:
        if keyword in name and (base.isupper() or command not in ("mathbb", "mathcal")):
            return _math_symbol(rf"\{command}{{{base}}}")
    return _math_symbol(base) if base.isalpha() else base


def _replace_unsupported_unicode(text: str) -> str:
    parts: list[str] = []
    idx = 0
    while idx < len(text):
        char = text[idx]
        idx += 1
        # A run of digits is one script; separate ones clash in math mode.
        for digits, operator in ((_SUBSCRIPT_DIGITS, "_"), (_SUPERSCRIPT_DIGITS, "^")):
            if char in digits:
                run = digits[char]
                while idx < len(text) and text[idx] in digits:
                    run += digits[text[idx]]
                    idx += 1
                parts.append(rf"\ensuremath{{{operator}{{{run}}}}}")
                break
        else:
            if char in _UNICODE_REPLACEMENTS:
                parts.append(_UNICODE_REPLACEMENTS[char])
                continue
            category = unicodedata.category(char)
            if category == "Zs" and char != "\xa0":
                parts.append(" ")
            elif category in ("Cc", "Cf") and char not in "\n\t":
                continue
            elif 0x1D400 <= ord(char) <= 0x1D7FF:
                parts.append(_math_alphanumeric(char))
            elif category in ("Ll", "Lu") and ord(char) >= 0xFB00:
                # Ligatures such as "ﬁ" and other presentation forms.
                parts.append(unicodedata.normalize("NFKC", char))
            else:
                parts.append(char)
    return "".join(parts)


def sanitize_for_latex(text: str) -> str:
    """Escape plain text so that LaTeX typesets it literally."""
    if not text:
        return ""
    escaped = "".join(_SPECIAL_CHARS.get(char, char) for char in text)
    return _replace_unsupported_unicode(escaped)


def _language(target_language: str):
    return LANGUAGES.get((target_language or "").lower(), LANGUAGES["en"])


def render_latex(job_id: str, blocks: List[Block], target_language: str = "de") -> str:
    language = _language(target_language)

    # Spanish babel turns << >> and " into quoting commands; switch that off.
    babel_options = language.babel
    if language.babel == "spanish":
        babel_options += ",es-noquoting,es-noshorthands"

    preamble = rf"""\documentclass[11pt]{{article}}
\usepackage[utf8]{{inputenc}}
\usepackage[T1]{{fontenc}}
\usepackage{{lmodern}}
\usepackage{{amsmath,amssymb}}
\usepackage{{geometry}}
\geometry{{margin=2cm}}
\usepackage[{babel_options}]{{babel}}
\usepackage{{graphicx}}
\usepackage{{booktabs}}
\usepackage{{float}}
\usepackage{{caption}}
"""
    document_begin = "\\begin{document}\n"
    document_end = "\\end{document}\n"

    if language.babel == "ngerman":
        # Otherwise babel reads "a as an umlaut and changes the text.
        document_begin += '\\shorthandoff{"}\n'
    if language.cjk_font:
        preamble += "\\usepackage{CJKutf8}\n"
        document_begin += f"\\begin{{CJK}}{{UTF8}}{{{language.cjk_font}}}\n"
        document_end = "\\end{CJK}\n" + document_end

    body_parts: list[str] = []
    for idx, block in enumerate(blocks):
        if block.translated_latex:
            text = _replace_unsupported_unicode(block.translated_latex)
        elif block.element_type == "image_placeholder":
            text = block.content or ""
        else:
            text = sanitize_for_latex(block.content or "")

        if block.element_type == "figure_caption":
            # The text already carries its own "Figure 1:" label.
            text = f"\\begin{{figure}}[h!]\n\\centering\n\\caption*{{{text}}}\n\\end{{figure}}\n"
        elif block.element_type == "table_content":
            text = f"\\begin{{table}}[h!]\n\\centering\n{text}\n\\end{{table}}\n"

        header = (
            f"% Block from page {block.page}, job {job_id}, index {idx}, "
            f"translated={bool(block.translated_latex)}, element_type={block.element_type}\n"
        )
        body_parts.append(header + text + "\n")

    logger.info(
        "render_latex: built LaTeX for job %s (blocks=%d, target_language=%s)",
        job_id,
        len(blocks),
        target_language,
    )
    return preamble + "\n" + document_begin + "\n".join(body_parts) + document_end


def _first_latex_error(output: bytes | None) -> str:
    for line in (output or b"").decode("utf-8", errors="replace").splitlines():
        if line.startswith("!"):
            return line.lstrip("! ").strip()
    return ""


def build_and_compile(job_id: str, blocks: List[Block], target_language: str = "de") -> None:
    job_dir = JOBS_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    tex_path = job_dir / "main.tex"
    tex_path.write_text(render_latex(job_id, blocks, target_language), encoding="utf-8")
    logger.info("[latex_build] main.tex written to %s", tex_path)

    pdf_path = job_dir / "main.pdf"
    pdf_path.unlink(missing_ok=True)
    cmd = ["pdflatex", "-no-shell-escape", "-halt-on-error", "-interaction=nonstopmode", "main.tex"]
    env = dict(os.environ, openin_any="p", openout_any="p")
    try:
        # Two passes so that references and floats settle.
        for _ in range(2):
            subprocess.run(cmd, cwd=job_dir, check=True, timeout=120,
                           capture_output=True, env=env)
    except FileNotFoundError as exc:
        raise RuntimeError("pdflatex is not installed or is not on PATH.") from exc
    except subprocess.TimeoutExpired as exc:
        pdf_path.unlink(missing_ok=True)
        raise RuntimeError("LaTeX compilation timed out.") from exc
    except subprocess.CalledProcessError as exc:
        pdf_path.unlink(missing_ok=True)
        detail = _first_latex_error(exc.stdout)
        raise RuntimeError(
            "LaTeX compilation failed"
            + (f" ({detail})" if detail else "")
            + ". Check main.log in the job directory."
        ) from exc

    if not pdf_path.is_file() or pdf_path.stat().st_size == 0:
        raise RuntimeError("LaTeX did not produce a PDF.")
    logger.info("[latex_build] pdflatex finished successfully for job %s", job_id)
