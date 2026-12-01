import pytest
from app.core.errors import ValidationAppError
from app.services import ldap_service


def test_ldap_config_exposes_directory_settings(admin_client):
    client, _ = admin_client
    response = client.get("/api/v1/ldap/config")
    assert response.status_code == 200
    body = response.json()
    assert "users_base_dn" in body
    assert "groups_base_dn" in body
    assert "write_enabled" in body
    assert "upn_suffix" in body


def test_ldap_write_mode_requires_service_account(admin_client, csrf_headers):
    client, csrf = admin_client
    current = client.get("/api/v1/ldap/config").json()
    response = client.put(
        "/api/v1/ldap/config",
        headers=csrf_headers(csrf),
        json={
            "enabled": current["enabled"],
            "url": current["url"],
            "base_dn": current["base_dn"],
            "bind_dn": "",
            "user_filter": current["user_filter"],
            "tls_verify": current["tls_verify"],
            "users_base_dn": current["users_base_dn"],
            "groups_base_dn": current["groups_base_dn"],
            "write_enabled": True,
            "upn_suffix": current["upn_suffix"],
        },
    )
    assert response.status_code == 422, response.text


def test_ldap_url_normalization_accepts_ip_and_port():
    assert ldap_service._normalize_ldap_url("192.168.1.10") == "ldap://192.168.1.10:389"
    assert ldap_service._normalize_ldap_url("192.168.1.10:389") == "ldap://192.168.1.10:389"
    assert ldap_service._normalize_ldap_url("ldap://192.168.1.10") == "ldap://192.168.1.10:389"
    assert ldap_service._normalize_ldap_url("ldaps://dc01.local") == "ldaps://dc01.local:636"
    assert ldap_service._normalize_ldap_url("LDAP://[fe80::1]:389") == "ldap://[fe80::1]:389"
    assert ldap_service._normalize_ldap_url("") == ""


def test_ldap_url_rejects_other_schemes():
    with pytest.raises(ValidationAppError):
        ldap_service._normalize_ldap_url("https://example.org")


def test_ldap_config_accepts_ip_only(admin_client, csrf_headers):
    client, csrf = admin_client
    current = client.get("/api/v1/ldap/config").json()

    def _payload(url: str) -> dict:
        return {
            "enabled": current["enabled"],
            "url": url,
            "base_dn": current["base_dn"],
            "bind_dn": current["bind_dn"],
            "user_filter": current["user_filter"],
            "tls_verify": current["tls_verify"],
            "users_base_dn": current["users_base_dn"],
            "groups_base_dn": current["groups_base_dn"],
            "write_enabled": current["write_enabled"],
            "upn_suffix": current["upn_suffix"],
        }

    updated = client.put(
        "/api/v1/ldap/config",
        headers=csrf_headers(csrf),
        json=_payload("192.168.1.10"),
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["url"] == "ldap://192.168.1.10:389"

    restored = client.put(
        "/api/v1/ldap/config",
        headers=csrf_headers(csrf),
        json=_payload(current["url"]),
    )
    assert restored.status_code == 200, restored.text
