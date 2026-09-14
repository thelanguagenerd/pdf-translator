from __future__ import annotations

import logging
import os
import subprocess
from typing import List

from .models import Block
from .jobs import JOBS_DIR

logger = logging.getLogger("pdf_translator.latex_build")

def sanitize_for_latex(text: str) -> str:
    if not text:
        return ""

    replacements = {
        "−": "-",
        "–": "-",
        "—": "-",
        "…": "...",
        "Σ": r"\ensuremath{\Sigma}",
        "\u202f": " ",
        "\xa0": " ",
        "\u2009": " ",      # thin space
        "\u2003": " ",      # em space
        "₀": r"$_0$",       # subscript zero
        "≤": r"\ensuremath{\leq}",
    }

    replacements.update({
        "\\": r"\textbackslash{}", "{": r"\{", "}": r"\}",
        "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#",
        "_": r"\_", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}",
    })
    return "".join(replacements.get(char, char) for char in text)


def _babel_for_language(target_language: str) -> str:
    if not target_language:
        return "english"

    lang = target_language.lower()

    if lang.startswith("de"):
        return "ngerman"
    if lang.startswith("en"):
        return "english"
    if lang.startswith("fr"):
        return "french"
    if lang.startswith("es"):
        return "spanish"
    if lang.startswith("it"):
        return "italian"

    if lang.startswith("ja") or lang.startswith("jp"):
        return "english"
    if lang.startswith("zh") or lang.startswith("cn") or lang.startswith("ch"):
        return "english"

    return "english"


def _needs_cjk(target_language: str) -> tuple[bool, str]:
    lang = (target_language or "").lower()

    if lang.startswith("ja") or lang.startswith("jp"):
        return True, "min"

    if lang.startswith("zh") or lang.startswith("cn") or lang.startswith("ch"):
        return True, "gbsn"

    return False, ""


def render_latex(
    job_id: str,
    blocks: List[Block],
    target_language: str = "de",
    source_language: str | None = None,
) -> str:
    babel_lang = _babel_for_language(target_language)
    use_cjk, cjk_font = _needs_cjk(target_language)

    preamble = rf"""\documentclass[11pt]{{article}}
\usepackage[utf8]{{inputenc}}
\usepackage[T1]{{fontenc}}
\usepackage{{lmodern}}
\usepackage{{amsmath,amssymb}}
\usepackage{{geometry}}
\geometry{{margin=2cm}}
\usepackage[{babel_lang}]{{babel}}
\usepackage{{graphicx}}
\usepackage{{booktabs}}
\usepackage{{float}}
\usepackage{{caption}}

"""

    if use_cjk:
        preamble += "\\usepackage{CJKutf8}\n"

    if use_cjk:
        document_begin = rf"""\begin{{document}}
\begin{{CJK}}{{UTF8}}{{{cjk_font}}}
"""
        document_end = r"""\end{CJK}
\end{document}
"""
    else:
        document_begin = r"""\begin{document}
"""
        document_end = r"""\end{document}
"""

    body_parts: list[str] = []

    for idx, block in enumerate(blocks):
        raw_text = block.translated_latex or block.content or ""
        safe_text = (raw_text if block.translated_latex or block.element_type == "image_placeholder"
                     else sanitize_for_latex(raw_text))

        used_translation = (
            bool(block.translated_latex)
            and (block.translated_latex != (block.content or ""))
        )

        block_header = (
            f"% Block from page {block.page}, job {job_id}, index {idx}, "
            f"used_translation={used_translation}, element_type={block.element_type}\n"
        )

        wrapped_text = safe_text

        if block.element_type == "figure_caption":
            wrapped_text = (
                f"\\begin{{figure}}[h!]\n\\centering\n"
                f"\\caption{{{safe_text}}}\n\\end{{figure}}\n"
            )
        elif block.element_type == "table_content":
            wrapped_text = (
                f"\\begin{{table}}[h!]\n\\centering\n{safe_text}\n\\end{{table}}\n"
            )
        elif block.element_type == "image_placeholder":
            wrapped_text = safe_text

        body_parts.append(block_header + wrapped_text + "\n")

    body = "\n".join(body_parts)

    logger.info(
        "render_latex: built LaTeX for job %s (blocks=%d, target_language=%s)",
        job_id,
        len(blocks),
        target_language,
    )

    return preamble + document_begin + body + document_end


def build_and_compile(
    job_id: str,
    blocks: List[Block],
    target_language: str = "de",
    source_language: str | None = None,
) -> None:
    job_dir = JOBS_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    latex_source = render_latex(
        job_id=job_id,
        blocks=blocks,
        target_language=target_language,
        source_language=source_language,
    )

    tex_path = job_dir / "main.tex"
    with tex_path.open("w", encoding="utf-8") as f:
        f.write(latex_source)

    logger.info("[latex_build] main.tex written to %s", tex_path)

    pdf_path = job_dir / "main.pdf"
    pdf_path.unlink(missing_ok=True)
    cmd = ["pdflatex", "-no-shell-escape", "-halt-on-error", "-interaction=nonstopmode", "main.tex"]
    env = dict(os.environ, openin_any="p", openout_any="p")
    try:
        for _ in range(2):
            subprocess.run(cmd, cwd=job_dir, check=True, timeout=120,
                           capture_output=True, env=env)
        if not pdf_path.is_file() or pdf_path.stat().st_size == 0:
            raise RuntimeError("LaTeX did not produce a PDF.")
        logger.info("[latex_build] pdflatex finished successfully for job %s", job_id)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, FileNotFoundError) as exc:
        pdf_path.unlink(missing_ok=True)
        if isinstance(exc, FileNotFoundError):
            raise RuntimeError("pdflatex is not installed or is not on PATH.") from exc
        if isinstance(exc, subprocess.TimeoutExpired):
            raise RuntimeError("LaTeX compilation timed out.") from exc
        raise RuntimeError("LaTeX compilation failed. Check main.log in the job directory.") from exc
