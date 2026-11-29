from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .config import BASE_DIR, get_settings
from .db import SessionLocal
from .routers import (
    analytics, assignments, auth, campaigns, courses, employees, followups, imports, integrations, jobs, leads,
    outreach, students,
)
from .seed import init_db, seed

settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    Path(settings.storage_dir).mkdir(parents=True, exist_ok=True)
    init_db()
    with SessionLocal() as db:
        seed(db)
    yield


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description="Azizly Sales, Course Marketing, Student CRM & Lead Distribution Platform API. "
                "Interactive docs at /docs, OpenAPI schema at /openapi.json.",
    lifespan=lifespan,
)
app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
                   allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

for r in (auth, students, imports, courses, leads, employees, assignments, campaigns, followups, jobs,
          integrations, analytics, outreach):
    app.include_router(r.router)


@app.get("/api/health", tags=["health"])
def health():
    return {"status": "ok", "email_mode": settings.email_mode, "whatsapp_mode": settings.whatsapp_mode,
            "background": f"celery ({settings.broker_url.split(':', 1)[0]})" if settings.broker_url else "in-process (eager)"}


# Serve the built React app (frontend/dist) when present - single container deployment.
_dist = BASE_DIR.parent / "frontend" / "dist"
if not _dist.exists():
    _dist = BASE_DIR / "static"
if _dist.exists():
    app.mount("/assets", StaticFiles(directory=_dist / "assets"), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str):
        f = _dist / full_path
        if full_path and f.is_file():
            return FileResponse(f)
        return FileResponse(_dist / "index.html")
