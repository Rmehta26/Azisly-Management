from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User
from ..security import get_current_user, require_manager
from ..services import analytics as svc

router = APIRouter(prefix="/api/analytics", tags=["analytics"])


@router.get("/dashboard")
def dashboard(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Admin/Manager: whole tenant (+ "mine" if they are also on the sales team). Sales employee: own leads only."""
    emp = user.employee_id if user.role == "employee" else None
    if user.role == "employee" and not emp:
        emp = -1
    out = {"scope": "employee" if emp else "tenant", "overview": svc.overview(db, user.tenant_id, emp),
           "courses": svc.course_breakdown(db, user.tenant_id, emp)}
    if user.role != "employee" and user.employee_id:
        out["mine"] = {"employee_id": user.employee_id,
                       "overview": svc.overview(db, user.tenant_id, user.employee_id),
                       "courses": svc.course_breakdown(db, user.tenant_id, user.employee_id)}
    return out


@router.get("/employees")
def employees(user: User = Depends(require_manager), db: Session = Depends(get_db)):
    return {"performance": svc.employee_performance(db, user.tenant_id),
            "course_matrix": svc.employee_course_matrix(db, user.tenant_id)}


@router.get("/me")
def my_performance(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if not user.employee_id:
        return {"performance": []}
    return {"performance": svc.employee_performance(db, user.tenant_id, user.employee_id)}


@router.get("/assignments")
def assignments(user: User = Depends(require_manager), db: Session = Depends(get_db)):
    return svc.assignment_analytics(db, user.tenant_id)


@router.get("/engagement")
def engagement(user: User = Depends(require_manager), db: Session = Depends(get_db)):
    """Presentation dashboard: engagement funnel, 7-day trend, team performance and live activity."""
    return {"funnel": svc.engagement_funnel(db, user.tenant_id), "trend": svc.engagement_trend(db, user.tenant_id),
            "team": svc.team_performance(db, user.tenant_id), "activity": svc.activity_feed(db, user.tenant_id)}


@router.get("/campaigns")
def campaigns(user: User = Depends(require_manager), db: Session = Depends(get_db)):
    return svc.campaign_analytics(db, user.tenant_id)
