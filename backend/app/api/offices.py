"""Admin: offices (geo-fences) and company clock-in settings."""

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import Session_, require_admin
from app.db import get_db
from app.models import Office, utcnow
from app.services import clock_rules

router = APIRouter(prefix="/admin", tags=["offices"], dependencies=[Depends(require_admin)])

MIN_RADIUS_M, MAX_RADIUS_M = 20, 5000  # under ~20 m, normal GPS error locks people out


class ClockSettingsOut(BaseModel):
    liveness_required: bool
    active_offices: int  # 0: clock-in works anywhere


class ClockSettingsIn(BaseModel):
    liveness_required: bool


class OfficeIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    radius_m: int = Field(ge=MIN_RADIUS_M, le=MAX_RADIUS_M)
    active: bool = True


class OfficeOut(OfficeIn):
    id: int

    model_config = {"from_attributes": True}


def _settings_out(db: Session) -> ClockSettingsOut:
    return ClockSettingsOut(liveness_required=clock_rules.liveness_required(db),
                            active_offices=len(clock_rules.active_offices(db)))


@router.get("/clock-settings", response_model=ClockSettingsOut)
def get_clock_settings(db: Session = Depends(get_db)):
    return _settings_out(db)


@router.put("/clock-settings", response_model=ClockSettingsOut)
def put_clock_settings(body: ClockSettingsIn, sess: Session_ = Depends(require_admin),
                       db: Session = Depends(get_db)):
    row = clock_rules.clock_settings(db)
    row.liveness_required = body.liveness_required
    row.updated_at = utcnow()
    row.updated_by_id = sess.user.id
    db.commit()
    return _settings_out(db)


@router.get("/offices", response_model=list[OfficeOut])
def list_offices(db: Session = Depends(get_db)):
    return list(db.scalars(select(Office).order_by(Office.name)))


@router.post("/offices", response_model=OfficeOut, status_code=201)
def create_office(body: OfficeIn, db: Session = Depends(get_db)):
    office = Office(name=body.name.strip(), lat=body.lat, lng=body.lng,
                    radius_m=body.radius_m, active=body.active)
    db.add(office)
    db.commit()
    db.refresh(office)
    return office


@router.put("/offices/{office_id}", response_model=OfficeOut)
def update_office(office_id: int, body: OfficeIn, db: Session = Depends(get_db)):
    office = _get(db, office_id)
    office.name = body.name.strip()
    office.lat, office.lng, office.radius_m, office.active = (
        body.lat, body.lng, body.radius_m, body.active)
    db.commit()
    db.refresh(office)
    return office


@router.delete("/offices/{office_id}", status_code=204)
def delete_office(office_id: int, db: Session = Depends(get_db)):
    db.delete(_get(db, office_id))
    db.commit()


def _get(db: Session, office_id: int) -> Office:
    office = db.get(Office, office_id)
    if office is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Office not found")
    return office
