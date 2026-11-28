from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import List, Optional, Tuple

from langdetect import DetectorFactory, detect
from PyPDF2 import PdfReader

from .models import LANGUAGES, Block

logger = logging.getLogger("pdf_translator.pdf_processing")

# langdetect is randomised by default; make the detected language repeatable.
DetectorFactory.seed = 0

OPENAI_MODEL = "gpt-4.1"

_PLACEHOLDER_TOKEN = "___INLINE_GRAPHIC_PLACEHOLDER___"
_LATEX_PLACEHOLDER = (
    r"\centering\framebox[0.9\linewidth][c]{\huge[GRAPHIC / PLOT POSITION]}\par\vspace{1em}"
)
_REFERENCE_PATTERNS = [
    re.compile(
        r"(siehe|see|refer\s+to|in)\s+(Fig\.|Figure|Abb\.|Abbildung|Plot|Diagramm|Graph)\s+\d+",
        re.IGNORECASE,
    ),
    re.compile(r"(\[graphics\]|\[image\]|\(plot\))", re.IGNORECASE),
]
_CODE_FENCE = re.compile(r"\A\s*```[a-zA-Z]*\n(.*?)\n?```\s*\Z", re.DOTALL)


def _element_type(content: str) -> str:
    lowered = content.lower()
    if lowered.startswith(("figure", "fig.")):
        return "figure_caption"
    if lowered.startswith("table") or content.count("\t") > 2:
        return "table_content"
    return "text"


def _detect_language(blocks: List[Block]) -> str:
    sample = "\n".join(block.content or "" for block in blocks[:3])
    if not sample.strip():
        return "en"
    try:
        return detect(sample)
    except Exception:
        return "en"


def analyze_pdf(pdf_path: Path) -> Tuple[List[Block], str]:
    """Split the PDF text into blocks and detect its language."""
    logger.info("analyze_pdf: reading %s", pdf_path)
    reader = PdfReader(str(pdf_path))
    blocks: List[Block] = []

    for page_number, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""
        # Mark the spot before each figure reference so a placeholder box is drawn there.
        for pattern in _REFERENCE_PATTERNS:
            text = pattern.sub(lambda m: f"\n\n{_PLACEHOLDER_TOKEN}\n\n{m.group(0)}", text)

        for content in text.split("\n\n"):
            content = content.replace("\u2500", "").strip()
            if not content:
                continue
            if content == _PLACEHOLDER_TOKEN:
                block = Block(page=page_number, content=_LATEX_PLACEHOLDER,
                              element_type="image_placeholder")
            else:
                block = Block(page=page_number, content=content,
                              element_type=_element_type(content))
            blocks.append(block)

    detected = _detect_language(blocks)
    logger.info(
        "analyze_pdf: finished (pages=%d, blocks=%d, detected_language=%s)",
        len(reader.pages),
        len(blocks),
        detected,
    )
    return blocks, detected


def _language_name(code: Optional[str]) -> str:
    if not code:
        return "the source language"
    language = LANGUAGES.get(code.lower())
    return language.name if language else code


def _task_description(element_type: str, source: str, target: str) -> str:
    if element_type == "figure_caption":
        return f"""\
- This is a figure caption. Translate it from {source} to {target}.
- Keep the leading label such as "Figure 1:" or "Fig. 3.2." exactly as it is and
  translate only the descriptive text that follows."""
    if element_type == "table_content":
        return f"""\
- This is table content, possibly with a title or caption. Translate it from {source} to {target}.
- Keep the rows and columns exactly as they are and translate only the text in
  headers, cells and notes."""
    return f"""\
- Translate the text from {source} to {target}.
- The text was extracted from a PDF that may have two columns per page. Keep the
  reading order and the structure of the original: titles, headings, abstract,
  sections, subsections and paragraphs stay separate and in the same order.
- Put every mathematical or physical equation on its own line.
- Replace non-breaking and other special spaces with normal spaces, and use
  correct spelling, including umlauts and accents.
- Break up overlong lines so that nothing runs past the page margins.
- Do not add comments before or after the translation.
- Do not insert placeholders for graphics or images."""


def _build_prompt(block: Block, source_language: Optional[str], target_language: str) -> str:
    target = _language_name(target_language)
    task = _task_description(block.element_type, _language_name(source_language), target)
    return f"""You are a professional scientific translator.

Task:
{task}
- Return only a LaTeX fragment, without Markdown fences or a document preamble.
- Escape LaTeX special characters in prose. Use LaTeX, never Markdown, for tables.
- Keep all LaTeX math segments exactly as they are.
- Outside of math, write fluent, natural scientific {target}.

Text to translate:
\"\"\"
{block.content}
\"\"\"
"""


def _strip_code_fence(text: str) -> str:
    match = _CODE_FENCE.match(text)
    return match.group(1) if match else text


def translate_blocks(
    blocks: List[Block],
    *,
    source_language: Optional[str],
    target_language: str,
    use_openai: bool,
    openai_api_key: Optional[str],
) -> List[Block]:
    """Return the blocks with ``translated_latex`` filled in by OpenAI."""
    if not use_openai:
        logger.info("translate_blocks: translation disabled, returning original blocks")
        return blocks
    if not openai_api_key or not openai_api_key.strip():
        raise RuntimeError("An API key is required for translation.")

    # Imported here so that the app starts quickly when translation is not used.
    from openai import OpenAI

    logger.info(
        "translate_blocks: translating %d blocks from %s to %s",
        len(blocks),
        source_language,
        target_language,
    )
    client = OpenAI(api_key=openai_api_key)
    translated: List[Block] = []

    for idx, block in enumerate(blocks):
        content = block.content or ""
        if not content.strip():
            translated.append(block)
            continue
        if block.element_type == "image_placeholder":
            translated.append(block.model_copy(update={"translated_latex": content}))
            continue

        try:
            completion = client.chat.completions.create(
                model=OPENAI_MODEL,
                messages=[{
                    "role": "user",
                    "content": _build_prompt(block, source_language, target_language),
                }],
            )
            choice = completion.choices[0]
            out_text = _strip_code_fence(choice.message.content or "")
            if not out_text.strip() or choice.finish_reason != "stop":
                raise RuntimeError("The translation was empty or incomplete.")
        except Exception as exc:
            logger.exception(
                "translate_blocks: OpenAI error while translating block %d on page %s",
                idx,
                block.page,
            )
            msg = str(exc)
            if "insufficient_quota" in msg or "You exceeded your current quota" in msg:
                raise RuntimeError(
                    "OpenAI API: insufficient quota – please check your plan and billing details."
                ) from exc
            raise RuntimeError(
                f"Translation failed for block {idx + 1} on page {block.page}. Please retry."
            ) from exc

        translated.append(block.model_copy(update={"translated_latex": out_text}))

    logger.info("translate_blocks: finished (blocks=%d)", len(translated))
    return translated
