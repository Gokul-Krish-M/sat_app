from fastapi import FastAPI

from app.api import admin, attendance, auth, reports
from app.core.config import get_settings

_settings = get_settings()  # fails fast on a missing/weak JWT_SECRET
_docs = _settings.enable_docs

# API docs list every endpoint and field; only exposed when ENABLE_DOCS=true.
app = FastAPI(
    title="Attendance API",
    version="1.1.0",
    docs_url="/docs" if _docs else None,
    redoc_url="/redoc" if _docs else None,
    openapi_url="/openapi.json" if _docs else None,
)

app.include_router(auth.router)
app.include_router(attendance.router)
app.include_router(admin.router)
app.include_router(reports.router)


@app.get("/health", tags=["meta"])
def health() -> dict:
    return {"ok": True}
