from __future__ import annotations

import calendar
import contextlib
import fnmatch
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
    FileAnalysisFolderList,
    FileAnalysisOverview,
    FileAnalysisRoot,
    FileAnalysisRootStat,
    FileAnalysisRootTest,
    FileAnalysisScanRequest,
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
    read_office_creators: bool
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


def _normalize_scope_folder(value: str | None) -> str:
    cleaned = (value or "").replace("\\", "/").strip()
    if not cleaned or cleaned == "/":
        return ""
    if cleaned.startswith("/") or (len(cleaned) > 1 and cleaned[1] == ":"):
        raise ValidationAppError(
            "Le dossier doit être relatif au lecteur sélectionné."
        )
    parts = [part.strip() for part in cleaned.split("/") if part.strip() not in ("", ".")]
    if any(part == ".." or ":" in part for part in parts):
        raise ValidationAppError("Dossier relatif invalide.")
    return "/".join(parts)


def _join_root_path(base: str, relative: str) -> str:
    if not relative:
        return base
    sep = "\\" if ("\\" in base or (len(base) > 1 and base[1] == ":")) else "/"
    return base.rstrip("\\/") + sep + relative.replace("/", sep)


def _folder_matches_excludes(name: str, patterns: list[str]) -> bool:
    lowered = name.lower()
    return any(fnmatch.fnmatch(lowered, pattern.lower()) for pattern in patterns)


def _scope_contains(
    previous_root: str,
    previous_folder: str,
    new_root: str,
    new_folder: str,
) -> bool:
    if not previous_root:
        return True
    if previous_root != new_root:
        return False
    if not previous_folder:
        return True
    return new_folder == previous_folder or new_folder.startswith(
        f"{previous_folder}/"
    )


def _scope_roots(
    config: FileAnalysisConfig,
    root_label: str | None,
    folder: str | None,
) -> tuple[list[dict[str, str]], str, str]:
    relative = _normalize_scope_folder(folder)
    selected_root: dict[str, str] | None = None
    if root_label:
        selected_root = next(
            (item for item in config.roots if item["label"] == root_label), None
        )
        if selected_root is None:
            raise ValidationAppError("Lecteur sélectionné introuvable.")
    elif relative:
        if len(config.roots) == 1:
            selected_root = config.roots[0]
        elif not config.roots:
            raise ValidationAppError("Aucun lecteur n'est configuré.")
        else:
            raise ValidationAppError(
                "Choisissez le lecteur auquel appartient le dossier."
            )
    selected = [selected_root] if selected_root else config.roots
    script_roots: list[dict[str, str]] = []
    for root in selected:
        item = {"label": root["label"], "path": root["path"]}
        if selected_root and relative:
            item["scan_path"] = _join_root_path(root["path"], relative)
            item["folder_prefix"] = relative.replace("/", "\\")
        script_roots.append(item)
    scope_root = selected_root["label"] if selected_root else ""
    scope_folder = relative if selected_root else ""
    return script_roots, scope_root, scope_folder


