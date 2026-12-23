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
            "read_office_creators": True,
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
    assert body["read_office_creators"] is True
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


def test_entry_rows_clip_database_column_lengths():
    from uuid import uuid4

    from app.services import file_analysis_service as service

    now = datetime(2026, 12, 23, tzinfo=UTC)
    rows = service._entry_rows(
        uuid4(),
        [
            {
                "path": "K:\\dossier\\fichier." + "x" * 50,
                "root_label": "L" * 300,
                "root_path": "P" * 600,
                "folder": "dossier",
                "name": "N" * 600,
                "extension": "E" * 50,
                "size": 10,
                "modified_at": "2026-12-23T08:00:00Z",
                "creator": "C" * 300,
                "hash": "a" * 100,
            }
        ],
        now=now,
    )
    assert len(rows) == 1
    row = rows[0]
    assert len(row["root_label"]) == 180
    assert len(row["root_path"]) == 512
    assert len(row["name"]) == 500
    assert len(row["extension"]) == 30
    assert len(row["creator"]) == 255
    assert len(row["hash"]) == 64


def test_parse_scan_output_merges_streamed_hashes(tmp_path):
    import json

    from app.services import file_analysis_service as service

    output = tmp_path / "out.jsonl"
    lines = [
        {
            "type": "file",
            "root_label": "SOCLE",
            "root_path": "K:\\",
            "path": "K:\\Docs\\a.docx",
            "folder": "Docs",
            "name": "a.docx",
            "extension": "docx",
            "size": 10,
            "modified_at": "2026-12-23T08:00:00Z",
            "created_at": "2026-12-23T08:00:00Z",
            "accessed_at": "2026-12-23T08:00:00Z",
            "creator": None,
            "hash": None,
        },
        {"type": "hash", "path": "K:\\Docs\\a.docx", "hash": "abc123"},
        {
            "type": "root",
            "label": "SOCLE",
            "path": "K:\\",
            "ok": True,
            "files": 1,
            "error": None,
        },
        {"type": "done"},
    ]
    output.write_text(
        "\n".join(json.dumps(line, ensure_ascii=False) for line in lines),
        encoding="utf-8",
    )
    roots, files, done = service._parse_scan_output(output)
    assert done is True
    assert len(roots) == 1 and roots[0].ok is True
    assert len(files) == 1
    assert files[0]["hash"] == "abc123"


