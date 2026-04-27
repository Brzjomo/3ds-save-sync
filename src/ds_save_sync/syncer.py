"""Core sync logic for 3DS save sync."""
import os
import time
from pathlib import Path
from typing import Callable, Optional

from .models import (
    FileInfo,
    GameSave,
    SyncDirection,
    ConflictResolution,
    SyncResult,
    SyncState,
    ProgressEvent,
)
from .scanner import scan_saves, scan_single_save
from .webdav_client import WebdavClient
from .backup import BackupManager
from .utils import EXCLUDED_EXTENSIONS


def _restore_local_mtime(path: Path, mtime: float) -> None:
    """Set atime/mtime on a file after download to match the original."""
    try:
        os.utime(path, (mtime, mtime))
    except OSError:
        pass


class Syncer:
    """Core sync orchestrator."""

    def __init__(
        self,
        nintendo_3ds_dir: Path,
        webdav_client: WebdavClient,
        backup_manager: BackupManager,
        direction: SyncDirection = SyncDirection.BIDIRECTIONAL,
        conflict_resolution: ConflictResolution = ConflictResolution.NEWEST,
        exclude_extensions: Optional[set[str]] = None,
        progress_cb: Optional[Callable[[ProgressEvent], None]] = None,
    ):
        self.nintendo_3ds_dir = nintendo_3ds_dir
        self.client = webdav_client
        self.bm = backup_manager
        self.direction = direction
        self.conflict_resolution = conflict_resolution
        self.exclude_extensions = exclude_extensions or EXCLUDED_EXTENSIONS
        self._progress = progress_cb

    def _notify(self, save_id: str, action: str, rel_path: str = "",
                index: int = 0, total: int = 0) -> None:
        if self._progress:
            self._progress(ProgressEvent(save_id, action, rel_path, index, total))

    # ── Comparison helpers ──

    @staticmethod
    def _compare_mtime(l_mtime: float, r_mtime: float, meta_mtime: Optional[float]) -> str:
        """Compare local vs remote mtime using meta as baseline.

        Meta is the "last known good state" from the previous sync.
        Whichever side diverged from meta is the side that changed.

        Returns ``"skip"``, ``"upload"``, or ``"download"``.
        """
        if meta_mtime is not None:
            l_changed = abs(l_mtime - meta_mtime) > 0.01
            r_changed = abs(r_mtime - meta_mtime) > 0.01

            if not l_changed and not r_changed:
                return "skip"
            if l_changed and not r_changed:
                return "upload"
            if r_changed and not l_changed:
                return "download"
            # Both changed → newest wins
            return "upload" if l_mtime > r_mtime else "download"
        else:
            # No baseline: compare directly (0.01s tolerance for sub-ms drift)
            if abs(l_mtime - r_mtime) < 0.01:
                return "skip"
            return "upload" if l_mtime > r_mtime else "download"

    # ── Public API ──

    def sync_all(self) -> list[SyncResult]:
        if self.direction == SyncDirection.UPLOAD:
            return self._all_upload()
        elif self.direction == SyncDirection.DOWNLOAD:
            return self._all_download()
        return self._all_bidirectional()

    def upload_single(self, title_high: str, title_low: str) -> SyncResult:
        game = scan_single_save(self.nintendo_3ds_dir, title_high, title_low, self.exclude_extensions)
        if game is None:
            return SyncResult(
                save_id=f"{title_high}_{title_low}", direction=SyncDirection.UPLOAD,
                errors=[f"Local save not found: {title_high}/{title_low}"],
            )
        return self._upload_game(game)

    def download_single(self, title_high: str, title_low: str) -> SyncResult:
        save_id = f"{title_high}_{title_low}"
        res = SyncResult(save_id=save_id, direction=SyncDirection.DOWNLOAD)
        local = scan_single_save(self.nintendo_3ds_dir, title_high, title_low, self.exclude_extensions)
        local_mf: dict[str, FileInfo] = local.file_manifest if local else {}
        remote_mf = self.client.list_files(save_id)
        meta_mf = self.client.get_meta(save_id)

        if not remote_mf and not local_mf:
            res.errors.append(f"Save not found locally or remotely: {save_id}")
            return res

        # Backup local if we're about to overwrite
        if local and self.bm.backup_enabled:
            self.bm.create_local_backup(local)

        for rel_path in sorted(set(local_mf.keys()) | set(remote_mf.keys())):
            in_local = rel_path in local_mf
            in_remote = rel_path in remote_mf

            if in_remote and not in_local:
                local_dest = self._local_path(save_id) / rel_path
                self.client.download_file(save_id, rel_path, local_dest)
                _restore_local_mtime(local_dest, remote_mf[rel_path].mtime)
                res.files_downloaded.append(rel_path)
                self._notify(save_id, "download", rel_path)
            elif in_local and not in_remote:
                res.files_skipped.append(rel_path)
                self._notify(save_id, "skip", rel_path)
            else:
                l_info = local_mf[rel_path]
                r_info = remote_mf[rel_path]
                action = self._compare_mtime(l_info.mtime, r_info.mtime, meta_mf.get(rel_path))
                if action == "skip":
                    res.files_skipped.append(rel_path)
                    self._notify(save_id, "skip", rel_path)
                elif action == "download":
                    local_dest = self._local_path(save_id) / rel_path
                    self.client.download_file(save_id, rel_path, local_dest)
                    _restore_local_mtime(local_dest, r_info.mtime)
                    res.files_downloaded.append(rel_path)
                    self._notify(save_id, "download", rel_path)
                else:
                    res = self._resolve_conflict(res, rel_path, l_info, r_info, save_id, is_upload=False)
                    self._notify(save_id, "conflict", rel_path)

        # Re-scan local directory to capture actual mtime after downloads
        scanned = scan_single_save(self.nintendo_3ds_dir, title_high, title_low, self.exclude_extensions)
        if scanned:
            self.client.upload_meta(save_id, {p: fi.mtime for p, fi in scanned.file_manifest.items()})
        self._update_state(save_id)
        return res

    # ── Internal sync methods ──

    def _all_upload(self) -> list[SyncResult]:
        games = scan_saves(self.nintendo_3ds_dir, self.exclude_extensions)
        results = []
        for i, g in enumerate(games, 1):
            self._notify(g.save_id, "start", index=i, total=len(games))
            results.append(self._upload_game(g))
            self._notify(g.save_id, "done", index=i, total=len(games))
        return results

    def _all_download(self) -> list[SyncResult]:
        dirs = self.client.list_game_dirs()
        results = []
        for i, (h, l) in enumerate(dirs, 1):
            save_id = f"{h}_{l}"
            self._notify(save_id, "start", index=i, total=len(dirs))
            results.append(self.download_single(h, l))
            self._notify(save_id, "done", index=i, total=len(dirs))
        return results

    def _all_bidirectional(self) -> list[SyncResult]:
        local_games = {g.save_id: g for g in scan_saves(self.nintendo_3ds_dir, self.exclude_extensions)}
        remote_dirs = {f"{h}_{l}" for h, l in self.client.list_game_dirs()}
        all_ids = sorted(set(local_games.keys()) | remote_dirs)

        results = []
        for i, sid in enumerate(all_ids, 1):
            self._notify(sid, "start", index=i, total=len(all_ids))
            if sid in local_games and sid not in remote_dirs:
                results.append(self._upload_game(local_games[sid]))
            elif sid not in local_games and sid in remote_dirs:
                h, l = sid.split("_", 1)
                results.append(self.download_single(h, l))
            else:
                results.append(self._bidirectional_game(local_games[sid]))
            self._notify(sid, "done", index=i, total=len(all_ids))
        return results

    def _upload_game(self, game: GameSave) -> SyncResult:
        res = SyncResult(save_id=game.save_id, direction=SyncDirection.UPLOAD)
        remote_mf = self.client.list_files(game.save_id)
        meta_mf = self.client.get_meta(game.save_id)

        for rel_path in sorted(set(game.file_manifest.keys()) | set(remote_mf.keys())):
            in_local = rel_path in game.file_manifest
            in_remote = rel_path in remote_mf

            if in_local and not in_remote:
                fi = game.file_manifest[rel_path]
                self.client.upload_file(game.save_id, rel_path, game.local_path / rel_path, mtime=fi.mtime)
                res.files_uploaded.append(rel_path)
                self._notify(game.save_id, "upload", rel_path)
            elif in_remote and not in_local:
                self.client.delete_file(game.save_id, rel_path)
                res.files_deleted_remote.append(rel_path)
                self._notify(game.save_id, "delete_remote", rel_path)
            else:
                l_info = game.file_manifest[rel_path]
                r_info = remote_mf[rel_path]
                action = self._compare_mtime(l_info.mtime, r_info.mtime, meta_mf.get(rel_path))
                if action == "skip":
                    res.files_skipped.append(rel_path)
                    self._notify(game.save_id, "skip", rel_path)
                elif action == "upload":
                    self.client.upload_file(game.save_id, rel_path, game.local_path / rel_path, mtime=l_info.mtime)
                    res.files_uploaded.append(rel_path)
                    self._notify(game.save_id, "upload", rel_path)
                else:
                    res = self._resolve_conflict(res, rel_path, l_info, r_info, game.save_id, is_upload=True)
                    self._notify(game.save_id, "conflict", rel_path)

        # Preserve original mtime on the server
        self.client.upload_meta(game.save_id, {p: fi.mtime for p, fi in game.file_manifest.items()})
        self._update_state(game.save_id)
        return res

    def _bidirectional_game(self, game: GameSave) -> SyncResult:
        res = SyncResult(save_id=game.save_id, direction=SyncDirection.BIDIRECTIONAL)
        local_mf = game.file_manifest
        remote_mf = self.client.list_files(game.save_id)
        meta_mf = self.client.get_meta(game.save_id)

        # Backup local before any potential overwrite
        if game and self.bm.backup_enabled:
            self.bm.create_local_backup(game)

        for rel_path in sorted(set(local_mf.keys()) | set(remote_mf.keys())):
            in_local = rel_path in local_mf
            in_remote = rel_path in remote_mf

            if in_local and not in_remote:
                fi = local_mf[rel_path]
                self.client.upload_file(game.save_id, rel_path, game.local_path / rel_path, mtime=fi.mtime)
                res.files_uploaded.append(rel_path)
                self._notify(game.save_id, "upload", rel_path)
            elif in_remote and not in_local:
                local_dest = self._local_path(game.save_id) / rel_path
                self.client.download_file(game.save_id, rel_path, local_dest)
                _restore_local_mtime(local_dest, remote_mf[rel_path].mtime)
                res.files_downloaded.append(rel_path)
                self._notify(game.save_id, "download", rel_path)
            else:
                l_info = local_mf[rel_path]
                r_info = remote_mf[rel_path]
                action = self._compare_mtime(l_info.mtime, r_info.mtime, meta_mf.get(rel_path))
                if action == "skip":
                    res.files_skipped.append(rel_path)
                    self._notify(game.save_id, "skip", rel_path)
                elif action == "upload":
                    self.client.upload_file(game.save_id, rel_path, game.local_path / rel_path, mtime=l_info.mtime)
                    res.files_uploaded.append(rel_path)
                    self._notify(game.save_id, "upload", rel_path)
                else:
                    local_dest = self._local_path(game.save_id) / rel_path
                    self.client.download_file(game.save_id, rel_path, local_dest)
                    _restore_local_mtime(local_dest, r_info.mtime)
                    res.files_downloaded.append(rel_path)
                    self._notify(game.save_id, "download", rel_path)

        # Re-scan local directory to capture actual mtime after downloads
        h, l = game.save_id.split("_", 1)
        scanned = scan_single_save(self.nintendo_3ds_dir, h, l, self.exclude_extensions)
        if scanned:
            self.client.upload_meta(game.save_id, {p: fi.mtime for p, fi in scanned.file_manifest.items()})
        self._update_state(game.save_id)
        return res

    # ── Conflict resolution ──

    def _resolve_conflict(
        self, res: SyncResult, rel_path: str,
        l_info: FileInfo, r_info: FileInfo,
        save_id: str, is_upload: bool,
    ) -> SyncResult:
        if self.conflict_resolution == ConflictResolution.SKIP:
            res.files_skipped.append(rel_path)
            return res

        # NEWEST mode (default)
        if r_info.mtime > l_info.mtime:
            local_dest = self._local_path(save_id) / rel_path
            self.client.download_file(save_id, rel_path, local_dest)
            _restore_local_mtime(local_dest, r_info.mtime)
            res.files_downloaded.append(rel_path)
        else:
            self.client.upload_file(save_id, rel_path, self._local_path(save_id) / rel_path, mtime=l_info.mtime)
            res.files_uploaded.append(rel_path)

        res.files_conflicted.append(rel_path)
        return res

    # ── Helpers ──

    def _local_path(self, save_id: str) -> Path:
        return self.nintendo_3ds_dir / "title" / save_id.replace("_", "/")

    def _update_state(self, save_id: str) -> None:
        h, l = save_id.split("_", 1)
        game = scan_single_save(self.nintendo_3ds_dir, h, l, self.exclude_extensions)
        if game:
            state = SyncState(
                save_id=save_id,
                last_sync_time=time.time(),
                file_manifest=game.file_manifest,
            )
        else:
            state = SyncState(
                save_id=save_id,
                last_sync_time=time.time(),
                file_manifest=self.client.list_files(save_id),
            )
        self.client.put_metadata(state)
