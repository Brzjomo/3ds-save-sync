"""Data models for 3DS save sync."""
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path


class SyncDirection(Enum):
    UPLOAD = "upload"
    DOWNLOAD = "download"
    BIDIRECTIONAL = "bidirectional"


class ConflictResolution(Enum):
    NEWEST = "newest"
    SKIP = "skip"


@dataclass
class FileInfo:
    """Information about a single file in a save directory."""
    rel_path: str
    mtime: float
    size: int


@dataclass
class GameSave:
    """Identifies a game's complete save directory."""
    title_high: str
    title_low: str
    local_path: Path
    file_count: int
    total_size: int
    newest_mtime: float
    file_manifest: dict[str, FileInfo]

    @property
    def save_id(self) -> str:
        return f"{self.title_high}_{self.title_low}"


@dataclass
class SyncState:
    """Per-save sync state stored in cloud metadata."""
    save_id: str
    last_sync_time: float
    file_manifest: dict[str, FileInfo]


@dataclass
class SyncResult:
    """Result of syncing a single game save."""
    save_id: str
    direction: SyncDirection
    files_uploaded: list[str] = field(default_factory=list)
    files_downloaded: list[str] = field(default_factory=list)
    files_deleted_local: list[str] = field(default_factory=list)
    files_deleted_remote: list[str] = field(default_factory=list)
    files_skipped: list[str] = field(default_factory=list)
    files_conflicted: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def success(self) -> bool:
        return len(self.errors) == 0


@dataclass
class ProgressEvent:
    """Event emitted during sync to report progress."""
    save_id: str
    action: str          # "start" | "upload" | "download" | "skip" | "conflict" | "delete_remote" | "done"
    rel_path: str = ""
    index: int = 0
    total: int = 0
