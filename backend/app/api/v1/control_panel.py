from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.db.session import get_db
from app.models.auth import User
from app.schemas.control_panel import (
    ControlPanelActionResult,
    ControlPanelConfigRead,
    ControlPanelConfigUpdate,
    ControlPanelLog,
    ControlPanelStatus,
    ControlPanelTestResponse,
    ControlPanelUpdateRequest,
    ControlPanelUpdates,
)
from app.services import control_panel_service

router = APIRouter(prefix="/control-panel", tags=["Contrôle des applications"])
admin_router = APIRouter(
    prefix="/admin/control-panel", tags=["Administration du contrôle"]
)


@router.get("/status", response_model=ControlPanelStatus)
def status(
    refresh: bool = Query(False),
    _: User = Depends(require_permission("infrastructure.read")),
    db: Session = Depends(get_db),
) -> ControlPanelStatus:
    return control_panel_service.get_status(db, force=refresh)


@router.post("/apps/{app_id}/{action}", response_model=ControlPanelActionResult)
def app_action(
    app_id: str,
    action: str,
    request: Request,
    actor: User = Depends(require_permission("infrastructure.update")),
    db: Session = Depends(get_db),
) -> ControlPanelActionResult:
    return control_panel_service.run_action(
        db, app_id, action, actor=actor, request=request
    )


@router.get("/updates", response_model=ControlPanelUpdates)
def updates(
    _: User = Depends(require_permission("infrastructure.read")),
    db: Session = Depends(get_db),
) -> ControlPanelUpdates:
    return control_panel_service.list_updates(db)


@router.post("/updates/apply", response_model=ControlPanelActionResult)
def apply_update(
    payload: ControlPanelUpdateRequest,
    request: Request,
    actor: User = Depends(require_permission("infrastructure.update")),
    db: Session = Depends(get_db),
) -> ControlPanelActionResult:
    return control_panel_service.apply_update(
        db, payload, actor=actor, request=request
    )


@router.get("/log", response_model=ControlPanelLog)
def log(
    _: User = Depends(require_permission("infrastructure.read")),
    db: Session = Depends(get_db),
) -> ControlPanelLog:
    return control_panel_service.get_log(db)


@admin_router.get("/config", response_model=ControlPanelConfigRead)
def get_config(
    _: User = Depends(require_permission("admin.settings.read")),
    db: Session = Depends(get_db),
) -> ControlPanelConfigRead:
    return control_panel_service.get_settings(db)


@admin_router.put("/config", response_model=ControlPanelConfigRead)
def update_config(
    payload: ControlPanelConfigUpdate,
    request: Request,
    actor: User = Depends(require_permission("admin.settings.manage")),
    db: Session = Depends(get_db),
) -> ControlPanelConfigRead:
    return control_panel_service.update_settings(
        db, payload, actor=actor, request=request
    )


@admin_router.post("/test", response_model=ControlPanelTestResponse)
def test_connection(
    request: Request,
    actor: User = Depends(require_permission("admin.settings.manage")),
    db: Session = Depends(get_db),
) -> ControlPanelTestResponse:
    return control_panel_service.test_connection(db, actor=actor, request=request)
