from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..deps import get_owned, paginate
from ..models import ImportError, ImportJob, ImportRow, User
from ..security import audit, require_manager
from ..services import importer
from ..worker import commit_import_task, stage_import_task

router = APIRouter(prefix="/api/imports", tags=["imports"])
ALLOWED = {".xlsx", ".xlsm", ".csv", ".txt", ".pdf"}


def _job(j: ImportJob) -> dict:
    return {"id": j.id, "original_filename": j.original_filename, "file_type": j.file_type,
            "data_source": j.data_source, "status": j.status, "sheet_name": j.sheet_name,
            "available_sheets": j.available_sheets or [], "source_columns": j.source_columns,
            "column_mapping": j.column_mapping, "stats": j.stats, "log": j.log, "error": j.error,
            "created_at": j.created_at.isoformat() if j.created_at else None,
            "committed_at": j.committed_at.isoformat() if j.committed_at else None,
            "standard_fields": importer.STANDARD_FIELDS + ["first_name", "last_name"]}


@router.post("")
async def upload(request: Request, file: UploadFile = File(...), data_source: str | None = Form(None),
                 sheet_name: str | None = Form(None, description="Excel only: import just this sheet"),
                 user: User = Depends(require_manager), db: Session = Depends(get_db)):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED:
        raise HTTPException(400, f"Unsupported file type '{ext}'. Allowed: .xlsx, .csv, .txt, .pdf")
    max_bytes = get_settings().max_upload_mb * 1024 * 1024
    file.file.seek(0, 2)
    if file.file.tell() > max_bytes:
        raise HTTPException(413, f"File exceeds {get_settings().max_upload_mb} MB")
    file.file.seek(0)
    path = importer.store_upload(user.tenant_id, file.filename, file.file)  # original preserved
    sheets = importer.list_sheets(path)
    resolved = None
    if sheet_name and sheet_name.strip():
        try:
            resolved = importer.resolve_sheet(sheets, sheet_name)
        except ValueError as e:
            raise HTTPException(400, str(e))
    job = ImportJob(tenant_id=user.tenant_id, original_filename=Path(file.filename).name, stored_path=str(path),
                    file_type=ext.lstrip("."), data_source=data_source or Path(file.filename).stem,
                    sheet_name=resolved, available_sheets=sheets, created_by=user.id,
                    log=[f"uploaded {file.filename}" + (f" (sheet '{resolved}')" if resolved else "")])
    db.add(job)
    audit(db, user, "import.upload", "import_job", None, {"filename": file.filename}, request)
    db.commit()
    stage_import_task.delay(job.id)  # extraction + mapping + normalization + duplicate detection
    db.refresh(job)
    return _job(job)


@router.get("")
def list_jobs(user: User = Depends(require_manager), db: Session = Depends(get_db)):
    jobs = db.scalars(select(ImportJob).where(ImportJob.tenant_id == user.tenant_id)
                      .order_by(ImportJob.id.desc()).limit(100)).all()
    return [_job(j) for j in jobs]


