from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import httpx
from app.core.crypto import decrypt_secret, encrypt_secret
from app.core.errors import ValidationAppError
from app.models.auth import User
from app.models.setting import Setting
from app.schemas.control_panel import (
    ControlPanelActionResult,
    ControlPanelApp,
    ControlPanelConfigRead,
    ControlPanelConfigUpdate,
    ControlPanelLog,
    ControlPanelStatus,
    ControlPanelTestResponse,
    ControlPanelUpdateItem,
    ControlPanelUpdateRequest,
    ControlPanelUpdates,
)
from app.services.audit_service import write_audit
from fastapi import Request
from sqlalchemy.orm import Session

DEFAULT_URL = "http://192.168.191.7:8090"
SESSION_COOKIE = "pnf_panel"
STATUS_CACHE_SECONDS = 5
SESSION_SECONDS = 1800
ACTIONS = {"start", "stop", "restart"}

_SESSION: dict[str, Any] = {"cookie": "", "csrf": "", "expires": 0.0, "key": ""}
_STATUS_CACHE: dict[str, tuple[float, ControlPanelStatus]] = {}


@dataclass(frozen=True)
class ControlPanelConfig:
    enabled: bool
    url: str
    password: str
    timeout_seconds: int

    @property
    def configured(self) -> bool:
        return bool(self.url and self.password)


def _value(db: Session, key: str, default: object = "") -> object:
    setting = db.get(Setting, key)
    if setting is None or setting.value_json is None:
        return default
    try:
        return json.loads(setting.value_json)
    except json.JSONDecodeError:
        return setting.value_json


def _set_value(
    db: Session,
    key: str,
    value: object,
    *,
    is_secret: bool = False,
    description: str | None = None,
) -> None:
    setting = db.get(Setting, key)
    if setting is None:
        setting = Setting(
            key=key,
            category="control_panel",
            is_secret=is_secret,
            description=description,
        )
        db.add(setting)
    setting.value_json = json.dumps(value, ensure_ascii=False)
    setting.is_secret = is_secret


def _normalize_url(value: str) -> str:
    url = (value or "").strip().rstrip("/")
    if not url:
        return ""
    if not url.lower().startswith(("http://", "https://")):
        url = f"http://{url}"
    return url


def _config(db: Session) -> ControlPanelConfig:
    encrypted = str(_value(db, "control_panel.password_encrypted", "") or "")
    return ControlPanelConfig(
        enabled=bool(_value(db, "control_panel.enabled", False)),
        url=_normalize_url(str(_value(db, "control_panel.url", DEFAULT_URL) or DEFAULT_URL)),
        password=(decrypt_secret(encrypted) or "") if encrypted else "",
        timeout_seconds=int(str(_value(db, "control_panel.timeout_seconds", 20) or 20)),
    )


def _cache_key(config: ControlPanelConfig) -> str:
    material = f"{config.url}|{config.password}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _invalidate() -> None:
    _SESSION.update(cookie="", csrf="", expires=0.0, key="")
    _STATUS_CACHE.clear()


def get_settings(db: Session) -> ControlPanelConfigRead:
    config = _config(db)
    return ControlPanelConfigRead(
        enabled=config.enabled,
        url=config.url or DEFAULT_URL,
        timeout_seconds=config.timeout_seconds,
        password_set=bool(config.password),
        configured=config.configured,
    )


def update_settings(
    db: Session,
    payload: ControlPanelConfigUpdate,
    *,
    actor: User,
    request: Request | None = None,
) -> ControlPanelConfigRead:
    existing_password = str(_value(db, "control_panel.password_encrypted", "") or "")
    url = _normalize_url(payload.url or DEFAULT_URL)
    if payload.enabled and not url:
        raise ValidationAppError("Renseignez l'URL du panneau de contrôle pour l'activer.")
    if payload.enabled and not payload.password and not existing_password:
        raise ValidationAppError("Renseignez le mot de passe du panneau de contrôle.")
    before = get_settings(db).model_dump()
    _set_value(db, "control_panel.enabled", payload.enabled)
    _set_value(db, "control_panel.url", url)
    _set_value(db, "control_panel.timeout_seconds", payload.timeout_seconds)
    if payload.password:
        _set_value(
            db,
            "control_panel.password_encrypted",
            encrypt_secret(payload.password) or "",
            is_secret=True,
            description="Mot de passe du panneau de contrôle, chiffré",
        )
    if payload.password:
        _invalidate()
    write_audit(
        db,
        module="control_panel",
        action="control_panel_settings_updated",
        actor=actor,
        entity_type="setting",
        entity_id="control_panel",
        entity_label="Panneau de contrôle",
        before=before,
        after={
            "url": url,
            "enabled": payload.enabled,
            "timeout_seconds": payload.timeout_seconds,
            "password_changed": bool(payload.password),
        },
        request=request,
    )
    db.commit()
    return get_settings(db)


