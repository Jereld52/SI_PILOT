from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class FileAnalysisRoot(BaseModel):
    label: str = Field(min_length=1, max_length=180)
    path: str = Field(min_length=1, max_length=512)


class FileAnalysisRootStat(BaseModel):
    label: str = ""
    path: str = ""
    ok: bool = True
    files: int = 0
    error: str | None = None


class FileAnalysisConfigRead(BaseModel):
    roots: list[FileAnalysisRoot] = Field(default_factory=list)
    username: str = ""
    password_set: bool = False
    unused_months: int = 24
    hash_duplicates: bool = True
    read_office_creators: bool = False
    excludes: list[str] = Field(default_factory=list)
    timeout_minutes: int = 120


class FileAnalysisConfigUpdate(BaseModel):
    roots: list[FileAnalysisRoot] = Field(default_factory=list)
    username: str = Field(default="", max_length=255)
    password: str | None = Field(default=None, max_length=500)
    unused_months: int = Field(default=24, ge=1, le=240)
    hash_duplicates: bool = True
    read_office_creators: bool = False
    excludes: list[str] = Field(default_factory=list)
    timeout_minutes: int = Field(default=120, ge=1, le=1440)


class FileAnalysisScanRequest(BaseModel):
    mode: str = Field(default="auto", max_length=20)
    root: str | None = Field(default=None, max_length=180)
    folder: str | None = Field(default=None, max_length=1000)


class FileAnalysisFolderList(BaseModel):
    path: str = ""
    folders: list[str] = Field(default_factory=list)


class FileAnalysisRootTest(BaseModel):
    label: str
    path: str
    ok: bool
    error: str | None = None


class FileAnalysisTestResponse(BaseModel):
    ok: bool
    results: list[FileAnalysisRootTest] = Field(default_factory=list)


class FileScanRead(BaseModel):
    id: UUID
    status: str
    started_at: datetime
    finished_at: datetime | None = None
    duration_seconds: int | None = None
    total_files: int = 0
    total_size: int = 0
    duplicate_groups: int = 0
    duplicate_waste_size: int = 0
    unused_files: int = 0
    unused_size: int = 0
    progress_phase: str = ""
    progress_root: str = ""
    progress_current: str = ""
    progress_files: int = 0
    mode: str = "full"
    scope_root: str = ""
    scope_folder: str = ""
    previous_scan_id: UUID | None = None
    added_files: int = 0
    added_size: int = 0
    modified_files: int = 0
    modified_size: int = 0
    deleted_files: int = 0
    deleted_size: int = 0
    error: str | None = None
    roots: list[FileAnalysisRootStat] = Field(default_factory=list)


class FileAnalysisStatus(BaseModel):
    running_scan: FileScanRead | None = None
    latest_scan: FileScanRead | None = None


class FileEntryRead(BaseModel):
    id: UUID
    root_label: str
    root_path: str
    path: str
    folder: str
    name: str
    extension: str
    size: int
    modified_at: datetime | None = None
    created_at: datetime | None = None
    accessed_at: datetime | None = None
    creator: str | None = None
    hash: str | None = None


class FileAnalysisBucket(BaseModel):
    key: str
    files: int
    size: int


class FileAnalysisEvolutionPoint(BaseModel):
    date: datetime
    files: int
    size: int


class FileDuplicateGroup(BaseModel):
    hash: str
    size: int
    waste: int
    files: list[FileEntryRead] = Field(default_factory=list)


class FileAnalysisFilterOptions(BaseModel):
    roots: list[FileAnalysisRootStat] = Field(default_factory=list)
    configured_roots: list[FileAnalysisRoot] = Field(default_factory=list)
    extensions: list[str] = Field(default_factory=list)
    creators: list[str] = Field(default_factory=list)


class FileAnalysisOverview(BaseModel):
    latest_scan: FileScanRead | None = None
    running_scan: FileScanRead | None = None
    evolution: list[FileAnalysisEvolutionPoint] = Field(default_factory=list)
    filter_options: FileAnalysisFilterOptions = Field(
        default_factory=FileAnalysisFilterOptions
    )
    extensions: list[FileAnalysisBucket] = Field(default_factory=list)
    creators: list[FileAnalysisBucket] = Field(default_factory=list)
    unknown_creator_files: int = 0
    unknown_creator_size: int = 0
    roots: list[FileAnalysisRootStat] = Field(default_factory=list)
    largest_files: list[FileEntryRead] = Field(default_factory=list)
    duplicate_groups: list[FileDuplicateGroup] = Field(default_factory=list)
    unused_threshold_months: int = 24
    unused_files: int = 0
    unused_size: int = 0
    duplicate_waste_size: int = 0
    scans: list[FileScanRead] = Field(default_factory=list)


class FileEntryPage(BaseModel):
    total: int
    page: int
    page_size: int
    rows: list[FileEntryRead] = Field(default_factory=list)


class FileTreeFolder(BaseModel):
    name: str
    path: str = ""
    size: int = 0
    files: int = 0
    direct_size: int = 0
    direct_files: int = 0
    percent: float = 0.0
    children: list["FileTreeFolder"] = Field(default_factory=list)


class FileTreeRoot(BaseModel):
    label: str
    path: str = ""
    size: int = 0
    files: int = 0
    percent: float = 0.0
    children: list[FileTreeFolder] = Field(default_factory=list)


class FileAnalysisTree(BaseModel):
    total_size: int = 0
    total_files: int = 0
    roots: list[FileTreeRoot] = Field(default_factory=list)


FileTreeFolder.model_rebuild()
