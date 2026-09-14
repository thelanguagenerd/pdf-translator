from __future__ import annotations

import logging
from typing import Optional
from uuid import UUID

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .jobs import (
    BASE_DIR,
    JOBS_DIR,
    create_job,
    get_job,
    start_job_thread,
    update_job,
)
from .models import JobInfo, JobStatus

logger = logging.getLogger("pdf_translator.main")
if not logging.getLogger().hasHandlers():
    logging.basicConfig(level=logging.INFO)

app = FastAPI(title="PDF Translator")

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
SUPPORTED_LANGUAGES = {"de", "en", "fr", "es", "it", "ja", "cn", "zh"}


@app.get("/", include_in_schema=False)
async def index():
    return FileResponse(BASE_DIR / "index.html", media_type="text/html")


class UploadResponse(BaseModel):
    job: JobInfo


@app.post("/upload", response_model=UploadResponse)
async def upload_pdf(
    pdf: UploadFile = File(...),
    target_language: str = Form("de"),
    use_openai: bool = Form(False),
    openai_api_key: Optional[str] = Form(None),
):
    if not (pdf.filename or "").lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are supported.")
    if target_language not in SUPPORTED_LANGUAGES:
        raise HTTPException(status_code=400, detail="Unsupported target language.")
    openai_api_key = (openai_api_key or "").strip() or None
    if use_openai and not openai_api_key:
        raise HTTPException(status_code=400, detail="An API key is required for translation.")

    contents = bytearray()
    try:
        while chunk := await pdf.read(64 * 1024):
            contents.extend(chunk)
            if len(contents) > MAX_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail="PDF must be at most 20 MiB.")
    finally:
        await pdf.close()
    if not contents.startswith(b"%PDF-"):
        raise HTTPException(status_code=400, detail="The uploaded file is not a PDF.")

    logger.info(
        "Upload received: filename=%s, target_language=%s, use_openai=%s, api_key_provided=%s",
        pdf.filename,
        target_language,
        use_openai,
        bool(openai_api_key),
    )

    job = create_job(
        target_language=target_language,
        use_openai=use_openai,
        openai_api_key=openai_api_key,
    )

    job_dir = JOBS_DIR / job.job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    pdf_path = job_dir / "original.pdf"
    try:
        pdf_path.write_bytes(contents)
        start_job_thread(
            job_id=job.job_id,
            pdf_path=pdf_path,
            target_language=target_language,
            use_openai=use_openai,
            openai_api_key=openai_api_key,
        )
    except Exception:
        logger.exception("Could not start job %s", job.job_id)
        update_job(job.job_id, status=JobStatus.error, progress=100, message="Could not start processing.")
        raise HTTPException(status_code=500, detail="Could not start processing.")

    return UploadResponse(job=job)


@app.get("/job/{job_id}", response_model=JobInfo)
async def job_status(job_id: UUID):
    try:
        return get_job(str(job_id))
    except KeyError:
        raise HTTPException(status_code=404, detail="Job not found")


@app.get("/job/{job_id}/pdf")
async def download_result(job_id: UUID):
    try:
        job = get_job(str(job_id))
    except KeyError:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.done:
        raise HTTPException(status_code=409, detail="Result is not ready.")
    job_dir = JOBS_DIR / str(job_id)
    pdf_path = job_dir / "main.pdf"
    if not pdf_path.exists():
        raise HTTPException(status_code=404, detail="Result PDF not found")
    logger.info("Serving result PDF for job %s from %s", job_id, pdf_path)
    return FileResponse(
        str(pdf_path),
        media_type="application/pdf",
        filename="translated.pdf",
    )
