from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.db.session import get_db
from app.models.auth import User
from app.schemas.file_analysis import (
    FileAnalysisConfigRead,
    FileAnalysisConfigUpdate,
    FileAnalysisFolderList,
    FileAnalysisOverview,
    FileAnalysisScanRequest,
    FileAnalysisStatus,
    FileAnalysisTestResponse,
    FileAnalysisTree,
    FileDuplicateGroup,
    FileEntryPage,
    FileScanRead,
)
from app.services import file_analysis_service

router = APIRouter(prefix="/file-analysis", tags=["Analyse des fichiers"])
admin_router = APIRouter(
    prefix="/admin/file-analysis", tags=["Administration analyse des fichiers"]
)


@router.get("/overview", response_model=FileAnalysisOverview)
def overview(
    root: str | None = Query(None, max_length=180),
    roots: list[str] | None = Query(None),
    folder: str | None = Query(None, max_length=1000),
    extension: str | None = Query(None, max_length=30),
    creator: str | None = Query(None, max_length=255),
    unused_only: bool = Query(False),
    q: str | None = Query(None, max_length=200),
    _: User = Depends(require_permission("infrastructure.read")),
    db: Session = Depends(get_db),
) -> FileAnalysisOverview:
    return file_analysis_service.get_overview(
        db,
        root=root,
        roots=roots,
        folder=folder,
        extension=extension,
        creator=creator,
        unused_only=unused_only,
        q=q,
    )


@router.get("/status", response_model=FileAnalysisStatus)
def status(
    _: User = Depends(require_permission("infrastructure.read")),
    db: Session = Depends(get_db),
) -> FileAnalysisStatus:
    return file_analysis_service.get_scan_status(db)


@router.post("/scan", response_model=FileScanRead)
def start_scan(
    request: Request,
    payload: FileAnalysisScanRequest | None = None,
    actor: User = Depends(require_permission("infrastructure.update")),
    db: Session = Depends(get_db),
) -> FileScanRead:
    return file_analysis_service.start_scan(
        db, actor=actor, request=request, payload=payload
    )


@router.get("/folders", response_model=FileAnalysisFolderList)
def folders(
    root: str = Query(..., max_length=180),
    path: str = Query("", max_length=1000),
    _: User = Depends(require_permission("infrastructure.read")),
    db: Session = Depends(get_db),
) -> FileAnalysisFolderList:
    return file_analysis_service.list_scope_folders(db, root_label=root, path=path)


@router.get("/files", response_model=FileEntryPage)
def files(
    q: str | None = Query(None, max_length=200),
    root: str | None = Query(None, max_length=180),
    roots: list[str] | None = Query(None),
    folder: str | None = Query(None, max_length=1000),
    extension: str | None = Query(None, max_length=30),
    creator: str | None = Query(None, max_length=255),
    unused_only: bool = Query(False),
    sort: str = Query("size_desc", max_length=30),
    page: int = Query(1, ge=1, le=100000),
    page_size: int = Query(50, ge=1, le=200),
    _: User = Depends(require_permission("infrastructure.read")),
    db: Session = Depends(get_db),
) -> FileEntryPage:
    return file_analysis_service.list_files(
        db,
        q=q,
        root=root,
        roots=roots,
        folder=folder,
        extension=extension,
        creator=creator,
        unused_only=unused_only,
        sort=sort,
        page=page,
        page_size=page_size,
    )


@router.get("/duplicates", response_model=list[FileDuplicateGroup])
def duplicates(
    limit: int = Query(50, ge=1, le=200),
    root: str | None = Query(None, max_length=180),
    roots: list[str] | None = Query(None),
    folder: str | None = Query(None, max_length=1000),
    extension: str | None = Query(None, max_length=30),
    creator: str | None = Query(None, max_length=255),
    unused_only: bool = Query(False),
    q: str | None = Query(None, max_length=200),
    _: User = Depends(require_permission("infrastructure.read")),
    db: Session = Depends(get_db),
) -> list[FileDuplicateGroup]:
    return file_analysis_service.list_duplicate_groups(
        db,
        limit_groups=limit,
        root=root,
        roots=roots,
        folder=folder,
        extension=extension,
        creator=creator,
        unused_only=unused_only,
        q=q,
    )


@router.get("/tree", response_model=FileAnalysisTree)
def tree(
    root: str | None = Query(None, max_length=180),
    roots: list[str] | None = Query(None),
    folder: str | None = Query(None, max_length=1000),
    extension: str | None = Query(None, max_length=30),
    creator: str | None = Query(None, max_length=255),
    unused_only: bool = Query(False),
    q: str | None = Query(None, max_length=200),
    _: User = Depends(require_permission("infrastructure.read")),
    db: Session = Depends(get_db),
) -> FileAnalysisTree:
    return file_analysis_service.get_tree(
        db,
        root=root,
        roots=roots,
        folder=folder,
        extension=extension,
        creator=creator,
        unused_only=unused_only,
        q=q,
    )


@admin_router.get("/config", response_model=FileAnalysisConfigRead)
def get_config(
    _: User = Depends(require_permission("admin.settings.read")),
    db: Session = Depends(get_db),
) -> FileAnalysisConfigRead:
    return file_analysis_service.get_settings(db)


@admin_router.put("/config", response_model=FileAnalysisConfigRead)
def update_config(
    payload: FileAnalysisConfigUpdate,
    request: Request,
    actor: User = Depends(require_permission("admin.settings.manage")),
    db: Session = Depends(get_db),
) -> FileAnalysisConfigRead:
    return file_analysis_service.update_settings(
        db, payload, actor=actor, request=request
    )


@admin_router.post("/test", response_model=FileAnalysisTestResponse)
def test_access(
    request: Request,
    actor: User = Depends(require_permission("admin.settings.manage")),
    db: Session = Depends(get_db),
) -> FileAnalysisTestResponse:
    return file_analysis_service.test_access(db, actor=actor, request=request)
