from datetime import datetime

from pydantic import BaseModel, Field


class ControlPanelApp(BaseModel):
    id: str
    name: str
    port: int | None = None
    status: str = ""
    version: str = ""
    task: str | None = None
    task_state: str = ""
    task_found: bool = False
    app_root: str = ""
    port_open: bool = False
    http_status: int | None = None
    http_ok: bool | None = None
    update_kind: str = ""


class ControlPanelStatus(BaseModel):
    generated_at: datetime
    url: str = ""
    panel_time: str = ""
    update_dir: str = ""
    apps: list[ControlPanelApp] = Field(default_factory=list)


class ControlPanelUpdateItem(BaseModel):
    name: str
    size: int = 0
    mtime: str = ""
    kind: str = ""


class ControlPanelUpdates(BaseModel):
    update_dir: str = ""
    items: list[ControlPanelUpdateItem] = Field(default_factory=list)


class ControlPanelLog(BaseModel):
    lines: list[str] = Field(default_factory=list)


class ControlPanelActionResult(BaseModel):
    ok: bool
    message: str
    output: str | None = None


class ControlPanelUpdateRequest(BaseModel):
    file: str = Field(min_length=1, max_length=255)
    app: str = Field(min_length=1, max_length=60)


class ControlPanelConfigRead(BaseModel):
    enabled: bool = False
    url: str = ""
    timeout_seconds: int = 20
    password_set: bool = False
    configured: bool = False


class ControlPanelConfigUpdate(BaseModel):
    enabled: bool = False
    url: str = Field(default="", max_length=500)
    password: str | None = Field(default=None, max_length=500)
    timeout_seconds: int = Field(default=20, ge=5, le=300)


class ControlPanelTestResponse(BaseModel):
    ok: bool
    message: str
    app_count: int = 0
    panel_version: str = ""
