"""Job Posting module - kept separate from course sales workflows."""
import shutil
import uuid
from datetime import date
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import serializers as ser
from ..config import get_settings
from ..db import get_db
from ..deps import get_owned
from ..models import Job, JobApplication, Student, User
from ..security import require_admin, require_manager
from ..services.segmentation import student_query

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


class JobIn(BaseModel):
    title: str
    company_name: str
    description: str | None = None
    location: str | None = None
    qualifications: list[str] = []
    skills: str | None = None
    passing_batches: list[int] = []
    application_deadline: date | None = None
    application_link: str | None = None
    status: str = "active"


@router.get("")
def list_jobs(user: User = Depends(require_manager), db: Session = Depends(get_db)):
    return [ser.job(j) for j in db.scalars(select(Job).where(Job.tenant_id == user.tenant_id).order_by(Job.id.desc()))]


@router.post("")
def create_job(body: JobIn, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    if body.status not in ("active", "inactive"):
        raise HTTPException(400, "status must be active or inactive")
    j = Job(tenant_id=user.tenant_id, created_by=user.id, **body.model_dump())
    db.add(j)
    db.commit()
    return ser.job(j)


@router.get("/{jid}")
def get_job(jid: int, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    return ser.job(get_owned(db, Job, jid, user))


@router.put("/{jid}")
def update_job(jid: int, body: JobIn, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    j = get_owned(db, Job, jid, user)
    for k, v in body.model_dump().items():
        setattr(j, k, v)
    db.commit()
    return ser.job(j)


@router.post("/{jid}/jd")
def upload_jd(jid: int, file: UploadFile = File(...), user: User = Depends(require_admin), db: Session = Depends(get_db)):
    j = get_owned(db, Job, jid, user)
    ext = Path(file.filename or "").suffix.lower()
    if ext not in (".pdf", ".docx", ".doc", ".txt"):
        raise HTTPException(400, "JD must be .pdf, .docx, .doc or .txt")
    d = Path(get_settings().storage_dir) / "jd" / str(user.tenant_id)
    d.mkdir(parents=True, exist_ok=True)
    dest = d / f"{uuid.uuid4().hex}{ext}"
    with dest.open("wb") as f:
        shutil.copyfileobj(file.file, f)
    j.jd_file_path, j.jd_original_name = str(dest), Path(file.filename).name
    if ext == ".pdf" and not j.description:
        try:  # basic JD text extraction; structured extraction is a future enhancement
            import pdfplumber
            with pdfplumber.open(dest) as pdf:
                j.description = "\n".join((p.extract_text() or "") for p in pdf.pages)[:20000] or None
        except Exception:
            pass
    elif ext == ".txt" and not j.description:
        j.description = dest.read_text(errors="ignore")[:20000]
    db.commit()
    return ser.job(j)


@router.get("/{jid}/jd")
def download_jd(jid: int, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    j = get_owned(db, Job, jid, user)
    if not j.jd_file_path:
        raise HTTPException(404, "No JD uploaded")
    return FileResponse(j.jd_file_path, filename=j.jd_original_name)


def _eligibility_filter(j: Job) -> dict:
    conds = []
    if j.qualifications:
        conds.append({"field": "qualification", "value": j.qualifications})
    if j.passing_batches:
        conds.append({"field": "passing_year", "value": j.passing_batches})
    return {"op": "and", "conditions": conds}


@router.get("/{jid}/eligible-students")
def eligible_students(jid: int, limit: int = 200, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    """Students matching the job's qualification and passing-batch criteria."""
    j = get_owned(db, Job, jid, user)
    sts = db.scalars(student_query(user.tenant_id, _eligibility_filter(j)).limit(limit)).all()
    return {"filters": _eligibility_filter(j), "items": [ser.student(s) for s in sts]}


class ShortlistIn(BaseModel):
    student_ids: list[int]


@router.post("/{jid}/applications")
def shortlist(jid: int, body: ShortlistIn, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    j = get_owned(db, Job, jid, user)
    added = 0
    for sid in body.student_ids:
        st = db.get(Student, sid)
        if not st or st.tenant_id != user.tenant_id:
            continue
        try:
            with db.begin_nested():
                db.add(JobApplication(tenant_id=user.tenant_id, job_id=j.id, student_id=sid))
                db.flush()
                added += 1
        except IntegrityError:
            pass
    db.commit()
    return {"added": added}


@router.get("/{jid}/applications")
def applications(jid: int, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    j = get_owned(db, Job, jid, user)
    rows = db.execute(select(JobApplication, Student).join(Student, Student.id == JobApplication.student_id)
                      .where(JobApplication.job_id == j.id)).all()
    return [{"id": a.id, "student_id": s.id, "student_name": s.full_name, "email": s.email,
             "qualification": s.qualification, "passing_year": s.passing_year, "status": a.status,
             "notes": a.notes} for a, s in rows]


class AppUpdate(BaseModel):
    status: str
    notes: str | None = None


@router.patch("/{jid}/applications/{aid}")
def update_application(jid: int, aid: int, body: AppUpdate, user: User = Depends(require_manager),
                       db: Session = Depends(get_db)):
    a = get_owned(db, JobApplication, aid, user)
    if a.job_id != jid:
        raise HTTPException(404, "Application not found")
    if body.status not in ("shortlisted", "applied", "interview", "selected", "rejected"):
        raise HTTPException(400, "Invalid status")
    a.status, a.notes = body.status, body.notes if body.notes is not None else a.notes
    db.commit()
    return {"id": a.id, "status": a.status}
