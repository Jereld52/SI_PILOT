from datetime import UTC, datetime, timedelta

import pytest
from app.core.errors import ValidationAppError
from app.schemas.file_analysis import FileAnalysisRoot
from app.services import file_analysis_service


def test_compute_stats_detects_duplicates_and_unused():
    now = datetime(2026, 12, 22, tzinfo=UTC)
    old = now - timedelta(days=900)
    recent = now - timedelta(days=30)
    rows = [
        {"size": 100, "hash": "abc", "file_modified_at": recent},
        {"size": 100, "hash": "abc", "file_modified_at": old},
        {"size": 250, "hash": "def", "file_modified_at": recent},
        {"size": 50, "hash": None, "file_modified_at": old},
    ]
    stats = file_analysis_service._compute_stats(rows, 24, now)
    assert stats["total_files"] == 4
    assert stats["total_size"] == 500
    assert stats["duplicate_groups"] == 1
    assert stats["duplicate_waste_size"] == 100
    assert stats["unused_files"] == 2
    assert stats["unused_size"] == 150


def test_clean_roots_rejects_invalid_and_deduplicates():
    roots = file_analysis_service._clean_roots(
        [
            FileAnalysisRoot(label="Partage", path="\\\\srv\\share\\docs"),
            FileAnalysisRoot(label="Doublon", path="\\\\SRV\\share\\docs"),
            FileAnalysisRoot(label="Local", path="D:\\Donnees"),
        ]
    )
    assert len(roots) == 2
    with pytest.raises(ValidationAppError):
        file_analysis_service._clean_roots(
            [FileAnalysisRoot(label="Invalide", path="chemin-relatif")]
        )


def test_file_analysis_config_is_masked(admin_client, csrf_headers):
    client, csrf = admin_client
    initial = client.get("/api/v1/admin/file-analysis/config")
    assert initial.status_code == 200, initial.text
    assert "password" not in initial.json()
    assert initial.json()["password_set"] in (True, False)

    updated = client.put(
        "/api/v1/admin/file-analysis/config",
        headers=csrf_headers(csrf),
        json={
            "roots": [
                {"label": "Partage équipe", "path": "\\\\192.168.191.7\\partage"},
                {"label": "Archives", "path": "D:\\Archives"},
            ],
            "username": "PNFOR\\svc_scan",
            "password": "MotDePasse2026!",
            "unused_months": 18,
            "hash_duplicates": True,
            "excludes": ["$RECYCLE.BIN", "System Volume Information"],
            "timeout_minutes": 60,
        },
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert len(body["roots"]) == 2
    assert body["username"] == "PNFOR\\svc_scan"
    assert body["password_set"] is True
    assert body["unused_months"] == 18
    assert body["timeout_minutes"] == 60

    invalid = client.put(
        "/api/v1/admin/file-analysis/config",
        headers=csrf_headers(csrf),
        json={
            "roots": [{"label": "Bad", "path": "relatif/chemin"}],
            "username": "",
            "password": None,
            "unused_months": 24,
            "hash_duplicates": True,
            "excludes": [],
            "timeout_minutes": 120,
        },
    )
    assert invalid.status_code == 422, invalid.text

    reset = client.put(
        "/api/v1/admin/file-analysis/config",
        headers=csrf_headers(csrf),
        json={
            "roots": [],
            "username": "",
            "password": None,
            "unused_months": 24,
            "hash_duplicates": True,
            "excludes": [],
            "timeout_minutes": 120,
        },
    )
    assert reset.status_code == 200, reset.text


def test_file_analysis_overview_without_scan(admin_client):
    client, _ = admin_client
    response = client.get("/api/v1/file-analysis/overview")
    assert response.status_code == 200, response.text
    body = response.json()
    assert "latest_scan" in body
    assert isinstance(body["duplicate_groups"], list)


def test_tree_from_folders_aggregates_children():
    aggregates = {
        "": (1, 10),
        "Documents": (2, 100),
        "Documents/RH": (3, 300),
        "Documents/RH/Paie": (1, 50),
        "Archives": (1, 40),
    }
    tree = file_analysis_service._tree_from_folders(
        "Partage", "\\\\srv\\share", aggregates, 500
    )
    assert tree.size == 500
    assert tree.files == 8
    assert tree.children[0].name == "Documents"
    documents = tree.children[0]
    assert documents.size == 450
    assert documents.files == 6
    assert documents.direct_files == 2
    rh = next(child for child in documents.children if child.name == "RH")
    assert rh.size == 350
    assert rh.percent == 70.0
    paie = next(child for child in rh.children if child.name == "Paie")
    assert paie.size == 50
