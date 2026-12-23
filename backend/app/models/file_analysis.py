from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDMixin


class FileScan(Base, UUIDMixin, TimestampMixin):
    __tablename__ = "file_scans"

    status: Mapped[str] = mapped_column(
        String(20), default="running", nullable=False, index=True
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_seconds: Mapped[int | None] = mapped_column(Integer)
    total_files: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_size: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    duplicate_groups: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duplicate_waste_size: Mapped[int] = mapped_column(
        BigInteger, default=0, nullable=False
    )
    unused_files: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    unused_size: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    progress_phase: Mapped[str] = mapped_column(String(30), default="starting")
    progress_root: Mapped[str] = mapped_column(String(180), default="")
    progress_current: Mapped[str] = mapped_column(Text, default="", nullable=False)
    progress_files: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    mode: Mapped[str] = mapped_column(String(20), default="full", nullable=False)
    scope_root: Mapped[str] = mapped_column(String(180), default="", nullable=False)
    scope_folder: Mapped[str] = mapped_column(Text, default="", nullable=False)
    previous_scan_id: Mapped[UUID | None] = mapped_column(nullable=True)
    added_files: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    added_size: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    modified_files: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    modified_size: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    deleted_files: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    deleted_size: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    roots_json: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    triggered_by_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )


class FileEntry(Base, UUIDMixin, TimestampMixin):
    __tablename__ = "file_entries"
    __table_args__ = (
        Index("ix_file_entries_scan_extension", "scan_id", "extension"),
        Index("ix_file_entries_scan_size", "scan_id", "size"),
        Index("ix_file_entries_scan_hash", "scan_id", "hash"),
    )

    scan_id: Mapped[UUID] = mapped_column(
        ForeignKey("file_scans.id", ondelete="CASCADE"), nullable=False, index=True
    )
    root_label: Mapped[str] = mapped_column(String(180), default="", nullable=False)
    root_path: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    path: Mapped[str] = mapped_column(Text, nullable=False)
    folder: Mapped[str] = mapped_column(Text, default="", nullable=False)
    name: Mapped[str] = mapped_column(String(500), nullable=False, index=True)
    extension: Mapped[str] = mapped_column(String(30), default="", nullable=False)
    size: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    file_modified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    file_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    file_accessed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    creator: Mapped[str | None] = mapped_column(String(255))
    hash: Mapped[str | None] = mapped_column(String(64))
