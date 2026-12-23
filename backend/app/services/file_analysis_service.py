from __future__ import annotations

import calendar
import contextlib
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.core.crypto import decrypt_secret, encrypt_secret
from app.core.errors import ValidationAppError
from app.db.session import SessionLocal
from app.models.auth import User
from app.models.file_analysis import FileEntry, FileScan
from app.models.setting import Setting
from app.schemas.file_analysis import (
    FileAnalysisBucket,
    FileAnalysisConfigRead,
    FileAnalysisConfigUpdate,
    FileAnalysisEvolutionPoint,
    FileAnalysisFilterOptions,
    FileAnalysisOverview,
    FileAnalysisRoot,
    FileAnalysisRootStat,
    FileAnalysisRootTest,
    FileAnalysisStatus,
    FileAnalysisTestResponse,
    FileAnalysisTree,
    FileDuplicateGroup,
    FileEntryPage,
    FileEntryRead,
    FileScanRead,
    FileTreeFolder,
    FileTreeRoot,
)
from app.services.audit_service import write_audit
from fastapi import Request
from sqlalchemy import delete, func, insert, or_, select
from sqlalchemy.orm import Session

SCRIPT_PATH = Path(__file__).resolve().parent.parent / "scripts" / "scan_files.ps1"
DEFAULT_EXCLUDES = [
    "$RECYCLE.BIN",
    "System Volume Information",
    "~snapshot",
    ".snapshot",
    "@eaDir",
    "#recycle.Bin",
    "~$*",
]


@dataclass(frozen=True)
class FileAnalysisConfig:
    roots: list[dict[str, str]]
    username: str
    password: str
    unused_months: int
    hash_duplicates: bool
    excludes: list[str]
    timeout_minutes: int

    @property
    def configured(self) -> bool:
        return bool([root for root in self.roots if root.get("path")])


def _value(db: Session, key: str, default: Any = None) -> Any:
    setting = db.get(Setting, key)
    if setting is None or setting.value_json is None:
        return default
    try:
        return json.loads(setting.value_json)
    except json.JSONDecodeError:
        return default


def _set_value(
    db: Session,
    key: str,
    value: Any,
    *,
    is_secret: bool = False,
    description: str | None = None,
) -> None:
    setting = db.get(Setting, key)
    if setting is None:
        setting = Setting(
            key=key,
            category="file_analysis",
            is_secret=is_secret,
            description=description,
        )
        db.add(setting)
    setting.value_json = json.dumps(value, ensure_ascii=False)
    setting.is_secret = is_secret


def _clean_excludes(values: list[str] | None) -> list[str]:
    result: list[str] = []
    for value in values or []:
        text = str(value).strip()
        if text and text not in result:
            result.append(text)
    return result


def _clean_roots(roots: list[FileAnalysisRoot]) -> list[dict[str, str]]:
    cleaned: list[dict[str, str]] = []
    seen: set[str] = set()
    for root in roots:
        label = root.label.strip()
        path = root.path.strip()
        if not label or not path:
            continue
        key = path.lower()
        if key in seen:
            continue
        seen.add(key)
        if (
            not path.startswith("\\\\")
            and not (len(path) > 2 and path[1] == ":" and path[2] in "\\/")
            and not path.startswith("/")
        ):
            raise ValidationAppError(
                f"Chemin invalide pour « {label} » : utilisez un chemin UNC (\\\\serveur\\partage) "
                "ou un chemin local absolu."
            )
        cleaned.append({"label": label, "path": path})
    return cleaned


def get_config(db: Session) -> FileAnalysisConfig:
    encrypted = str(_value(db, "file_analysis.password_encrypted", "") or "")
    stored_roots = _value(db, "file_analysis.roots", [])
    roots: list[dict[str, str]] = []
    if isinstance(stored_roots, list):
        for item in stored_roots:
            if isinstance(item, dict) and item.get("path"):
                roots.append(
                    {
                        "label": str(item.get("label") or item.get("path")),
                        "path": str(item.get("path")),
                    }
                )
    stored_excludes = _value(db, "file_analysis.excludes", DEFAULT_EXCLUDES)
    excludes = (
        _clean_excludes(stored_excludes if isinstance(stored_excludes, list) else None)
        or list(DEFAULT_EXCLUDES)
    )
    return FileAnalysisConfig(
        roots=roots,
        username=str(_value(db, "file_analysis.username", "") or ""),
        password=(decrypt_secret(encrypted) or "") if encrypted else "",
        unused_months=int(str(_value(db, "file_analysis.unused_months", 24) or 24)),
        hash_duplicates=bool(_value(db, "file_analysis.hash_duplicates", True)),
        excludes=excludes,
        timeout_minutes=int(str(_value(db, "file_analysis.timeout_minutes", 120) or 120)),
    )