def test_file_analysis_scope_incremental_comparison(admin_client, csrf_headers, tmp_path):
    import time
    from uuid import UUID

    from app.db.session import SessionLocal
    from app.models.file_analysis import FileEntry, FileScan
    from sqlalchemy import delete

    client, csrf = admin_client
    root = tmp_path / "partage"
    (root / "docs").mkdir(parents=True)
    (root / "autre").mkdir()
    (root / "docs" / "a.txt").write_bytes(b"A" * 100)
    (root / "docs" / "b.txt").write_bytes(b"B" * 100)
    (root / "autre" / "c.txt").write_bytes(b"C" * 50)
    scan_ids: list[str] = []

    def update_roots(roots: list[dict[str, str]]):
        response = client.put(
            "/api/v1/admin/file-analysis/config",
            headers=csrf_headers(csrf),
            json={
                "roots": roots,
                "username": "",
                "password": None,
                "unused_months": 24,
                "hash_duplicates": True,
                "excludes": ["$RECYCLE.BIN", "System Volume Information"],
                "timeout_minutes": 60,
            },
        )
        assert response.status_code == 200, response.text

    def wait_scan(scan_id: str):
        deadline = time.time() + 60
        while time.time() < deadline:
            with SessionLocal() as db:
                row = db.get(FileScan, UUID(scan_id))
                if row is not None and row.status != "running":
                    assert row.status == "success", row.error
                    return row
            time.sleep(0.2)
        raise AssertionError("Analyse trop longue dans le test.")

    try:
        update_roots([{"label": "QA Root", "path": str(root)}])
        folders = client.get(
            "/api/v1/file-analysis/folders", params={"root": "QA Root"}
        )
        assert folders.status_code == 200, folders.text
        assert "docs" in folders.json()["folders"]
        sub = client.get(
            "/api/v1/file-analysis/folders",
            params={"root": "QA Root", "path": "docs"},
        )
        assert sub.status_code == 200 and sub.json()["folders"] == []
        invalid_path = client.get(
            "/api/v1/file-analysis/folders",
            params={"root": "QA Root", "path": "../"},
        )
        assert invalid_path.status_code == 422

        first = client.post(
            "/api/v1/file-analysis/scan",
            headers=csrf_headers(csrf),
            json={"mode": "auto"},
        )
        assert first.status_code == 200, first.text
        first_id = first.json()["id"]
        scan_ids.append(first_id)
        assert first.json()["mode"] == "full"
        assert first.json()["previous_scan_id"] is None
        first_row = wait_scan(first_id)
        assert first_row.total_files == 3
        assert first_row.total_size == 250

        overview = client.get("/api/v1/file-analysis/overview")
        assert overview.status_code == 200, overview.text
        assert overview.json()["filter_options"]["configured_roots"] == [
            {"label": "QA Root", "path": str(root)}
        ]

        (root / "docs" / "a.txt").write_bytes(b"Z" * 120)
        (root / "docs" / "b.txt").unlink()
        (root / "docs" / "d.txt").write_bytes(b"D" * 100)

        second = client.post(
            "/api/v1/file-analysis/scan",
            headers=csrf_headers(csrf),
            json={"mode": "auto"},
        )
        assert second.status_code == 200, second.text
        second_id = second.json()["id"]
        scan_ids.append(second_id)
        assert second.json()["mode"] == "incremental"
        assert second.json()["previous_scan_id"] == first_id
        second_row = wait_scan(second_id)
        assert second_row.previous_scan_id == UUID(first_id)
        assert second_row.total_files == 3
        assert second_row.total_size == 270
        assert second_row.added_files == 1 and second_row.added_size == 100
        assert second_row.modified_files == 1 and second_row.modified_size == 120
        assert second_row.deleted_files == 1 and second_row.deleted_size == 100

        third = client.post(
            "/api/v1/file-analysis/scan",
            headers=csrf_headers(csrf),
            json={"mode": "full", "root": "QA Root", "folder": "docs"},
        )
        assert third.status_code == 200, third.text
        third_id = third.json()["id"]
        scan_ids.append(third_id)
        assert third.json()["scope_root"] == "QA Root"
        assert third.json()["scope_folder"] == "docs"
        third_row = wait_scan(third_id)
        assert third_row.total_files == 2
        assert third_row.total_size == 220

        files = client.get("/api/v1/file-analysis/files")
        assert files.status_code == 200, files.text
        assert {item["name"] for item in files.json()["rows"]} == {"a.txt", "d.txt"}
        assert all(item["folder"].startswith("docs") for item in files.json()["rows"])
        tree = client.get("/api/v1/file-analysis/tree")
        assert tree.status_code == 200, tree.text
        assert tree.json()["roots"][0]["children"][0]["path"] == "docs"
    finally:
        update_roots([])
        with SessionLocal() as db:
            db.execute(delete(FileEntry))
            db.execute(delete(FileScan))
            db.commit()