def _client(
    config: ControlPanelConfig, *, read_timeout: float | None = None
) -> httpx.Client:
    return httpx.Client(
        base_url=config.url,
        timeout=httpx.Timeout(
            connect=8.0,
            read=float(read_timeout or config.timeout_seconds),
            write=30.0,
            pool=8.0,
        ),
        follow_redirects=True,
    )


def _connection_error(
    config: ControlPanelConfig, exc: httpx.HTTPError
) -> ValidationAppError:
    if isinstance(exc, httpx.TimeoutException):
        return ValidationAppError(
            f"Panneau de contrôle injoignable : délai dépassé après "
            f"{config.timeout_seconds} s vers {config.url}. Vérifiez l'adresse et le réseau."
        )
    return ValidationAppError(
        f"Panneau de contrôle injoignable ({config.url}) : {exc}. "
        "Vérifiez l'adresse, le port et le réseau interne."
    )


def _api_error(response: httpx.Response) -> ValidationAppError:
    message = ""
    try:
        data = response.json()
        if isinstance(data, dict):
            message = str(data.get("error") or data.get("message") or "")
    except ValueError:
        pass
    if not message:
        message = response.text[:300].strip() or f"erreur {response.status_code}"
    return ValidationAppError(f"Panneau de contrôle : {message}")


def _login(config: ControlPanelConfig) -> None:
    if not config.url or not config.password:
        raise ValidationAppError(
            "Le panneau de contrôle n'est pas configuré. Renseignez l'URL et le mot de passe "
            "dans l'administration."
        )
    try:
        with _client(config) as client:
            response = client.post("/login", json={"password": config.password})
    except httpx.HTTPError as exc:
        raise _connection_error(config, exc) from exc
    if response.status_code == 401:
        raise ValidationAppError("Mot de passe du panneau de contrôle refusé.")
    if response.status_code == 429:
        raise ValidationAppError(
            "Panneau de contrôle : trop de tentatives de connexion. Réessayez dans une minute."
        )
    if response.status_code >= 400:
        raise _api_error(response)
    cookie = response.cookies.get(SESSION_COOKIE)
    if not cookie:
        raise ValidationAppError(
            "Panneau de contrôle : le jeton de session n'a pas été renvoyé par le serveur."
        )
    try:
        with _client(config) as client:
            page = client.get(
                "/", headers={"Cookie": f"{SESSION_COOKIE}={cookie}"}
            )
    except httpx.HTTPError as exc:
        raise _connection_error(config, exc) from exc
    match = re.search(r'<meta name="csrf" content="([^"]+)"', page.text)
    if not match:
        raise ValidationAppError(
            "Panneau de contrôle : impossible de récupérer le jeton CSRF."
        )
    _SESSION.update(
        cookie=cookie,
        csrf=match.group(1),
        expires=time.time() + SESSION_SECONDS,
        key=_cache_key(config),
    )


def _ensure_session(config: ControlPanelConfig) -> None:
    if (
        _SESSION["cookie"]
        and _SESSION["key"] == _cache_key(config)
        and _SESSION["expires"] > time.time()
    ):
        return
    _login(config)


def _request(
    config: ControlPanelConfig,
    method: str,
    path: str,
    json_body: dict[str, Any] | None = None,
    *,
    read_timeout: float | None = None,
) -> Any:
    for attempt in (0, 1):
        _ensure_session(config)
        headers = {
            "Cookie": f"{SESSION_COOKIE}={_SESSION['cookie']}",
            "Accept": "application/json",
        }
        if method != "GET":
            headers["X-CSRF-Token"] = str(_SESSION["csrf"])
        try:
            with _client(config, read_timeout=read_timeout) as client:
                response = client.request(
                    method, path, headers=headers, json=json_body
                )
        except httpx.HTTPError as exc:
            raise _connection_error(config, exc) from exc
        if response.status_code in (401, 403) and attempt == 0:
            _invalidate()
            continue
        if response.status_code >= 400:
            raise _api_error(response)
        if not response.content:
            return {}
        try:
            return response.json()
        except ValueError as exc:
            raise ValidationAppError(
                "Panneau de contrôle : réponse non JSON."
            ) from exc
    raise ValidationAppError("Panneau de contrôle : session expirée, réessayez.")


