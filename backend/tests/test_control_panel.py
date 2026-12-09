import httpx
import pytest
from app.core.errors import ValidationAppError
from app.services import control_panel_service


def test_control_panel_settings_are_masked(admin_client, csrf_headers):
    client, csrf = admin_client
    initial = client.get("/api/v1/admin/control-panel/config")
    assert initial.status_code == 200, initial.text
    assert initial.json()["url"].startswith("http")
    assert "password" not in initial.json()

    saved = client.put(
        "/api/v1/admin/control-panel/config",
        headers=csrf_headers(csrf),
        json={
            "enabled": True,
            "url": "192.168.191.7:8090",
            "password": "MotDePasse2026!",
            "timeout_seconds": 20,
        },
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["url"] == "http://192.168.191.7:8090"
    assert body["password_set"] is True
    assert body["configured"] is True

    client.put(
        "/api/v1/admin/control-panel/config",
        headers=csrf_headers(csrf),
        json={
            "enabled": False,
            "url": "http://192.168.191.7:8090",
            "password": None,
            "timeout_seconds": 20,
        },
    )


def test_control_panel_status_mapping(monkeypatch):
    def fake_request(config, method, path, json_body=None):
        assert method == "GET"
        assert path == "/api/status"
        return {
            "now": "2026-12-09T14:00:00Z",
            "update_dir": "D:\\temp",
            "apps": [
                {
                    "id": "intranet",
                    "name": "Intranet PNFor",
                    "port": 8080,
                    "status": "running",
                    "version": "1.2.0",
                    "task_found": True,
                    "task_state": "Ready",
                    "app_root": "C:\\Apps\\Intranet",
                    "port_open": True,
                    "http_status": 200,
                    "http_ok": True,
                    "update_kind": "intranet",
                }
            ],
        }

    monkeypatch.setattr(control_panel_service, "_request", fake_request)
    config = control_panel_service.ControlPanelConfig(
        enabled=True,
        url="http://192.168.191.99:8090",
        password="secret",
        timeout_seconds=20,
    )
    status = control_panel_service._status(config, force=True)
    assert len(status.apps) == 1
    assert status.apps[0].id == "intranet"
    assert status.apps[0].port == 8080
    assert status.apps[0].version == "1.2.0"


def test_control_panel_timeout_message():
    config = control_panel_service.ControlPanelConfig(
        enabled=True,
        url="http://192.168.191.7:8090",
        password="secret",
        timeout_seconds=20,
    )
    message = str(
        control_panel_service._connection_error(config, httpx.ReadTimeout("timed out"))
    )
    assert "délai dépassé" in message
    assert "8090" in message


def test_control_panel_rejects_unknown_action():
    with pytest.raises(ValidationAppError):
        control_panel_service.run_action(None, "intranet", "delete", actor=None)  # type: ignore[arg-type]
