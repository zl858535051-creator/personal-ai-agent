# Backend

FastAPI service for the Personal AI Agent.

Supported runtime: Python 3.12.x. The repository root `.python-version`
records the patch version used for validation.

## Run

```bash
cd backend
python -m venv .venv
.venv\Scripts\activate
# requirements.txt automatically applies the validated constraints.txt.
pip install -r requirements.txt
copy .env.example .env
uvicorn app.main:app --reload
```

Open `http://localhost:8000/docs` for API documentation.

## Test

```bash
# Includes runtime dependencies and applies constraints.txt.
pip install -r requirements-dev.txt
python -B -m pytest
```

ChromaDB is optional for local MVP usage because the vector layer has a JSON
fallback. Install it separately when your Python environment can build or
download `chroma-hnswlib`:

```bash
pip install -r requirements-vector.txt
```