def get_settings(db: Session) -> FileAnalysisConfigRead:
    config = get_config(db)
    return FileAnalysisConfigRead(
        roots=[FileAnalysisRoot(**root) for root in config.roots],
        username=config.username,
        password_set=bool(config.password),
        unused_months=config.unused_months,
        hash_duplicates=config.hash_duplicates,
        excludes=config.excludes,
        timeout_minutes=config.timeout_minutes,
    )


def update_settings(
    db: Session,
    payload: FileAnalysisConfigUpdate,
    *,
    actor: User,
    request: Request | None = None,
) -> FileAnalysisConfigRead:
    roots = _clean_roots(payload.roots)
    before = get_settings(db).model_dump()
    _set_value(db, "file_analysis.roots", roots)
    _set_value(db, "file_analysis.username", payload.username.strip())
    _set_value(db, "file_analysis.unused_months", payload.unused_months)
    _set_value(db, "file_analysis.hash_duplicates", payload.hash_duplicates)
    _set_value(
        db,
        "file_analysis.excludes",
        _clean_excludes(payload.excludes) or list(DEFAULT_EXCLUDES),
    )
    _set_value(db, "file_analysis.timeout_minutes", payload.timeout_minutes)
    if payload.password:
        _set_value(
            db,
            "file_analysis.password_encrypted",
            encrypt_secret(payload.password) or "",
            is_secret=True,
            description="Mot de passe du compte AD d'analyse fichiers, chiffré",
        )
    write_audit(
        db,
        module="file_analysis",
        action="file_analysis_settings_updated",
        actor=actor,
        entity_type="setting",
        entity_id="file_analysis",
        entity_label="Analyse des fichiers",
        before=before,
        after={
            "roots": roots,
            "username": payload.username.strip(),
            "unused_months": payload.unused_months,
            "hash_duplicates": payload.hash_duplicates,
            "timeout_minutes": payload.timeout_minutes,
            "password_changed": bool(payload.password),
        },
        request=request,
    )
    db.commit()
    return get_settings(db)


def _scan_env(config: FileAnalysisConfig) -> dict[str, str]:
    env = os.environ.copy()
    env["SIPSCAN_USERNAME"] = config.username
    env["SIPSCAN_PASSWORD"] = config.password
    env["SIPSCAN_EXCLUDES"] = ";".join(config.excludes)
    env["SIPSCAN_HASH"] = "1" if config.hash_duplicates else "0"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _powershell_command(
    roots_file: str, output_file: str, progress_file: str, *, test_only: bool
) -> list[str]:
    command = [
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(SCRIPT_PATH),
        "-RootsJson",
        roots_file,
        "-Output",
        output_file,
    ]
    if progress_file:
        command += ["-ProgressFile", progress_file]
    if test_only:
        command += ["-TestOnly"]
    return command