@router.get("/{job_id}")
def get_job(job_id: int, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    return _job(get_owned(db, ImportJob, job_id, user))


@router.get("/{job_id}/rows")
def rows(job_id: int, issue: str | None = None, duplicate: str | None = None, action: str | None = None,
         page: int = 1, page_size: int = 50, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    job = get_owned(db, ImportJob, job_id, user)
    q = select(ImportRow).where(ImportRow.import_job_id == job.id)
    if duplicate == "none":  # new students only
        q = q.where(ImportRow.duplicate_type.is_(None))
    elif duplicate == "any":  # every duplicate: already in the CRM or repeated in the file
        q = q.where(ImportRow.duplicate_type.is_not(None))
    elif duplicate:
        q = q.where(ImportRow.duplicate_type == duplicate)
    if action:
        q = q.where(ImportRow.action == action)
    all_rows = db.scalars(q.order_by(ImportRow.row_number)).all()
    if issue:
        all_rows = [r for r in all_rows if issue in (r.issues or [])]
    off, lim = paginate(page, page_size)
    return {"total": len(all_rows), "items": [
        {"id": r.id, "row_number": r.row_number, "raw": r.raw, "data": r.data, "issues": r.issues,
         "duplicate_type": r.duplicate_type, "duplicate_student_id": r.duplicate_student_id, "action": r.action,
         "result": r.result} for r in all_rows[off:off + lim]]}


class MappingIn(BaseModel):
    column_mapping: dict[str, str | None]


@router.post("/{job_id}/mapping")
def remap(job_id: int, body: MappingIn, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    job = get_owned(db, ImportJob, job_id, user)
    if job.status in ("committing", "committed"):
        raise HTTPException(400, "Import already committed")
    valid = set(importer.SYNONYMS) | {None}
    bad = {v for v in body.column_mapping.values() if v not in valid}
    if bad:
        raise HTTPException(400, f"Unknown target fields: {sorted(bad)}")
    importer.stage_import(db, job, body.column_mapping)
    return _job(job)


class RowFixIn(BaseModel):
    updates: dict = {}
    action: str | None = None


@router.patch("/{job_id}/rows/{row_id}")
def fix_row(job_id: int, row_id: int, body: RowFixIn, user: User = Depends(require_manager),
            db: Session = Depends(get_db)):
    job = get_owned(db, ImportJob, job_id, user)
    row = db.get(ImportRow, row_id)
    if not row or row.import_job_id != job.id:
        raise HTTPException(404, "Row not found")
    if job.status in ("committing", "committed"):
        raise HTTPException(400, "Import already committed")
    try:
        importer.correct_row(db, row, body.updates, body.action)
    except ValueError as e:
        raise HTTPException(400, str(e))
    db.flush()
    importer.detect_duplicates(db, job) if {"email", "mobile"} & set(body.updates) else None
    if body.action:
        row.action = body.action
    job.stats = importer.compute_stats(db, job)
    db.commit()
    return {"id": row.id, "data": row.data, "issues": row.issues, "action": row.action,
            "duplicate_type": row.duplicate_type, "stats": job.stats}


@router.post("/{job_id}/commit")
def commit(job_id: int, request: Request, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    job = get_owned(db, ImportJob, job_id, user)
    if job.status != "previewed":
        raise HTTPException(400, f"Import must be previewed before commit (status: {job.status})")
    audit(db, user, "import.commit", "import_job", job.id, request=request)
    job.status = "committing"  # at once: the page keeps waiting, and the rows can't be edited while importing
    db.commit()
    commit_import_task.delay(job.id, user.id)
    db.refresh(job)
    return _job(job)


@router.get("/{job_id}/errors")
def errors(job_id: int, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    job = get_owned(db, ImportJob, job_id, user)
    errs = db.scalars(select(ImportError).where(ImportError.import_job_id == job.id).limit(1000)).all()
    return [{"row_number": e.row_number, "field": e.field, "error": e.error} for e in errs]


@router.get("/{job_id}/report")
def report(job_id: int, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    """Excel import report for a checker (every row: result, reason, saved vs file values, checker columns)."""
    from fastapi.responses import Response
    from ..services.excel_export import safe_filename
    from ..services.import_report import report_workbook
    job = get_owned(db, ImportJob, job_id, user)
    if job.status not in ("previewed", "committed"):
        raise HTTPException(400, "The report is ready once the file has been read (previewed) or imported")
    name = safe_filename("Import_report", Path(job.original_filename).stem) + ".xlsx"
    return Response(report_workbook(db, job), headers={"Content-Disposition": f'attachment; filename="{name}"'},
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@router.get("/{job_id}/excel")
def as_excel(job_id: int, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    """The uploaded file (PDF, TXT, CSV, Excel) converted to Excel: its table exactly as read, all original columns."""
    from fastapi.responses import Response
    from ..services.excel_export import safe_filename, table_workbook
    job = get_owned(db, ImportJob, job_id, user)
    if job.status not in ("previewed", "committing", "committed"):
        raise HTTPException(400, "The file hasn't been read yet (or couldn't be read)")
    cols = [str(c) for c in (job.source_columns or [])]
    rows = db.scalars(select(ImportRow).where(ImportRow.import_job_id == job.id).order_by(ImportRow.row_number)).all()
    data = [["" if (r.raw or {}).get(c) is None else (r.raw or {}).get(c) for c in cols] for r in rows]
    name = safe_filename(Path(job.original_filename).stem) + ".xlsx"
    return Response(table_workbook(safe_filename(Path(job.original_filename).stem)[:31] or "Sheet1", cols, data),
                    headers={"Content-Disposition": f'attachment; filename="{name}"'},
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@router.get("/{job_id}/original")
def original(job_id: int, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    job = get_owned(db, ImportJob, job_id, user)
    return FileResponse(job.stored_path, filename=job.original_filename)
