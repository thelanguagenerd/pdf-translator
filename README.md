# PDF Translator

A local FastAPI app that extracts PDF text, optionally translates it with OpenAI,
and rebuilds it as a LaTeX PDF. Python 3.10+ is required.

## Setup

Windows PowerShell, from this repository:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Alternatively, `windows_installation.ps1` performs the first two steps.
On Linux/macOS run `bash linux_MacOS_Installation.sh`, then:

```sh
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000. The server serves the web interface; do not open
`index.html` directly or serve it on a different port.

PDF generation also requires a TeX distribution with `pdflatex` on PATH:
MiKTeX or TeX Live on Windows, TeX Live on Linux, or MacTeX on macOS. Install it
separately using your platform's supported installation procedure. The setup
scripts install Python dependencies only and do not change system settings.
Required LaTeX packages include lmodern, amsmath, amssymb, geometry, babel (and
the chosen language), graphicx, booktabs, float, and caption. Japanese/Chinese
also require CJKutf8 and the min/gbsn fonts, respectively.

## Usage and API

Choose a PDF up to 20 MiB and a target language. Translation requires checking
the translation option and providing an OpenAI API key. Extracted text is sent
to OpenAI using the existing gpt-4.1 model. Without translation enabled, the
app only rebuilds the source text; it does not translate it.

- `POST /upload`: multipart fields `pdf`, `target_language`, `use_openai`,
  `openai_api_key`; returns `{ "job": { "job_id": "...", ... } }`.
- `GET /job/{job_id}`: status and progress.
- `GET /job/{job_id}/pdf`: output, available only for completed jobs.

## Tests

Activate your virtual environment and run:

```sh
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
node --test tests/frontend.test.cjs
```

The tests use fake OpenAI responses and compiler processes, so they need no API
key or TeX installation. They do not verify real translation quality or rendered
PDF layout. Node.js is needed only for the frontend tests.
If your execution environment blocks Node's child-process test isolation, use
`node --test --test-isolation=none tests/frontend.test.cjs` with a current Node.js.

## Limitations

- Text extraction uses PyPDF2 and paragraph heuristics. OCR, original figures,
  reliable table reconstruction, multi-column reading order, and exact layout
  preservation are not implemented. Image references can create placeholders.
- Raw PDF text is escaped for LaTeX, and common Greek letters, math symbols and
  ligatures are converted. Other scripts (for example Cyrillic, or Chinese and
  Japanese text with a non-CJK target language) and invalid model output still
  fail compilation; the job message then quotes the first LaTeX error.
- Jobs live in memory. Restarting the server loses job status; use one server
  worker. Uploads, LaTeX sources, and outputs remain in `data/jobs/` until removed.
- This is a local, trusted-input tool, not a public or multi-user service. It has
  no authentication, durable queue, total upload-storage quota, or concurrency
  limit. The upload limit is checked after multipart parsing; it is not an
  ingress request-size limit. Keep it bound to 127.0.0.1.
- The compiler uses a timeout, disables shell escape, and requests restricted
  file access. These settings are not an OS sandbox; do not process untrusted
  documents without additional isolation.

The repository's LICENSE is CC0-1.0. The existing interface footer contains
conflicting non-commercial wording; the maintainer should resolve that wording.
