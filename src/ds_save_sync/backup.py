"""Backup management for 3DS save sync."""
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .models import GameSave


def _ts() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")


def _backup_name(save_id: str) -> str:
    return f"{save_id}_{_ts()}.zip"


class BackupManager:
    """Manages local backups of game saves."""

    def __init__(self, nintendo_3ds_dir: Path, max_backups: int = 5, backup_enabled: bool = True):
        self.local_backup_dir = nintendo_3ds_dir / "_ds_save_sync_backups"
        self.max_backups = max_backups
        self.backup_enabled = backup_enabled
        if backup_enabled:
            self.local_backup_dir.mkdir(parents=True, exist_ok=True)

    def create_local_backup(self, game: GameSave) -> Optional[Path]:
        """Zip the entire game directory to the local backup dir. Returns the path or None."""
        if not self.backup_enabled:
            return None
        name = _backup_name(game.save_id)
        dst = self.local_backup_dir / name
        with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zf:
            for f in game.local_path.rglob("*"):
                if f.is_file():
                    zf.write(f, f.relative_to(game.local_path))
        self._cleanup(game.save_id)
        return dst

    def create_local_backup_from_dir(self, save_id: str, source_dir: Path) -> Optional[Path]:
        """Backup a directory given as a Path (for remote downloads)."""
        if not self.backup_enabled:
            return None
        name = _backup_name(save_id)
        dst = self.local_backup_dir / name
        with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zf:
            for f in source_dir.rglob("*"):
                if f.is_file():
                    zf.write(f, f.relative_to(source_dir))
        self._cleanup(save_id)
        return dst

    def list_local_backups(self, save_id: Optional[str] = None) -> list[dict]:
        if not self.local_backup_dir.is_dir():
            return []
        result = []
        for item in sorted(self.local_backup_dir.iterdir(), key=lambda p: p.name, reverse=True):
            if not item.is_file() or item.suffix != ".zip":
                continue
            name = item.stem
            if save_id and not name.startswith(save_id):
                continue
            st = item.stat()
            result.append({"name": item.name, "size": st.st_size, "mtime": st.st_mtime})
        return result

    def restore_from_local(self, backup_name: str, restore_dir: Path) -> None:
        bp = self.local_backup_dir / backup_name
        if not bp.exists():
            raise FileNotFoundError(f"Backup not found: {bp}")
        restore_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(bp, "r") as zf:
            zf.extractall(restore_dir)

    def _cleanup(self, save_id: str) -> None:
        backups = self.list_local_backups(save_id)
        if len(backups) > self.max_backups:
            for old in backups[self.max_backups :]:
                (self.local_backup_dir / old["name"]).unlink(missing_ok=True)