def _int(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _status(config: ControlPanelConfig, *, force: bool = False) -> ControlPanelStatus:
    key = _cache_key(config)
    cached = _STATUS_CACHE.get(key)
    if cached and not force and cached[0] > time.time():
        return cached[1]
    payload = _request(config, "GET", "/api/status")
    apps: list[ControlPanelApp] = []
    for item in payload.get("apps", []) if isinstance(payload, dict) else []:
        if not isinstance(item, dict):
            continue
        apps.append(
            ControlPanelApp(
                id=str(item.get("id") or ""),
                name=str(item.get("name") or item.get("id") or ""),
                port=_int(item.get("port")),
                status=str(item.get("status") or ""),
                version=str(item.get("version") or ""),
                task=str(item.get("task") or "") or None,
                task_state=str(item.get("task_state") or ""),
                task_found=bool(item.get("task_found")),
                app_root=str(item.get("app_root") or ""),
                port_open=bool(item.get("port_open")),
                http_status=_int(item.get("http_status")),
                http_ok=item.get("http_ok")
                if isinstance(item.get("http_ok"), bool)
                else None,
                update_kind=str(item.get("update_kind") or ""),
            )
        )
    status = ControlPanelStatus(
        generated_at=datetime.now(UTC),
        url=config.url,
        panel_time=str(payload.get("now") or "") if isinstance(payload, dict) else "",
        update_dir=str(payload.get("update_dir") or "")
        if isinstance(payload, dict)
        else "",
        apps=apps,
    )
    _STATUS_CACHE[key] = (time.time() + STATUS_CACHE_SECONDS, status)
    return status


def get_status(db: Session, *, force: bool = False) -> ControlPanelStatus:
    config = _config(db)
    if not config.enabled:
        raise ValidationAppError("Le panneau de contrôle est désactivé.")
    if not config.configured:
        raise ValidationAppError(
            "Le panneau de contrôle n'est pas configuré. Renseignez l'URL et le mot de passe."
        )
    return _status(config, force=force)


def run_action(
    db: Session,
    app_id: str,
    action: str,
    *,
    actor: User,
    request: Request | None = None,
) -> ControlPanelActionResult:
    if action not in ACTIONS:
        raise ValidationAppError("Action inconnue. Utilisez start, stop ou restart.")
    config = _config(db)
    if not config.enabled:
        raise ValidationAppError("Le panneau de contrôle est désactivé.")
    payload = _request(
        config,
        "POST",
        f"/api/app/{quote(app_id, safe='')}/{action}",
        json_body={},
        read_timeout=max(config.timeout_seconds, 120),
    )
    message = str(payload.get("message") or "Action effectuée.")
    ok = bool(payload.get("ok", True))
    _STATUS_CACHE.clear()
    write_audit(
        db,
        module="control_panel",
        action=f"control_panel_{action}",
        actor=actor,
        entity_type="control_panel_app",
        entity_id=app_id,
        entity_label=app_id,
        after={"action": action, "ok": ok, "message": message},
        request=request,
    )
    db.commit()
    return ControlPanelActionResult(ok=ok, message=message)


def list_updates(db: Session) -> ControlPanelUpdates:
    config = _config(db)
    payload = _request(config, "GET", "/api/updates")
    items = [
        ControlPanelUpdateItem(
            name=str(item.get("name") or ""),
            size=_int(item.get("size")) or 0,
            mtime=str(item.get("mtime") or ""),
            kind=str(item.get("kind") or ""),
        )
        for item in payload.get("items", [])
        if isinstance(item, dict) and item.get("name")
    ]
    return ControlPanelUpdates(
        update_dir=str(payload.get("update_dir") or ""),
        items=items,
    )


def apply_update(
    db: Session,
    payload: ControlPanelUpdateRequest,
    *,
    actor: User,
    request: Request | None = None,
) -> ControlPanelActionResult:
    config = _config(db)
    if not config.enabled:
        raise ValidationAppError("Le panneau de contrôle est désactivé.")
    result = _request(
        config,
        "POST",
        "/api/update",
        json_body={"file": payload.file, "app": payload.app},
        read_timeout=max(config.timeout_seconds, 1300),
    )
    message = str(result.get("message") or "Mise à jour appliquée.")
    ok = bool(result.get("ok", True))
    output = str(result.get("output") or "") or None
    _STATUS_CACHE.clear()
    write_audit(
        db,
        module="control_panel",
        action="control_panel_update",
        actor=actor,
        entity_type="control_panel_app",
        entity_id=payload.app,
        entity_label=payload.app,
        after={"file": payload.file, "ok": ok, "message": message},
        request=request,
    )
    db.commit()
    return ControlPanelActionResult(ok=ok, message=message, output=output)


def get_log(db: Session) -> ControlPanelLog:
    config = _config(db)
    payload = _request(config, "GET", "/api/log")
    lines = payload.get("lines", []) if isinstance(payload, dict) else []
    return ControlPanelLog(lines=[str(line) for line in lines])


def test_connection(
    db: Session, *, actor: User, request: Request | None = None
) -> ControlPanelTestResponse:
    config = _config(db)
    if not config.configured:
        raise ValidationAppError(
            "Renseignez l'URL et le mot de passe du panneau de contrôle avant de tester."
        )
    _invalidate()
    _login(config)
    status = _status(config, force=True)
    version = ""
    try:
        health = _request(config, "GET", "/api/health")
        if isinstance(health, dict):
            version = str(health.get("version") or "")
    except ValidationAppError:
        version = ""
    write_audit(
        db,
        module="control_panel",
        action="control_panel_tested",
        actor=actor,
        entity_type="control_panel",
        entity_id="connection",
        entity_label=config.url,
        after={"apps": len(status.apps), "version": version},
        request=request,
    )
    db.commit()
    return ControlPanelTestResponse(
        ok=True,
        message=f"Panneau de contrôle joignable : {len(status.apps)} application(s).",
        app_count=len(status.apps),
        panel_version=version,
    )