def test_file_analysis_keeps_and_selects_multiple_roots(admin_client, csrf_headers, tmp_path):
    import time
    from uuid import UUID

    from app.db.session import SessionLocal
    from app.models.file_analysis import FileEntry, FileScan
    from sqlalchemy import delete, func, select

    client, csrf = admin_client
    root_a = tmp_path / "reader_a"
    root_b = tmp_path / "reader_b"
    root_a.mkdir()
    root_b.mkdir()
    (root_a / "a1.txt").write_bytes(b"A" * 10)
    (root_a / "a2.txt").write_bytes(b"A" * 20)
    (root_b / "b1.txt").write_bytes(b"B" * 30)
    (root_b / "b2.txt").write_bytes(b"B" * 40)

    def update_roots(roots: list[dict[str, str]]):
        response = client.put(
            "/api/v1/admin/file-analysis/config",
            headers=csrf_headers(csrf),
            json={
                "roots": roots,
                "username": "",
                "password": None,
                "unused_months": 24,
                "hash_duplicates": True,
                "read_office_creators": False,
                "excludes": [],
                "timeout_minutes": 60,
            },
        )
        assert response.status_code == 200, response.text

    def start_scan(payload: dict) -> str:
        response = client.post(
            "/api/v1/file-analysis/scan",
            headers=csrf_headers(csrf),
            json=payload,
        )
        assert response.status_code == 200, response.text
        return response.json()["id"]

    def wait_scan(scan_id: str):
        deadline = time.time() + 60
        while time.time() < deadline:
            with SessionLocal() as db:
                row = db.get(FileScan, UUID(scan_id))
                if row is not None and row.status != "running":
                    assert row.status == "success", row.error
                    return row
            time.sleep(0.2)
        raise AssertionError("Analyse trop longue dans le test.")

    try:
        update_roots(
            [
                {"label": "Lecteur A", "path": str(root_a)},
                {"label": "Lecteur B", "path": str(root_b)},
            ]
        )
        first_id = start_scan({"mode": "auto", "root": "Lecteur A"})
        wait_scan(first_id)
        second_id = start_scan({"mode": "auto", "root": "Lecteur B"})
        wait_scan(second_id)

        all_overview = client.get("/api/v1/file-analysis/overview")
        assert all_overview.status_code == 200, all_overview.text
        all_body = all_overview.json()
        assert all_body["latest_scan"]["total_files"] == 4
        assert {item["label"]: item["files"] for item in all_body["filter_options"]["roots"]} == {
            "Lecteur A": 2,
            "Lecteur B": 2,
        }

        only_a = client.get(
            "/api/v1/file-analysis/overview",
            params=[("roots", "Lecteur A")],
        )
        assert only_a.status_code == 200, only_a.text
        a_body = only_a.json()
        assert a_body["latest_scan"]["id"] == first_id
        assert a_body["latest_scan"]["total_files"] == 2
        assert [item["label"] for item in a_body["latest_scan"]["roots"]] == ["Lecteur A"]

        both_files = client.get(
            "/api/v1/file-analysis/files",
            params=[("roots", "Lecteur A"), ("roots", "Lecteur B")],
        )
        assert both_files.status_code == 200, both_files.text
        assert {item["root_label"] for item in both_files.json()["rows"]} == {
            "Lecteur A",
            "Lecteur B",
        }
        a_files = client.get(
            "/api/v1/file-analysis/files",
            params=[("roots", "Lecteur A")],
        )
        assert {item["name"] for item in a_files.json()["rows"]} == {"a1.txt", "a2.txt"}

        tree_a = client.get(
            "/api/v1/file-analysis/tree",
            params=[("roots", "Lecteur A")],
        )
        assert [item["label"] for item in tree_a.json()["roots"]] == ["Lecteur A"]

        (root_a / "a3.txt").write_bytes(b"A" * 30)
        third_id = start_scan({"mode": "auto", "root": "Lecteur A"})
        third_row = wait_scan(third_id)
        assert third_row.mode == "incremental"
        assert third_row.added_files == 1
        with SessionLocal() as db:
            counts = dict(
                db.execute(
                    select(FileEntry.root_label, func.count()).group_by(
                        FileEntry.root_label
                    )
                ).all()
            )
            assert counts == {"Lecteur A": 3, "Lecteur B": 2}
    finally:
        update_roots([])
        with SessionLocal() as db:
            db.execute(delete(FileEntry))
            db.execute(delete(FileScan))
            db.commit()