def list_scope_folders(
    db: Session, *, root_label: str, path: str = ""
) -> FileAnalysisFolderList:
    config = get_config(db)
    root = next((item for item in config.roots if item["label"] == root_label), None)
    if root is None:
        raise ValidationAppError("Lecteur introuvable.")
    relative = _normalize_scope_folder(path)
    target = _join_root_path(root["path"], relative)
    if not os.path.isdir(target):
        raise ValidationAppError("Dossier introuvable ou inaccessible.")
    names: list[str] = []
    try:
        with os.scandir(target) as entries:
            for entry in entries:
                try:
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                if _folder_matches_excludes(entry.name, config.excludes):
                    continue
                names.append(entry.name)
                if len(names) >= 1000:
                    break
    except OSError as exc:
        raise ValidationAppError(f"Dossier inaccessible : {exc}") from exc
    names.sort(key=lambda value: (value.casefold(), value))
    return FileAnalysisFolderList(path=relative, folders=names)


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
        read_office_creators=bool(
            _value(db, "file_analysis.read_office_creators", False)
        ),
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
        read_office_creators=config.read_office_creators,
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
        "file_analysis.read_office_creators",
        payload.read_office_creators,
    )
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
            "read_office_creators": payload.read_office_creators,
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
    env["SIPSCAN_OFFICE_CREATORS"] = "1" if config.read_office_creators else "0"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _powershell_command(
    roots_file: str,
    output_file: str,
    progress_file: str,
    *,
    test_only: bool,
    baseline_file: str = "",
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
    if baseline_file:
        command += ["-BaselineFile", baseline_file]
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


def _clip(value: Any, limit: int) -> str:
    return str(value or "")[:limit]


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
                "root_label": _clip(payload.get("root_label"), 180),
                "root_path": _clip(payload.get("root_path"), 512),
                "path": path,
                "folder": str(payload.get("folder") or ""),
                "name": _clip(payload.get("name") or Path(path).name, 500),
                "extension": _clip(str(payload.get("extension") or "").lower(), 30),
                "size": int(payload.get("size") or 0),
                "file_modified_at": _parse_iso(payload.get("modified_at")),
                "file_created_at": _parse_iso(payload.get("created_at")),
                "file_accessed_at": _parse_iso(payload.get("accessed_at")),
                "creator": _clip(payload.get("creator"), 255) or None,
                "hash": _clip(payload.get("hash"), 64) or None,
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
        progress_current=scan.progress_current or "",
        progress_files=scan.progress_files,
        mode=scan.mode or "full",
        scope_root=scan.scope_root or "",
        scope_folder=scan.scope_folder or "",
        previous_scan_id=scan.previous_scan_id,
        added_files=scan.added_files or 0,
        added_size=scan.added_size or 0,
        modified_files=scan.modified_files or 0,
        modified_size=scan.modified_size or 0,
        deleted_files=scan.deleted_files or 0,
        deleted_size=scan.deleted_size or 0,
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
    scan_id: Any | None = None,
    *,
    root: str | None = None,
    roots: list[str] | None = None,
    folder: str | None = None,
    extension: str | None = None,
    creator: str | None = None,
    unused_only: bool = False,
    q: str | None = None,
) -> list[Any]:
    filters: list[Any] = []
    if scan_id is not None:
        filters.append(FileEntry.scan_id == scan_id)
    term = (q or "").strip()
    if term:
        pattern = f"%{term}%"
        filters.append(
            or_(FileEntry.name.ilike(pattern), FileEntry.path.ilike(pattern))
        )
    selected_roots = [item for item in (roots or []) if item]
    if root and root not in selected_roots:
        selected_roots.append(root)
    if selected_roots:
        filters.append(FileEntry.root_label.in_(selected_roots))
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


def _utc_timestamp(value: datetime | None) -> int | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return int(value.astimezone(UTC).timestamp())


