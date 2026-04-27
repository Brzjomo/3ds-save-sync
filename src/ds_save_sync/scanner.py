"""Local save scanning for 3DS save sync."""
from pathlib import Path
from typing import Optional

from .models import FileInfo, GameSave
from .utils import EXCLUDED_EXTENSIONS, is_excluded


def resolve_nintendo_3ds(nintendo_3ds_parent: Path) -> Path:
    """Auto-discover the full Nintendo 3DS path including ID directories.

    Users configure up to ``Nintendo 3DS``; this function finds the
    ``<id0>/<id1>`` pair that contains a ``title/`` subdirectory.
    If already resolved (``title/`` exists directly), returns as-is.
    """
    if not nintendo_3ds_parent.is_dir():
        return nintendo_3ds_parent

    if (nintendo_3ds_parent / "title").is_dir():
        return nintendo_3ds_parent

    for d0 in sorted(nintendo_3ds_parent.iterdir()):
        if not d0.is_dir():
            continue
        for d1 in sorted(d0.iterdir()):
            if not d1.is_dir():
                continue
            if (d1 / "title").is_dir():
                return d1

    return nintendo_3ds_parent


def scan_saves(
    nintendo_3ds_dir: Path,
    exclude_extensions: Optional[set[str]] = None,
) -> list[GameSave]:
    """Scan the Nintendo 3DS directory for all game saves.

    Expects: {nintendo_3ds_dir}/title/{title_high}/{title_low}/...
    Each {title_high}/{title_low} pair is a game save directory.
    """
    if exclude_extensions is None:
        exclude_extensions = EXCLUDED_EXTENSIONS

    title_dir = nintendo_3ds_dir / "title"
    if not title_dir.is_dir():
        raise FileNotFoundError(f"title directory not found at {title_dir}")

    saves: list[GameSave] = []
    for th_dir in sorted(title_dir.iterdir()):
        if not th_dir.is_dir():
            continue
        title_high = th_dir.name
        for tl_dir in sorted(th_dir.iterdir()):
            if not tl_dir.is_dir():
                continue
            title_low = tl_dir.name
            game = _scan_game_dir(tl_dir, title_high, title_low, exclude_extensions)
            if game is not None:
                saves.append(game)

    return saves


def scan_single_save(
    nintendo_3ds_dir: Path,
    title_high: str,
    title_low: str,
    exclude_extensions: Optional[set[str]] = None,
) -> Optional[GameSave]:
    """Scan a specific game save directory."""
    if exclude_extensions is None:
        exclude_extensions = EXCLUDED_EXTENSIONS

    game_dir = nintendo_3ds_dir / "title" / title_high / title_low
    if not game_dir.is_dir():
        return None

    return _scan_game_dir(game_dir, title_high, title_low, exclude_extensions)


def _scan_game_dir(
    game_dir: Path,
    title_high: str,
    title_low: str,
    exclude_extensions: set[str],
) -> Optional[GameSave]:
    """Scan a single game directory and return its info."""
    manifest: dict[str, FileInfo] = {}
    file_count = 0
    total_size = 0
    newest_mtime = 0.0

    for item in game_dir.rglob("*"):
        if not item.is_file():
            continue
        if is_excluded(item, exclude_extensions):
            continue

        rel = item.relative_to(game_dir).as_posix()
        st = item.stat()
        manifest[rel] = FileInfo(rel_path=rel, mtime=st.st_mtime, size=st.st_size)
        file_count += 1
        total_size += st.st_size
        if st.st_mtime > newest_mtime:
            newest_mtime = st.st_mtime

    if file_count == 0:
        return None

    return GameSave(
        title_high=title_high,
        title_low=title_low,
        local_path=game_dir,
        file_count=file_count,
        total_size=total_size,
        newest_mtime=newest_mtime,
        file_manifest=manifest,
    )