def _parse_iso(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _parse_scan_output(path: Path) -> tuple[list[FileAnalysisRootStat], list[dict[str, Any]], bool]:
    roots: list[FileAnalysisRootStat] = []
    files: list[dict[str, Any]] = []
    hashes: dict[str, str] = {}
    done = False
    if not path.exists():
        return roots, files, done
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(payload, dict):
                continue
            kind = payload.get("type")
            if kind == "root":
                roots.append(
                    FileAnalysisRootStat(
                        label=str(payload.get("label") or ""),
                        path=str(payload.get("path") or ""),
                        ok=bool(payload.get("ok")),
                        files=int(payload.get("files") or 0),
                        error=str(payload.get("error") or "") or None,
                    )
                )
            elif kind == "file":
                files.append(payload)
            elif kind == "hash":
                key = str(payload.get("path") or "").lower()
                digest = str(payload.get("hash") or "")
                if key and digest:
                    hashes[key] = digest
            elif kind == "done":
                done = True
    if hashes:
        for item in files:
            if item.get("hash"):
                continue
            resolved = hashes.get(str(item.get("path") or "").lower())
            if resolved:
                item["hash"] = resolved
    return roots, files, done


def test_access(
    db: Session, *, actor: User, request: Request | None = None
) -> FileAnalysisTestResponse:
    config = get_config(db)
    if not config.roots:
        raise ValidationAppError(
            "Ajoutez au moins un chemin à analyser dans l'administration."
        )
    temp_dir = tempfile.mkdtemp(prefix="si-pilot-files-test-")
    try:
        roots_file = os.path.join(temp_dir, "roots.json")
        output_file = os.path.join(temp_dir, "output.jsonl")
        with open(roots_file, "w", encoding="utf-8") as handle:
            json.dump(config.roots, handle, ensure_ascii=False)
        try:
            result = subprocess.run(
                _powershell_command(roots_file, output_file, "", test_only=True),
                env=_scan_env(config),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ValidationAppError(
                "Test d'accès : délai dépassé (120 s)."
            ) from exc
        except OSError as exc:
            raise ValidationAppError(
                f"Test d'accès impossible : {exc}"
            ) from exc
        roots, _, _ = _parse_scan_output(Path(output_file))
        if not roots and result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip()[:300]
            raise ValidationAppError(
                f"Test d'accès impossible : {detail or 'échec du script d analyse.'}"
            )
        results = [
            FileAnalysisRootTest(
                label=root.label,
                path=root.path,
                ok=root.ok,
                error=root.error,
            )
            for root in roots
        ]
        ok = bool(results) and all(item.ok for item in results)
        write_audit(
            db,
            module="file_analysis",
            action="file_analysis_access_tested",
            actor=actor,
            entity_type="setting",
            entity_id="file_analysis",
            entity_label="Analyse des fichiers",
            after={"roots": [item.model_dump() for item in results]},
            request=request,
        )
        db.commit()
        return FileAnalysisTestResponse(ok=ok, results=results)
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def _months_ago(value: datetime, months: int) -> datetime:
    year = value.year - (months // 12)
    month = value.month - (months % 12)
    if month <= 0:
        month += 12
        year -= 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


def _compute_stats(
    rows: list[dict[str, Any]], unused_months: int, now: datetime
) -> dict[str, int]:
    total_files = len(rows)
    total_size = sum(int(row["size"]) for row in rows)
    hashes: dict[str, list[int]] = {}
    for row in rows:
        digest = row.get("hash")
        if digest:
            hashes.setdefault(str(digest), []).append(int(row["size"]))
    duplicate_groups = 0
    waste = 0
    for sizes in hashes.values():
        if len(sizes) > 1:
            duplicate_groups += 1
            waste += sum(sizes) - max(sizes)
    cutoff = _months_ago(now, unused_months)
    unused_files = 0
    unused_size = 0
    for row in rows:
        modified = row.get("file_modified_at")
        if modified is not None and modified < cutoff:
            unused_files += 1
            unused_size += int(row["size"])
    return {
        "total_files": total_files,
        "total_size": total_size,
        "duplicate_groups": duplicate_groups,
        "duplicate_waste_size": waste,
        "unused_files": unused_files,
        "unused_size": unused_size,
    }


def _entry_rows(
    scan_id: Any,
    files: list[dict[str, Any]],
    *,
    now: datetime,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for payload in files:
        path = str(payload.get("path") or "").strip()
        if not path:
            continue
        key = path.lower()
        if key in seen:
            continue
        seen.add(key)
        rows.append(
            {
                "id": uuid4(),
                "scan_id": scan_id,
                "root_label": str(payload.get("root_label") or ""),
                "root_path": str(payload.get("root_path") or ""),
                "path": path,
                "folder": str(payload.get("folder") or ""),
                "name": str(payload.get("name") or Path(path).name),
                "extension": str(payload.get("extension") or "").lower(),
                "size": int(payload.get("size") or 0),
                "file_modified_at": _parse_iso(payload.get("modified_at")),
                "file_created_at": _parse_iso(payload.get("created_at")),
                "file_accessed_at": _parse_iso(payload.get("accessed_at")),
                "creator": str(payload.get("creator") or "") or None,
                "hash": str(payload.get("hash") or "") or None,
                "created_at": now,
                "updated_at": now,
            }
        )
    return rows


def _scan_read(scan: FileScan) -> FileScanRead:
    roots: list[FileAnalysisRootStat] = []
    if scan.roots_json:
        try:
            data = json.loads(scan.roots_json)
        except json.JSONDecodeError:
            data = []
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict):
                    roots.append(
                        FileAnalysisRootStat(
                            label=str(item.get("label") or ""),
                            path=str(item.get("path") or ""),
                            ok=bool(item.get("ok", True)),
                            files=int(item.get("files") or 0),
                            error=str(item.get("error") or "") or None,
                        )
                    )
    return FileScanRead(
        id=scan.id,
        status=scan.status,
        started_at=scan.started_at,
        finished_at=scan.finished_at,
        duration_seconds=scan.duration_seconds,
        total_files=scan.total_files,
        total_size=scan.total_size,
        duplicate_groups=scan.duplicate_groups,
        duplicate_waste_size=scan.duplicate_waste_size,
        unused_files=scan.unused_files,
        unused_size=scan.unused_size,
        progress_phase=scan.progress_phase,
        progress_root=scan.progress_root,
        progress_files=scan.progress_files,
        error=scan.error,
        roots=roots,
    )


def _entry_read(entry: FileEntry) -> FileEntryRead:
    return FileEntryRead(
        id=entry.id,
        root_label=entry.root_label,
        root_path=entry.root_path,
        path=entry.path,
        folder=entry.folder,
        name=entry.name,
        extension=entry.extension,
        size=entry.size,
        modified_at=entry.file_modified_at,
        created_at=entry.file_created_at,
        accessed_at=entry.file_accessed_at,
        creator=entry.creator,
        hash=entry.hash,
    )


def _unused_condition(db: Session) -> Any:
    cutoff = _months_ago(datetime.now(UTC), get_config(db).unused_months)
    return FileEntry.file_modified_at.is_not(None) & (
        FileEntry.file_modified_at < cutoff
    )


def _entry_filters(
    db: Session,
    scan_id: Any,
    *,
    root: str | None = None,
    folder: str | None = None,
    extension: str | None = None,
    creator: str | None = None,
    unused_only: bool = False,
    q: str | None = None,
) -> list[Any]:
    filters: list[Any] = [FileEntry.scan_id == scan_id]
    term = (q or "").strip()
    if term:
        pattern = f"%{term}%"
        filters.append(
            or_(FileEntry.name.ilike(pattern), FileEntry.path.ilike(pattern))
        )
    if root:
        filters.append(FileEntry.root_label == root)
    if folder:
        db_folder = folder.replace("/", "\\").strip("\\")
        if db_folder:
            filters.append(
                or_(
                    FileEntry.folder == db_folder,
                    FileEntry.folder.startswith(f"{db_folder}\\", autoescape=True),
                )
            )
    if extension:
        filters.append(
            FileEntry.extension
            == ("" if extension == "__none__" else extension.lower())
        )
    if creator:
        filters.append(FileEntry.creator == creator)
    if unused_only:
        filters.append(_unused_condition(db))
    return filters


def _running_scan(db: Session) -> FileScan | None:
    return db.scalar(
        select(FileScan)
        .where(FileScan.status == "running")
        .order_by(FileScan.started_at.desc())
        .limit(1)
    )


def _latest_scan(db: Session, status: str = "success") -> FileScan | None:
    return db.scalar(
        select(FileScan)
        .where(FileScan.status == status)
        .order_by(FileScan.started_at.desc())
        .limit(1)
    )


def mark_interrupted_scans() -> int:
    now = datetime.now(UTC)
    with SessionLocal() as db:
        scans = db.scalars(select(FileScan).where(FileScan.status == "running")).all()
        for scan in scans:
            scan.status = "error"
            scan.error = "Analyse interrompue par l'arrêt ou le redémarrage du serveur."
            scan.finished_at = now
            scan.progress_phase = "error"
        if scans:
            db.commit()
        return len(scans)


def start_scan(
    db: Session, *, actor: User, request: Request | None = None
) -> FileScanRead:
    config = get_config(db)
    if not config.roots:
        raise ValidationAppError(
            "Ajoutez au moins un chemin à analyser dans Administration → Analyse fichiers."
        )
    now = datetime.now(UTC)
    running = _running_scan(db)
    if running is not None:
        updated = running.updated_at
        if updated is not None and updated.tzinfo is None:
            updated = updated.replace(tzinfo=UTC)
        if updated is not None and (now - updated) > timedelta(minutes=2):
            running.status = "error"
            running.error = "Analyse interrompue (arrêt ou redémarrage du serveur)."
            running.finished_at = now
            running.progress_phase = "error"
            db.commit()
        else:
            raise ValidationAppError("Une analyse est déjà en cours.")
    scan = FileScan(
        status="running",
        started_at=now,
        progress_phase="starting",
        progress_root="",
        progress_files=0,
        roots_json=json.dumps(config.roots, ensure_ascii=False),
        triggered_by_id=actor.id,
    )
    db.add(scan)
    db.commit()
    db.refresh(scan)
    write_audit(
        db,
        module="file_analysis",
        action="file_analysis_scan_started",
        actor=actor,
        entity_type="file_scan",
        entity_id=str(scan.id),
        entity_label="Analyse des fichiers",
        after={"roots": config.roots},
        request=request,
    )
    db.commit()
    scan_id = scan.id
    thread = threading.Thread(target=_run_scan, args=(scan_id,), daemon=True)
    thread.start()
    return _scan_read(scan)


def _run_scan(scan_id: Any) -> None:
    temp_dir = tempfile.mkdtemp(prefix="si-pilot-files-scan-")
    try:
        with SessionLocal() as db:
            scan = db.get(FileScan, scan_id)
            if scan is None:
                return
            config = get_config(db)
            roots = config.roots
            if scan.roots_json:
                try:
                    stored = json.loads(scan.roots_json)
                    if isinstance(stored, list) and stored:
                        roots = stored
                except json.JSONDecodeError:
                    pass
            if not roots:
                raise ValidationAppError("Aucun chemin à analyser.")
            roots_file = os.path.join(temp_dir, "roots.json")
            output_file = os.path.join(temp_dir, "output.jsonl")
            progress_file = os.path.join(temp_dir, "progress.json")
            with open(roots_file, "w", encoding="utf-8") as handle:
                json.dump(roots, handle, ensure_ascii=False)

            creationflags = 0
            if os.name == "nt":
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            started = time.time()
            process = subprocess.Popen(
                _powershell_command(roots_file, output_file, progress_file, test_only=False),
                env=_scan_env(config),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=creationflags,
            )
            last_progress: tuple[str | None, str | None, int | None] = (None, None, None)
            timeout_seconds = max(60, config.timeout_minutes * 60)
            last_activity = started
            while process.poll() is None:
                if time.time() - last_activity > timeout_seconds:
                    process.kill()
                    with contextlib.suppress(subprocess.TimeoutExpired):
                        process.wait(timeout=5)
                    raise ValidationAppError(
                        "Analyse interrompue : aucune progression depuis "
                        f"{config.timeout_minutes} minutes."
                    )
                try:
                    if os.path.exists(progress_file):
                        with open(progress_file, encoding="utf-8") as handle:
                            progress = json.load(handle)
                        triple = (
                            str(progress.get("phase") or "enumeration"),
                            str(progress.get("root") or ""),
                            int(progress.get("files") or 0),
                        )
                        if triple != last_progress:
                            last_progress = triple
                            last_activity = time.time()
                            scan.progress_phase = triple[0]
                            scan.progress_root = triple[1]
                            scan.progress_files = triple[2]
                            db.commit()
                except (OSError, ValueError, json.JSONDecodeError):
                    pass
                time.sleep(0.7)

            stdout, stderr = process.communicate()
            roots_stats, files, done = _parse_scan_output(Path(output_file))
            if not done and process.returncode != 0:
                detail = (stderr or stdout or "").strip()[:500]
                raise ValidationAppError(
                    f"Le script d'analyse a échoué : {detail or 'code ' + str(process.returncode)}"
                )
            if roots_stats and not any(root.ok for root in roots_stats):
                details = " ; ".join(
                    f"{root.label} : {root.error or 'inaccessible'}" for root in roots_stats
                )
                raise ValidationAppError(f"Aucun chemin accessible — {details[:800]}")

            now = datetime.now(UTC)
            rows = _entry_rows(scan_id, files, now=now)
            stats = _compute_stats(rows, config.unused_months, now)
            for row in rows:
                row["scan_id"] = scan_id

            db.execute(delete(FileEntry).where(FileEntry.scan_id != scan_id))
            chunk_size = 1000
            for index in range(0, len(rows), chunk_size):
                db.execute(insert(FileEntry), rows[index : index + chunk_size])

            elapsed = int(time.time() - started)
            scan.status = "success"
            scan.finished_at = now
            scan.duration_seconds = elapsed
            scan.roots_json = json.dumps(
                [root.model_dump() for root in roots_stats], ensure_ascii=False
            )
            scan.total_files = stats["total_files"]
            scan.total_size = stats["total_size"]
            scan.duplicate_groups = stats["duplicate_groups"]
            scan.duplicate_waste_size = stats["duplicate_waste_size"]
            scan.unused_files = stats["unused_files"]
            scan.unused_size = stats["unused_size"]
            scan.progress_phase = "done"
            scan.progress_files = stats["total_files"]
            scan.error = None
            db.commit()
    except Exception as exc:  # noqa: BLE001
        try:
            with SessionLocal() as db:
                scan = db.get(FileScan, scan_id)
                if scan is not None and scan.status == "running":
                    scan.status = "error"
                    scan.finished_at = datetime.now(UTC)
                    scan.error = str(exc)[:1500]
                    scan.progress_phase = "error"
                    db.commit()
        except Exception:  # noqa: BLE001
            pass
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def _duplicate_groups(
    db: Session, filters: list[Any], *, limit_groups: int = 8
) -> list[FileDuplicateGroup]:
    rows = db.execute(
        select(FileEntry.hash, func.count(), func.sum(FileEntry.size))
        .where(*filters, FileEntry.hash.is_not(None))
        .group_by(FileEntry.hash)
        .having(func.count() > 1)
        .order_by((func.sum(FileEntry.size) - func.max(FileEntry.size)).desc())
        .limit(limit_groups)
    ).all()
    hashes = [str(row[0]) for row in rows if row[0]]
    if not hashes:
        return []
    entries = db.scalars(
        select(FileEntry)
        .where(*filters, FileEntry.hash.in_(hashes))
        .order_by(FileEntry.size.desc(), FileEntry.name.asc())
    ).all()
    grouped: dict[str, list[FileEntry]] = {}
    for entry in entries:
        grouped.setdefault(str(entry.hash), []).append(entry)
    result: list[FileDuplicateGroup] = []
    for digest in hashes:
        items = grouped.get(digest, [])
        if len(items) < 2:
            continue
        total = sum(item.size for item in items)
        largest = max(item.size for item in items)
        result.append(
            FileDuplicateGroup(
                hash=digest,
                size=largest,
                waste=total - largest,
                files=[_entry_read(item) for item in items[:25]],
            )
        )
    return result


def list_duplicate_groups(
    db: Session,
    *,
    limit_groups: int = 50,
    root: str | None = None,
    folder: str | None = None,
    extension: str | None = None,
    creator: str | None = None,
    unused_only: bool = False,
    q: str | None = None,
) -> list[FileDuplicateGroup]:
    scan = _latest_scan(db)
    if scan is None:
        return []
    filters = _entry_filters(
        db,
        scan.id,
        root=root,
        folder=folder,
        extension=extension,
        creator=creator,
        unused_only=unused_only,
        q=q,
    )
    return _duplicate_groups(db, filters, limit_groups=limit_groups)


def _fetch_buckets(
    db: Session, filters: list[Any], *, limit: int
) -> tuple[list[FileAnalysisBucket], list[FileAnalysisBucket], int, int]:
    extensions = [
        FileAnalysisBucket(
            key=str(row[0] or "(sans extension)"),
            files=int(row[1]),
            size=int(row[2] or 0),
        )
        for row in db.execute(
            select(FileEntry.extension, func.count(), func.sum(FileEntry.size))
            .where(*filters)
            .group_by(FileEntry.extension)
            .order_by(func.sum(FileEntry.size).desc())
            .limit(limit)
        ).all()
    ]
    creators = [
        FileAnalysisBucket(
            key=str(row[0]), files=int(row[1]), size=int(row[2] or 0)
        )
        for row in db.execute(
            select(FileEntry.creator, func.count(), func.sum(FileEntry.size))
            .where(
                *filters,
                FileEntry.creator.is_not(None),
                FileEntry.creator != "",
            )
            .group_by(FileEntry.creator)
            .order_by(func.sum(FileEntry.size).desc())
            .limit(limit)
        ).all()
    ]
    unknown = db.execute(
        select(func.count(), func.coalesce(func.sum(FileEntry.size), 0)).where(
            *filters,
            or_(FileEntry.creator.is_(None), FileEntry.creator == ""),
        )
    ).one()
    return extensions, creators, int(unknown[0] or 0), int(unknown[1] or 0)


def get_overview(
    db: Session,
    *,
    root: str | None = None,
    folder: str | None = None,
    extension: str | None = None,
    creator: str | None = None,
    unused_only: bool = False,
    q: str | None = None,
) -> FileAnalysisOverview:
    config = get_config(db)
    running = _running_scan(db)
    latest = _latest_scan(db)
    scans = db.scalars(
        select(FileScan).order_by(FileScan.started_at.desc()).limit(15)
    ).all()
    history = db.scalars(
        select(FileScan)
        .where(FileScan.status == "success")
        .order_by(FileScan.started_at.desc())
        .limit(12)
    ).all()
    evolution = [
        FileAnalysisEvolutionPoint(
            date=scan.started_at,
            files=scan.total_files,
            size=scan.total_size,
        )
        for scan in reversed(history)
    ]
    overview = FileAnalysisOverview(
        latest_scan=_scan_read(latest) if latest else None,
        running_scan=_scan_read(running) if running else None,
        evolution=evolution,
        unused_threshold_months=config.unused_months,
        scans=[_scan_read(scan) for scan in scans],
    )
    if latest is None:
        return overview

    scan_read = _scan_read(latest)
    base_filters: list[Any] = [FileEntry.scan_id == latest.id]
    overview.filter_options = FileAnalysisFilterOptions(
        roots=scan_read.roots,
        extensions=[
            str(row[0])
            for row in db.execute(
                select(FileEntry.extension)
                .where(*base_filters)
                .distinct()
                .order_by(FileEntry.extension)
            ).all()
        ],
        creators=sorted(
            [
                str(row[0])
                for row in db.execute(
                    select(FileEntry.creator)
                    .where(
                        *base_filters,
                        FileEntry.creator.is_not(None),
                        FileEntry.creator != "",
                    )
                    .distinct()
                ).all()
            ],
            key=lambda value: (value.casefold(), value),
        ),
    )

    filters = _entry_filters(
        db,
        latest.id,
        root=root,
        folder=folder,
        extension=extension,
        creator=creator,
        unused_only=unused_only,
        q=q,
    )
    totals = db.execute(
        select(func.count(), func.coalesce(func.sum(FileEntry.size), 0)).where(*filters)
    ).one()
    total_files = int(totals[0] or 0)
    total_size = int(totals[1] or 0)
    duplicate_rows = db.execute(
        select(
            FileEntry.hash,
            func.sum(FileEntry.size) - func.max(FileEntry.size),
        )
        .where(*filters, FileEntry.hash.is_not(None))
        .group_by(FileEntry.hash)
        .having(func.count() > 1)
    ).all()
    duplicate_groups = len(duplicate_rows)
    duplicate_waste = int(sum(int(row[1] or 0) for row in duplicate_rows))
    unused_row = db.execute(
        select(func.count(), func.coalesce(func.sum(FileEntry.size), 0)).where(
            *filters, _unused_condition(db)
        )
    ).one()
    unused_files = int(unused_row[0] or 0)
    unused_size = int(unused_row[1] or 0)

    latest_read = scan_read
    latest_read.total_files = total_files
    latest_read.total_size = total_size
    latest_read.duplicate_groups = duplicate_groups
    latest_read.duplicate_waste_size = duplicate_waste
    latest_read.unused_files = unused_files
    latest_read.unused_size = unused_size
    overview.latest_scan = latest_read
    overview.roots = scan_read.roots
    overview.unused_files = unused_files
    overview.unused_size = unused_size
    overview.duplicate_waste_size = duplicate_waste

    extensions, creators, unknown_files, unknown_size = _fetch_buckets(
        db, filters, limit=12
    )
    overview.extensions = extensions
    overview.creators = creators
    overview.unknown_creator_files = unknown_files
    overview.unknown_creator_size = unknown_size

    largest = db.scalars(
        select(FileEntry)
        .where(*filters)
        .order_by(FileEntry.size.desc(), FileEntry.name.asc())
        .limit(10)
    ).all()
    overview.largest_files = [_entry_read(entry) for entry in largest]
    overview.duplicate_groups = _duplicate_groups(db, filters, limit_groups=8)
    return overview


def list_analysis_buckets(
    db: Session,
    *,
    root: str | None = None,
    folder: str | None = None,
    extension: str | None = None,
    creator: str | None = None,
    unused_only: bool = False,
    q: str | None = None,
    limit: int = 200,
) -> tuple[list[FileAnalysisBucket], list[FileAnalysisBucket], int, int]:
    scan = _latest_scan(db)
    if scan is None:
        return [], [], 0, 0
    filters = _entry_filters(
        db,
        scan.id,
        root=root,
        folder=folder,
        extension=extension,
        creator=creator,
        unused_only=unused_only,
        q=q,
    )
    return _fetch_buckets(db, filters, limit=limit)


def _tree_from_folders(
    label: str,
    root_path: str,
    aggregates: dict[str, tuple[int, int]],
    reference_total: int,
) -> FileTreeRoot:
    nodes: dict[str, dict[str, Any]] = {
        "": {
            "name": label,
            "path": "",
            "size": 0,
            "files": 0,
            "direct_size": 0,
            "direct_files": 0,
            "children": [],
        }
    }
    for folder, (direct_files, direct_size) in aggregates.items():
        normalized = folder.replace("\\", "/").strip("/")
        parts = [part for part in normalized.split("/") if part]
        if not parts:
            nodes[""]["direct_files"] += direct_files
            nodes[""]["direct_size"] += direct_size
            continue
        current = ""
        for part in parts:
            child = part if not current else f"{current}/{part}"
            if child not in nodes:
                nodes[child] = {
                    "name": part,
                    "path": child,
                    "size": 0,
                    "files": 0,
                    "direct_size": 0,
                    "direct_files": 0,
                    "children": [],
                }
            current = child
        nodes[current]["direct_files"] += direct_files
        nodes[current]["direct_size"] += direct_size
    for path_value in nodes:
        if not path_value:
            continue
        parent = path_value.rsplit("/", 1)[0] if "/" in path_value else ""
        nodes[parent]["children"].append(path_value)
    for path_value in sorted(nodes, key=lambda item: item.count("/"), reverse=True):
        node = nodes[path_value]
        node["size"] += node["direct_size"]
        node["files"] += node["direct_files"]
        if path_value:
            parent = path_value.rsplit("/", 1)[0] if "/" in path_value else ""
            nodes[parent]["size"] += node["size"]
            nodes[parent]["files"] += node["files"]

    def to_folder(path_value: str) -> FileTreeFolder:
        node = nodes[path_value]
        return FileTreeFolder(
            name=node["name"],
            path=node["path"],
            size=node["size"],
            files=node["files"],
            direct_size=node["direct_size"],
            direct_files=node["direct_files"],
            percent=round(node["size"] / reference_total * 100, 1)
            if reference_total
            else 0.0,
            children=sorted(
                (to_folder(child) for child in node["children"]),
                key=lambda child: (-child.size, child.name.lower()),
            ),
        )

    root_node = nodes[""]
    return FileTreeRoot(
        label=label,
        path=root_path,
        size=root_node["size"],
        files=root_node["files"],
        percent=0.0,
        children=sorted(
            (to_folder(child) for child in root_node["children"]),
            key=lambda child: (-child.size, child.name.lower()),
        ),
    )


def get_tree(
    db: Session,
    *,
    root: str | None = None,
    folder: str | None = None,
    extension: str | None = None,
    creator: str | None = None,
    unused_only: bool = False,
    q: str | None = None,
) -> FileAnalysisTree:
    scan = _latest_scan(db)
    if scan is None:
        return FileAnalysisTree()
    filters = _entry_filters(
        db,
        scan.id,
        root=root,
        folder=folder,
        extension=extension,
        creator=creator,
        unused_only=unused_only,
        q=q,
    )
    rows = db.execute(
        select(
            FileEntry.root_label,
            FileEntry.folder,
            func.count(),
            func.sum(FileEntry.size),
        )
        .where(*filters)
        .group_by(FileEntry.root_label, FileEntry.folder)
    ).all()
    aggregates: dict[str, dict[str, tuple[int, int]]] = {}
    for label_value, folder_value, count, size in rows:
        label_key = str(label_value or "")
        normalized = str(folder_value or "").replace("\\", "/").strip("/")
        bucket = aggregates.setdefault(label_key, {})
        previous = bucket.get(normalized, (0, 0))
        bucket[normalized] = (previous[0] + int(count or 0), previous[1] + int(size or 0))
    meta: dict[str, str] = {}
    for item in _scan_read(scan).roots:
        meta[item.label] = item.path
    global_total = sum(
        size for bucket in aggregates.values() for _, size in bucket.values()
    )
    roots: list[FileTreeRoot] = []
    labels = set(aggregates) | set(meta)
    for label_key in labels:
        if root and label_key != root:
            continue
        bucket = aggregates.get(label_key, {})
        root_total = sum(size for _, size in bucket.values())
        tree = _tree_from_folders(
            label_key, meta.get(label_key, ""), bucket, root_total or 1
        )
        tree.percent = round(root_total / global_total * 100, 1) if global_total else 0.0
        tree.size = root_total
        tree.files = sum(files for files, _ in bucket.values())
        roots.append(tree)
    roots.sort(key=lambda item: (-item.size, item.label.lower()))
    return FileAnalysisTree(
        total_size=global_total,
        total_files=sum(root.files for root in roots),
        roots=roots,
    )


def list_files(
    db: Session,
    *,
    q: str | None = None,
    root: str | None = None,
    folder: str | None = None,
    extension: str | None = None,
    creator: str | None = None,
    unused_only: bool = False,
    sort: str = "size_desc",
    page: int = 1,
    page_size: int = 50,
) -> FileEntryPage:
    scan = _latest_scan(db)
    if scan is None:
        return FileEntryPage(total=0, page=page, page_size=page_size, rows=[])
    filters = _entry_filters(
        db,
        scan.id,
        q=q,
        root=root,
        folder=folder,
        extension=extension,
        creator=creator,
        unused_only=unused_only,
    )
    order_by = _order_columns(sort)
    total = int(
        db.scalar(select(func.count()).select_from(FileEntry).where(*filters)) or 0
    )
    page_size = max(1, min(page_size, 200))
    page = max(1, page)
    rows = db.scalars(
        select(FileEntry)
        .where(*filters)
        .order_by(*order_by)
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    return FileEntryPage(
        total=total,
        page=page,
        page_size=page_size,
        rows=[_entry_read(entry) for entry in rows],
    )


def _order_columns(sort: str) -> tuple[Any, ...]:
    order_map: dict[str, tuple[Any, ...]] = {
        "size_desc": (FileEntry.size.desc(), FileEntry.name.asc()),
        "size_asc": (FileEntry.size.asc(), FileEntry.name.asc()),
        "modified_desc": (FileEntry.file_modified_at.desc().nullslast(), FileEntry.name.asc()),
        "modified_asc": (FileEntry.file_modified_at.asc().nullslast(), FileEntry.name.asc()),
        "name_asc": (FileEntry.name.asc(),),
    }
    return order_map.get(sort, (FileEntry.size.desc(), FileEntry.name.asc()))


def list_files_for_export(
    db: Session,
    *,
    q: str | None = None,
    root: str | None = None,
    folder: str | None = None,
    extension: str | None = None,
    creator: str | None = None,
    unused_only: bool = False,
    sort: str = "size_desc",
    limit: int = 20000,
) -> tuple[int, list[FileEntryRead]]:
    scan = _latest_scan(db)
    if scan is None:
        return 0, []
    filters = _entry_filters(
        db,
        scan.id,
        q=q,
        root=root,
        folder=folder,
        extension=extension,
        creator=creator,
        unused_only=unused_only,
    )
    total = int(
        db.scalar(select(func.count()).select_from(FileEntry).where(*filters)) or 0
    )
    rows = db.scalars(
        select(FileEntry)
        .where(*filters)
        .order_by(*_order_columns(sort))
        .limit(max(1, limit))
    ).all()
    return total, [_entry_read(entry) for entry in rows]


def get_scan_status(db: Session) -> FileAnalysisStatus:
    running = _running_scan(db)
    latest = _latest_scan(db)
    return FileAnalysisStatus(
        running_scan=_scan_read(running) if running else None,
        latest_scan=_scan_read(latest) if latest else None,
    )