def _iso_seconds(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _previous_entries(
    db: Session,
    *,
    roots: list[str],
    scope_folder: str,
) -> list[Any]:
    filters = _entry_filters(
        db,
        None,
        roots=roots,
        folder=scope_folder or None,
    )
    return list(
        db.execute(
            select(
                FileEntry.path,
                FileEntry.size,
                FileEntry.file_modified_at,
                FileEntry.creator,
                FileEntry.hash,
            ).where(*filters)
        ).all()
    )


def _baseline_field(value: Any) -> str:
    return str(value or "").replace("\t", " ").replace("\r", " ").replace("\n", " ")


def _write_baseline(path: str, entries: list[Any]) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        for entry in entries:
            path_value, size, modified, creator, digest = entry
            handle.write(
                "\t".join(
                    [
                        _baseline_field(path_value),
                        str(int(size or 0)),
                        _iso_seconds(modified) or "",
                        _baseline_field(creator),
                        _baseline_field(digest),
                    ]
                )
                + "\n"
            )


def _comparison_stats(previous: list[Any], rows: list[dict[str, Any]]) -> dict[str, int]:
    previous_map = {
        str(entry[0]).lower(): (
            int(entry[1] or 0),
            _utc_timestamp(entry[2]),
        )
        for entry in previous
    }
    current_map = {
        str(row["path"]).lower(): (
            int(row["size"] or 0),
            _utc_timestamp(row.get("file_modified_at")),
        )
        for row in rows
    }
    added = [key for key in current_map if key not in previous_map]
    deleted = [key for key in previous_map if key not in current_map]
    modified = [
        key
        for key, value in current_map.items()
        if key in previous_map and previous_map[key] != value
    ]
    return {
        "added_files": len(added),
        "added_size": sum(current_map[key][0] for key in added),
        "modified_files": len(modified),
        "modified_size": sum(current_map[key][0] for key in modified),
        "deleted_files": len(deleted),
        "deleted_size": sum(previous_map[key][0] for key in deleted),
    }


def start_scan(
    db: Session,
    *,
    actor: User,
    request: Request | None = None,
    payload: FileAnalysisScanRequest | None = None,
) -> FileScanRead:
    config = get_config(db)
    if not config.roots:
        raise ValidationAppError(
            "Ajoutez au moins un chemin à analyser dans Administration → Analyse fichiers."
        )
    mode = (payload.mode if payload else "auto").strip().lower() or "auto"
    if mode not in ("auto", "full", "incremental"):
        raise ValidationAppError("Mode d'analyse invalide.")
    root_label = (payload.root or "").strip() if payload else ""
    folder = payload.folder if payload else None
    script_roots, scope_root, scope_folder = _scope_roots(
        config, root_label or None, folder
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
    covered_labels = sorted(
        {str(item.get("label") or "") for item in script_roots if item.get("label")}
    )
    baseline_filters = _entry_filters(
        db,
        None,
        roots=covered_labels,
        folder=scope_folder or None,
    )
    baseline_count = int(
        db.scalar(select(func.count()).select_from(FileEntry).where(*baseline_filters))
        or 0
    )
    previous = _latest_scan(db)
    use_incremental = mode != "full" and baseline_count > 0 and previous is not None
    previous_scan_id = previous.id if use_incremental and previous else None
    actual_mode = "incremental" if previous_scan_id else "full"
    scan = FileScan(
        status="running",
        started_at=now,
        progress_phase="starting",
        progress_root="",
        progress_current="",
        progress_files=0,
        mode=actual_mode,
        scope_root=scope_root,
        scope_folder=scope_folder,
        previous_scan_id=previous_scan_id,
        roots_json=json.dumps(script_roots, ensure_ascii=False),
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
        after={
            "roots": script_roots,
            "mode": actual_mode,
            "scope_root": scope_root,
            "scope_folder": scope_folder,
            "previous_scan_id": str(previous_scan_id) if previous_scan_id else None,
        },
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
            covered_labels = sorted(
                {str(item.get("label") or "") for item in roots if isinstance(item, dict) and item.get("label")}
            )
            roots_file = os.path.join(temp_dir, "roots.json")
            output_file = os.path.join(temp_dir, "output.jsonl")
            progress_file = os.path.join(temp_dir, "progress.json")
            baseline_file = ""
            previous_entries: list[Any] = []
            if scan.previous_scan_id:
                baseline_file = os.path.join(temp_dir, "baseline.jsonl")
                previous_entries = _previous_entries(
                    db,
                    roots=covered_labels,
                    scope_folder=scan.scope_folder or "",
                )
                _write_baseline(baseline_file, previous_entries)
            with open(roots_file, "w", encoding="utf-8") as handle:
                json.dump(roots, handle, ensure_ascii=False)

            creationflags = 0
            if os.name == "nt":
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            started = time.time()
            process = subprocess.Popen(
                _powershell_command(
                    roots_file,
                    output_file,
                    progress_file,
                    test_only=False,
                    baseline_file=baseline_file,
                ),
                env=_scan_env(config),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=creationflags,
            )
            last_progress: tuple[str, str, str, int] | None = None
            timeout_seconds = max(60, config.timeout_minutes * 60)
            last_activity = started
            while process.poll() is None:
                if time.time() - last_activity > timeout_seconds:
                    process.kill()
                    with contextlib.suppress(subprocess.TimeoutExpired):
                        process.wait(timeout=5)
                    detail = ""
                    if last_progress:
                        detail = (
                            f" (phase {last_progress[0]}, {last_progress[3]} élément(s), "
                            f"{last_progress[2] or last_progress[1]})"
                        )
                    raise ValidationAppError(
                        "Analyse interrompue : aucune progression depuis "
                        f"{config.timeout_minutes} minutes{detail}."
                    )
                try:
                    if os.path.exists(progress_file):
                        with open(progress_file, encoding="utf-8") as handle:
                            progress = json.load(handle)
                        triple = (
                            str(progress.get("phase") or "enumeration"),
                            str(progress.get("root") or ""),
                            str(progress.get("current") or ""),
                            int(progress.get("files") or 0),
                        )
                        if triple != last_progress:
                            last_progress = triple
                            last_activity = time.time()
                            scan.progress_phase = triple[0]
                            scan.progress_root = triple[1]
                            scan.progress_current = triple[2]
                            scan.progress_files = triple[3]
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
            comparison = (
                _comparison_stats(previous_entries, rows)
                if scan.previous_scan_id
                else {
                    "added_files": 0,
                    "added_size": 0,
                    "modified_files": 0,
                    "modified_size": 0,
                    "deleted_files": 0,
                    "deleted_size": 0,
                }
            )
            for row in rows:
                row["scan_id"] = scan_id

            if covered_labels:
                db.execute(
                    delete(FileEntry).where(
                        FileEntry.root_label.in_(covered_labels),
                        FileEntry.scan_id != scan_id,
                    )
                )
                db.execute(delete(FileEntry).where(FileEntry.scan_id == scan_id))
            else:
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
            scan.added_files = comparison["added_files"]
            scan.added_size = comparison["added_size"]
            scan.modified_files = comparison["modified_files"]
            scan.modified_size = comparison["modified_size"]
            scan.deleted_files = comparison["deleted_files"]
            scan.deleted_size = comparison["deleted_size"]
            scan.progress_phase = "done"
            scan.progress_current = ""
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
                    message = str(exc).split("[SQL:", 1)[0].strip()
                    scan.error = (message or exc.__class__.__name__)[:1500]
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
    roots: list[str] | None = None,
    folder: str | None = None,
    extension: str | None = None,
    creator: str | None = None,
    unused_only: bool = False,
    q: str | None = None,
) -> list[FileDuplicateGroup]:
    filters = _entry_filters(
        db,
        None,
        root=root,
        roots=roots,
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


def _current_root_counts(db: Session) -> list[tuple[str, int]]:
    rows = db.execute(
        select(FileEntry.root_label, func.count()).group_by(FileEntry.root_label)
    ).all()
    return sorted(
        ((str(row[0] or ""), int(row[1] or 0)) for row in rows),
        key=lambda item: item[0].casefold(),
    )


def get_overview(
    db: Session,
    *,
    root: str | None = None,
    roots: list[str] | None = None,
    folder: str | None = None,
    extension: str | None = None,
    creator: str | None = None,
    unused_only: bool = False,
    q: str | None = None,
) -> FileAnalysisOverview:
    config = get_config(db)
    configured_paths = {item["label"]: item["path"] for item in config.roots}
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
    configured_roots = [FileAnalysisRoot(**item) for item in config.roots]
    selected_roots = [str(item) for item in (roots or []) if item]
    if root and root not in selected_roots:
        selected_roots.append(root)
    overview = FileAnalysisOverview(
        latest_scan=_scan_read(latest) if latest else None,
        running_scan=_scan_read(running) if running else None,
        evolution=evolution,
        filter_options=FileAnalysisFilterOptions(configured_roots=configured_roots),
        unused_threshold_months=config.unused_months,
        scans=[_scan_read(scan) for scan in scans],
    )
    root_counts = _current_root_counts(db)
    overview.filter_options = FileAnalysisFilterOptions(
        roots=[
            FileAnalysisRootStat(
                label=label,
                path=configured_paths.get(label, ""),
                ok=True,
                files=count,
                error=None,
            )
            for label, count in root_counts
        ],
        configured_roots=configured_roots,
        extensions=[
            str(row[0])
            for row in db.execute(
                select(FileEntry.extension)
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
                        FileEntry.creator.is_not(None),
                        FileEntry.creator != "",
                    )
                    .distinct()
                ).all()
            ],
            key=lambda value: (value.casefold(), value),
        ),
    )
    if not root_counts:
        return overview

    reference_scan = latest
    if selected_roots:
        base_scope_filters = _entry_filters(db, None, roots=selected_roots)
        reference_scan = db.scalar(
            select(FileScan)
            .where(
                FileScan.status == "success",
                FileScan.id.in_(
                    select(FileEntry.scan_id).where(*base_scope_filters)
                ),
            )
            .order_by(FileScan.started_at.desc())
            .limit(1)
        ) or latest
    if reference_scan is None:
        return overview

    filters = _entry_filters(
        db,
        None,
        roots=selected_roots or None,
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

    root_rows = db.execute(
        select(
            FileEntry.root_label,
            func.count(),
            func.coalesce(func.sum(FileEntry.size), 0),
        )
        .where(*filters)
        .group_by(FileEntry.root_label)
    ).all()
    root_stats = sorted(
        [
            FileAnalysisRootStat(
                label=str(row[0] or ""),
                path=configured_paths.get(str(row[0] or ""), ""),
                ok=True,
                files=int(row[1] or 0),
                error=None,
            )
            for row in root_rows
        ],
        key=lambda item: (-item.files, item.label.casefold()),
    )

    latest_read = _scan_read(reference_scan)
    latest_read.total_files = total_files
    latest_read.total_size = total_size
    latest_read.duplicate_groups = duplicate_groups
    latest_read.duplicate_waste_size = duplicate_waste
    latest_read.unused_files = unused_files
    latest_read.unused_size = unused_size
    latest_read.roots = root_stats
    if selected_roots:
        latest_read.previous_scan_id = None
    overview.latest_scan = latest_read
    overview.roots = root_stats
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
    roots: list[str] | None = None,
    folder: str | None = None,
    extension: str | None = None,
    creator: str | None = None,
    unused_only: bool = False,
    q: str | None = None,
    limit: int = 200,
) -> tuple[list[FileAnalysisBucket], list[FileAnalysisBucket], int, int]:
    filters = _entry_filters(
        db,
        None,
        root=root,
        roots=roots,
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
    roots: list[str] | None = None,
    folder: str | None = None,
    extension: str | None = None,
    creator: str | None = None,
    unused_only: bool = False,
    q: str | None = None,
) -> FileAnalysisTree:
    config = get_config(db)
    meta = {item["label"]: item["path"] for item in config.roots}
    filters = _entry_filters(
        db,
        None,
        root=root,
        roots=roots,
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
    global_total = sum(
        size for bucket in aggregates.values() for _, size in bucket.values()
    )
    roots_list: list[FileTreeRoot] = []
    for label_key in aggregates:
        bucket = aggregates[label_key]
        root_total = sum(size for _, size in bucket.values())
        tree = _tree_from_folders(
            label_key, meta.get(label_key, ""), bucket, root_total or 1
        )
        tree.percent = round(root_total / global_total * 100, 1) if global_total else 0.0
        tree.size = root_total
        tree.files = sum(files for files, _ in bucket.values())
        roots_list.append(tree)
    roots_list.sort(key=lambda item: (-item.size, item.label.lower()))
    return FileAnalysisTree(
        total_size=global_total,
        total_files=sum(root.files for root in roots_list),
        roots=roots_list,
    )


def list_files(
    db: Session,
    *,
    q: str | None = None,
    root: str | None = None,
    roots: list[str] | None = None,
    folder: str | None = None,
    extension: str | None = None,
    creator: str | None = None,
    unused_only: bool = False,
    sort: str = "size_desc",
    page: int = 1,
    page_size: int = 50,
) -> FileEntryPage:
    filters = _entry_filters(
        db,
        None,
        q=q,
        root=root,
        roots=roots,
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
    roots: list[str] | None = None,
    folder: str | None = None,
    extension: str | None = None,
    creator: str | None = None,
    unused_only: bool = False,
    sort: str = "size_desc",
    limit: int = 20000,
) -> tuple[int, list[FileEntryRead]]:
    filters = _entry_filters(
        db,
        None,
        q=q,
        root=root,
        roots=roots,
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
