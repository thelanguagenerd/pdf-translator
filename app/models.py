from __future__ import annotations

from enum import Enum
from typing import NamedTuple, Optional

from pydantic import BaseModel, Field


class Language(NamedTuple):
    name: str
    babel: str
    cjk_font: Optional[str] = None


# Target languages by the code the API accepts. "cn" is kept as an alias of "zh".
LANGUAGES = {
    "de": Language("German", "ngerman"),
    "en": Language("English", "english"),
    "fr": Language("French", "french"),
    "es": Language("Spanish", "spanish"),
    "it": Language("Italian", "italian"),
    "ja": Language("Japanese", "english", "min"),
    "zh": Language("Chinese", "english", "gbsn"),
    "cn": Language("Chinese", "english", "gbsn"),
}


class JobStatus(str, Enum):
    queued = "queued"
    analyzing = "analyzing"
    translating = "translating"
    latex_build = "latex_build"
    done = "done"
    error = "error"


class Block(BaseModel):
    """A piece of text extracted from one PDF page."""

    page: int
    content: Optional[str] = None
    translated_latex: Optional[str] = None
    element_type: str = Field(
        "text",
        description="One of: text, figure_caption, table_content, image_placeholder.",
    )


class JobInfo(BaseModel):
    """Job state returned by the API."""

    job_id: str
    status: JobStatus
    progress: int = Field(0, ge=0, le=100, description="Progress in percent.")
    message: Optional[str] = Field(None, description="Status or error text.")
    target_language: str = "de"
    use_openai: bool = False
    openai_api_key_set: bool = False
