import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import serializers as ser
from ..config import get_settings
from ..db import get_db
from ..deps import get_owned
from ..models import Course, CourseLead, User
from ..security import audit, get_current_user, require_admin

router = APIRouter(prefix="/api/courses", tags=["courses"])


class CourseIn(BaseModel):
    code: str
    name: str
    description: str | None = None
    duration: str | None = None
    price: float | None = None
    eligibility: str | None = None
    application_link: str | None = None
    status: str = "active"
    email_subject: str | None = None
    email_body: str | None = None
    whatsapp_template: str | None = None
    whatsapp_language: str | None = None
    whatsapp_params: list[str] | None = None


class CourseUpdate(BaseModel):
    code: str | None = None
    name: str | None = None
    description: str | None = None
    duration: str | None = None
    price: float | None = None
    eligibility: str | None = None
    application_link: str | None = None
    status: str | None = None
    email_subject: str | None = None
    email_body: str | None = None
    whatsapp_template: str | None = None
    whatsapp_language: str | None = None
    whatsapp_params: list[str] | None = None


@router.get("")
def list_courses(include_inactive: bool = True, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    q = select(Course).where(Course.tenant_id == user.tenant_id)
    if not include_inactive:
        q = q.where(Course.status == "active")
    courses = db.scalars(q.order_by(Course.id)).all()
    counts = dict(db.execute(select(CourseLead.course_id, func.count()).where(
        CourseLead.tenant_id == user.tenant_id).group_by(CourseLead.course_id)).all())
    return [{**ser.course(c), "lead_count": counts.get(c.id, 0)} for c in courses]


@router.post("")
def create_course(body: CourseIn, request: Request, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    if body.status not in ("active", "inactive"):
        raise HTTPException(400, "status must be active or inactive")
    data = body.model_dump()
    data["whatsapp_params"] = data.get("whatsapp_params") or []
    c = Course(tenant_id=user.tenant_id, **data)
    db.add(c)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Course code already exists")
    audit(db, user, "course.create", "course", c.id, body.model_dump(), request)
    db.commit()
    return ser.course(c)


@router.get("/{course_id}")
def get_course(course_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return ser.course(get_owned(db, Course, course_id, user))


@router.patch("/{course_id}")
def update_course(course_id: int, body: CourseUpdate, request: Request, user: User = Depends(require_admin),
                  db: Session = Depends(get_db)):
    c = get_owned(db, Course, course_id, user)
    data = body.model_dump(exclude_unset=True)
    if "status" in data and data["status"] not in ("active", "inactive", "archived"):
        raise HTTPException(400, "Invalid status")
    if "whatsapp_params" in data and data["whatsapp_params"] is None:
        data["whatsapp_params"] = []
    for k, v in data.items():
        setattr(c, k, v)
    audit(db, user, "course.update", "course", c.id, data, request)
    db.commit()
    return ser.course(c)


BROCHURE_TYPES = {".pdf", ".doc", ".docx", ".ppt", ".pptx", ".png", ".jpg", ".jpeg"}
BROCHURE_MAX_MB = 20  # Gmail attachments up to 25 MB, with room for the encoding


def _brochure_dir(tenant_id: int) -> Path:
    d = Path(get_settings().storage_dir) / "brochures" / str(tenant_id)
    d.mkdir(parents=True, exist_ok=True)
    return d


@router.post("/{course_id}/brochure")
async def upload_brochure(course_id: int, request: Request, file: UploadFile = File(...),
                          user: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Course brochure, attached to the Gmail draft the CRM prepares for Mergo."""
    c = get_owned(db, Course, course_id, user)
    name = Path(file.filename or "").name
    ext = Path(name).suffix.lower()
    if ext not in BROCHURE_TYPES:
        raise HTTPException(400, "Upload a PDF, Word, PowerPoint or image file")
    data = await file.read(BROCHURE_MAX_MB * 1024 * 1024 + 1)
    if len(data) > BROCHURE_MAX_MB * 1024 * 1024:
        raise HTTPException(400, f"The brochure must be under {BROCHURE_MAX_MB} MB (Gmail's attachment limit)")
    if not data:
        raise HTTPException(400, "The file is empty")
    path = _brochure_dir(c.tenant_id) / f"course{c.id}_{uuid.uuid4().hex[:8]}{ext}"
    path.write_bytes(data)
    if c.brochure_path and Path(c.brochure_path).exists():
        Path(c.brochure_path).unlink(missing_ok=True)
    c.brochure_filename, c.brochure_path = name, str(path)
    audit(db, user, "course.brochure", "course", c.id, {"file": name}, request)
    db.commit()
    return ser.course(c)


@router.get("/{course_id}/brochure")
def download_brochure(course_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    c = get_owned(db, Course, course_id, user)
    if not c.brochure_path or not Path(c.brochure_path).exists():
        raise HTTPException(404, "This course has no brochure")
    return FileResponse(c.brochure_path, filename=c.brochure_filename)


@router.delete("/{course_id}/brochure")
def delete_brochure(course_id: int, request: Request, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    c = get_owned(db, Course, course_id, user)
    if c.brochure_path:
        Path(c.brochure_path).unlink(missing_ok=True)
    c.brochure_filename = c.brochure_path = None
    audit(db, user, "course.brochure_removed", "course", c.id, request=request)
    db.commit()
    return ser.course(c)


@router.delete("/{course_id}")
def delete_course(course_id: int, request: Request, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Courses with leads are archived (history must be preserved); unused courses are removed."""
    c = get_owned(db, Course, course_id, user)
    has_leads = db.scalar(select(func.count()).select_from(CourseLead).where(CourseLead.course_id == c.id))
    if has_leads:
        c.status = "archived"
        result = "archived"
    else:
        db.delete(c)
        result = "deleted"
    audit(db, user, f"course.{result}", "course", course_id, request=request)
    db.commit()
    return {"result": result}
