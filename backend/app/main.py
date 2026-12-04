from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .config import BASE_DIR, get_settings, production_problems
from .db import SessionLocal
from .routers import (
    analytics, assignments, auth, campaigns, courses, email_tracking, employees, followups, imports, integrations,
    internal, jobs, lead_sheets, leads, outbox, outreach, students,
)
from .seed import init_db, seed

settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    problems = production_problems(settings)
    if problems:  # refuse to start a public server with unsafe settings
        raise RuntimeError("Unsafe production settings:\n- " + "\n- ".join(problems))
    Path(settings.storage_dir).mkdir(parents=True, exist_ok=True)
    init_db()
    with SessionLocal() as db:
        seed(db)
    stops = []
    if settings.run_background_jobs:  # on Cloud Run, Cloud Scheduler calls /api/internal/cron/* instead
        from .services.mergo_sheets import start_background_sync
        stops.append(start_background_sync())  # reads linked Mergo sheets every few minutes
        from .services import email_jobs
        stops.append(email_jobs.start())  # Gmail replies/bounces, watch renewal, 9 AM daily report
    yield
    for stop in stops:
        if stop:
            stop.set()


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description="Azisly.ai Sales, Course Marketing, Student CRM & Lead Distribution Platform API. "
                "Interactive docs at /docs, OpenAPI schema at /openapi.json.",
    lifespan=lifespan,
)
app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
                   allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

@app.middleware("http")
async def clear_outdated_app_cache(request, call_next):
    """Browsers may hold copies of the app saved before index.html was served with no-cache. Those old copies
    don't send X-App-Client; telling them to clear their HTTP cache makes the next reload load the current app."""
    response = await call_next(request)
    if request.url.path.startswith("/api/auth/") and not request.headers.get("x-app-client"):
        response.headers["Clear-Site-Data"] = '"cache"'
    return response


for r in (auth, students, imports, courses, leads, employees, assignments, campaigns, followups, jobs,
          integrations, analytics, outreach, outbox, email_tracking, internal, lead_sheets):
    app.include_router(r.router)


@app.get("/api/health", tags=["health"])
def health():
    return {"status": "ok", "test_mode": not settings.allow_real_sending,
            "email_mode": settings.effective_email_mode, "whatsapp_mode": settings.effective_whatsapp_mode,
            "background": f"celery ({settings.broker_url.split(':', 1)[0]})" if settings.broker_url else "in-process (eager)"}


# Serve the built React app (frontend/dist) when present - single container deployment.
_dist = BASE_DIR.parent / "frontend" / "dist"
if not _dist.exists():
    _dist = BASE_DIR / "static"
if _dist.exists():
    app.mount("/assets", StaticFiles(directory=_dist / "assets"), name="assets")

    _dist_root = _dist.resolve()

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(404, "Not found")  # unknown API routes must not fall back to the web page
        if full_path:
            f = (_dist_root / full_path).resolve()
            # Only serve real files INSIDE the frontend build (blocks ../ path traversal to .env, databases...)
            if f.is_relative_to(_dist_root) and f.is_file():
                return FileResponse(f)
        # no-cache: browsers always re-check the page, so users get new versions right after an update
        return FileResponse(_dist_root / "index.html", headers={"Cache-Control": "no-cache"})
