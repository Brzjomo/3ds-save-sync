"""Utility functions for 3DS save sync."""
import hashlib
from pathlib import Path

EXCLUDED_EXTENSIONS = {".7z", ".zip", ".rar", ".tar", ".gz", ".bz2", ".xz", ".zst"}


def is_excluded(path: Path, exclude_extensions: set[str]) -> bool:
    """Check if a file should be excluded based on extension."""
    return path.suffix.lower() in exclude_extensions


def compute_file_hash(path: Path) -> str:
    """Compute blake2b hash of a file."""
    h = hashlib.blake2b()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


def format_size(size_bytes: int) -> str:
    """Format byte size to human readable."""
    for unit in ["B", "KB", "MB", "GB"]:
        if size_bytes < 1024:
            return f"{size_bytes:.1f} {unit}"
        size_bytes /= 1024
    return f"{size_bytes:.1f} TB"