def test_file_analysis_filters_tree_and_exports(admin_client):
    import io
    import json
    from datetime import UTC, datetime, timedelta

    from app.db.session import SessionLocal
    from app.models.file_analysis import FileEntry, FileScan
    from openpyxl import load_workbook
    from sqlalchemy import delete

    client, _ = admin_client
    now = datetime.now(UTC)
    old = now - timedelta(days=900)
    with SessionLocal() as db:
        scan = FileScan(
            status="success",
            started_at=now,
            finished_at=now,
            duration_seconds=4,
            total_files=3,
            total_size=700,
            duplicate_groups=1,
            duplicate_waste_size=300,
            unused_files=1,
            unused_size=100,
            progress_phase="done",
            roots_json=json.dumps(
                [
                    {
                        "label": "QA Partage",
                        "path": "\\\\srv\\qa",
                        "ok": True,
                        "files": 3,
                        "error": None,
                    }
                ]
            ),
        )
        db.add(scan)
        db.flush()
        scan_id = scan.id
        entries = [
            FileEntry(
                scan_id=scan_id,
                root_label="QA Partage",
                root_path="\\\\srv\\qa",
                path="\\\\srv\\qa\\Documents\\RH\\contrat.docx",
                folder="Documents\\RH",
                name="contrat.docx",
                extension="docx",
                size=300,
                file_modified_at=now,
                creator="Claire Dupont",
                hash="hash-qa-1",
            ),
            FileEntry(
                scan_id=scan_id,
                root_label="QA Partage",
                root_path="\\\\srv\\qa",
                path="\\\\srv\\qa\\Documents\\RH\\copie.docx",
                folder="Documents\\RH",
                name="copie.docx",
                extension="docx",
                size=300,
                file_modified_at=now,
                creator="Claire Dupont",
                hash="hash-qa-1",
            ),
            FileEntry(
                scan_id=scan_id,
                root_label="QA Partage",
                root_path="\\\\srv\\qa",
                path="\\\\srv\\qa\\Images\\photo.jpg",
                folder="Images",
                name="photo.jpg",
                extension="jpg",
                size=100,
                file_modified_at=old,
                creator="Bruno Leroy",
                hash=None,
            ),
        ]
        db.add_all(entries)
        db.commit()

    try:
        filtered = client.get(
            "/api/v1/file-analysis/overview",
            params={"creator": "Claire Dupont", "folder": "Documents/RH"},
        )
        assert filtered.status_code == 200, filtered.text
        body = filtered.json()
        assert body["latest_scan"]["total_files"] == 2
        assert body["latest_scan"]["total_size"] == 600
        assert body["latest_scan"]["duplicate_groups"] == 1
        assert body["latest_scan"]["duplicate_waste_size"] == 300
        assert body["latest_scan"]["unused_files"] == 0
        assert [item["key"] for item in body["creators"]] == ["Claire Dupont"]
        assert [item["key"] for item in body["extensions"]] == ["docx"]
        assert "Bruno Leroy" in body["filter_options"]["creators"]
        assert body["filter_options"]["extensions"] == ["docx", "jpg"]

        unused = client.get(
            "/api/v1/file-analysis/overview", params={"unused_only": "true"}
        )
        assert unused.status_code == 200, unused.text
        unused_body = unused.json()
        assert unused_body["latest_scan"]["total_files"] == 1
        assert [item["key"] for item in unused_body["creators"]] == ["Bruno Leroy"]

        tree = client.get(
            "/api/v1/file-analysis/tree",
            params={"creator": "Claire Dupont", "unused_only": "false"},
        )
        assert tree.status_code == 200, tree.text
        tree_body = tree.json()
        assert tree_body["total_files"] == 2
        assert tree_body["total_size"] == 600
        documents = tree_body["roots"][0]["children"][0]
        assert documents["path"] == "Documents"
        assert documents["children"][0]["path"] == "Documents/RH"
        assert documents["children"][0]["size"] == 600

        xlsx = client.get(
            "/api/v1/exports/file-analysis",
            params={"format": "xlsx", "creator": "Claire Dupont"},
        )
        assert xlsx.status_code == 200, xlsx.text
        assert "spreadsheetml" in xlsx.headers["content-type"]
        workbook = load_workbook(io.BytesIO(xlsx.content))
        assert "Synthèse" in workbook.sheetnames
        assert "Arborescence" in workbook.sheetnames
        assert "Doublons" in workbook.sheetnames
        assert workbook["Fichiers"].max_row == 3
        assert workbook["Auteurs"].max_row == 2
        assert workbook["Arborescence"].max_row == 4
        tree_values = [
            row[1].value for row in workbook["Arborescence"].iter_rows(min_row=2)
        ]
        assert "Documents/RH" in tree_values
        assert "(racine)" in tree_values

        pdf = client.get(
            "/api/v1/exports/file-analysis",
            params={"format": "pdf", "unused_only": "true"},
        )
        assert pdf.status_code == 200, pdf.text
        assert pdf.headers["content-type"].startswith("application/pdf")
        assert pdf.content.startswith(b"%PDF")
    finally:
        with SessionLocal() as db:
            db.execute(delete(FileEntry).where(FileEntry.scan_id == scan_id))
            db.execute(delete(FileScan).where(FileScan.id == scan_id))
            db.commit()
