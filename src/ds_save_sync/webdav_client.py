"""WebDAV client wrapper for 3DS save sync."""
import json
import tempfile
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Optional

from webdav4.client import Client

from .models import FileInfo, SyncState

DS_SYNC_META = ".ds_meta.json"
"""Filename for per-save metadata storing original mtime values."""


def _parse_mtime(val):
    if val is None:
        return 0.0
    if isinstance(val, datetime):
        return val.timestamp()
    try:
        return datetime.fromisoformat(str(val)).timestamp()
    except (ValueError, TypeError):
        return 0.0


class WebdavClient:
    """Wrapper around webdav4.Client for 3DS save sync.

    All operations happen under {auth_dir}/ on the server.
    """

    def __init__(
        self,
        url: str,
        username: str,
        password: str,
        auth_dir: str,
        exclude_extensions: Optional[set[str]] = None,
        timeout: float = 60.0,
        verify_ssl: bool = True,
    ):
        base_url = url.rstrip("/")
        self.client = Client(base_url, auth=(username, password), timeout=timeout, verify=verify_ssl)
        self.auth_dir = auth_dir.strip("/\\ ")
        self.exclude_extensions = exclude_extensions or set()
        self._ensure_auth_dir()

    def _ensure_auth_dir(self) -> None:
        """Ensure the auth directory exists on the server."""
        if not self.auth_dir:
            return
        if not self.client.exists(self.auth_dir):
            self.client.mkdir(self.auth_dir)

    def _p(self, *parts: str) -> str:
        """Build a path under the auth directory."""
        stripped = [p.strip("/") for p in parts]
        if self.auth_dir:
            return "/".join([self.auth_dir, *stripped])
        return "/".join(stripped)

    # ── Directory operations ──

    def ensure_dir(self, path: str) -> None:
        """Ensure a remote directory exists under auth_dir, creating parents recursively."""
        full_path = self._p(path)
        parts = full_path.strip("/").split("/")
        acc = ""
        for p in parts:
            acc = f"{acc}/{p}" if acc else p
            if not self.client.exists(acc):
                self.client.mkdir(acc)

    def list_game_dirs(self) -> list[tuple[str, str]]:
        """List all game directories in saves/."""
        saves_path = self._p("saves")
        if not self.client.exists(saves_path):
            return []

        result: list[tuple[str, str]] = []
        for item in self.client.ls(saves_path):
            if item.get("type") != "directory":
                continue
            title_high = PurePosixPath(item["name"]).name
            sub_path = f"{saves_path}/{title_high}"
            for sub in self.client.ls(sub_path):
                if sub.get("type") != "directory":
                    continue
                title_low = PurePosixPath(sub["name"]).name
                result.append((title_high, title_low))
        return result

    def list_files(self, save_id: str) -> dict[str, FileInfo]:
        """Recursively list all files in a remote game directory."""
        result: dict[str, FileInfo] = {}
        dir_path = self._p("saves", save_id.replace("_", "/"))
        if not self.client.exists(dir_path):
            return result
        self._walk(dir_path, "", result)
        return result

    def _walk(self, base: str, prefix: str, result: dict[str, FileInfo]) -> None:
        for item in self.client.ls(base):
            name = PurePosixPath(item["name"]).name
            rel = f"{prefix}/{name}".lstrip("/") if prefix else name
            if name == DS_SYNC_META:
                continue
            if item.get("type") == "directory":
                self._walk(item["name"], rel, result)
            elif item.get("type") == "file":
                if self.exclude_extensions:
                    ext = PurePosixPath(name).suffix.lower()
                    if ext in self.exclude_extensions:
                        continue
                mtime = _parse_mtime(item.get("modified"))
                result[rel] = FileInfo(rel_path=rel, mtime=mtime, size=item.get("content_length") or 0)

    # ── File operations ──

    def upload_file(self, save_id: str, rel_path: str, local_src: Path, mtime: Optional[float] = None) -> None:
        rel = f"saves/{save_id.replace('_', '/')}/{rel_path}"
        dest = self._p(rel)
        parent_rel = str(PurePosixPath(rel).parent)
        self.ensure_dir(parent_rel)
        headers = {}
        if mtime is not None:
            from datetime import timezone
            dt = datetime.fromtimestamp(mtime, tz=timezone.utc)
            headers["Last-Modified"] = dt.strftime("%a, %d %b %Y %H:%M:%S GMT")
        self.client.upload_file(str(local_src), dest, overwrite=True,
                                headers=headers or None)

    def download_file(self, save_id: str, rel_path: str, local_dest: Path) -> None:
        src = self._p("saves", save_id.replace("_", "/"), rel_path)
        local_dest.parent.mkdir(parents=True, exist_ok=True)
        self.client.download_file(src, str(local_dest))

    def delete_file(self, save_id: str, rel_path: str) -> None:
        path = self._p("saves", save_id.replace("_", "/"), rel_path)
        if self.client.exists(path):
            self.client.remove(path)

    def delete_dir(self, save_id: str) -> None:
        path = self._p("saves", save_id.replace("_", "/"))
        if self.client.exists(path):
            self.client.remove(path)

    def file_exists(self, save_id: str, rel_path: str) -> bool:
        return self.client.exists(self._p("saves", save_id.replace("_", "/"), rel_path))

    # ── Per-save metadata (preserve original mtime) ──

    def upload_meta(self, save_id: str, manifest: dict[str, float]) -> None:
        """Write .ds_meta.json with original mtime values for each file."""
        rel_path = f"saves/{save_id.replace('_', '/')}"
        meta_path = self._p(rel_path, DS_SYNC_META)
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False, encoding="utf-8") as tmp:
            json.dump(manifest, tmp, indent=2)
            tmp_path = Path(tmp.name)
        try:
            self.ensure_dir(rel_path)
            self.client.upload_file(str(tmp_path), meta_path, overwrite=True)
        finally:
            tmp_path.unlink(missing_ok=True)

    def get_meta(self, save_id: str) -> dict[str, float]:
        """Download .ds_meta.json and return {rel_path: mtime}."""
        meta_path = self._p("saves", save_id.replace("_", "/"), DS_SYNC_META)
        if not self.client.exists(meta_path):
            return {}
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tmp:
            tmp_path = Path(tmp.name)
        try:
            self.client.download_file(meta_path, str(tmp_path))
            raw = tmp_path.read_text(encoding="utf-8")
            data = json.loads(raw)
            return {k: float(v) for k, v in data.items()}
        except Exception:
            return {}
        finally:
            tmp_path.unlink(missing_ok=True)

    # ── Metadata ──

    def get_metadata(self) -> dict[str, SyncState]:
        path = self._p(".metadata", "sync_state.json")
        if not self.client.exists(path):
            return {}

        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tmp:
            tmp_path = Path(tmp.name)
        try:
            self.client.download_file(path, str(tmp_path))
            data = json.loads(tmp_path.read_text(encoding="utf-8"))
        finally:
            tmp_path.unlink(missing_ok=True)

        result: dict[str, SyncState] = {}
        for sid, sd in data.items():
            mf = {}
            for p, fi in sd.get("file_manifest", {}).items():
                mf[p] = FileInfo(rel_path=p, mtime=fi.get("mtime", 0), size=fi.get("size", 0))
            result[sid] = SyncState(save_id=sid, last_sync_time=sd.get("last_sync_time", 0), file_manifest=mf)
        return result

    def put_metadata(self, state: SyncState) -> None:
        all_meta = self.get_metadata()
        all_meta_plain: dict = {}
        for sid, ss in all_meta.items():
            if isinstance(ss, SyncState):
                all_meta_plain[sid] = {
                    "save_id": ss.save_id,
                    "last_sync_time": ss.last_sync_time,
                    "file_manifest": {p: {"mtime": f.mtime, "size": f.size} for p, f in ss.file_manifest.items()},
                }
            else:
                all_meta_plain[sid] = ss
        all_meta_plain[state.save_id] = {
            "save_id": state.save_id,
            "last_sync_time": state.last_sync_time,
            "file_manifest": {p: {"mtime": f.mtime, "size": f.size} for p, f in state.file_manifest.items()},
        }
        self._write_metadata(all_meta_plain)

    def _write_metadata(self, data: dict) -> None:
        self.ensure_dir(".metadata")
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False, encoding="utf-8") as tmp:
            json.dump(data, tmp, indent=2, ensure_ascii=False)
            tmp_path = Path(tmp.name)
        try:
            self.client.upload_file(str(tmp_path), self._p(".metadata", "sync_state.json"), overwrite=True)
        finally:
            tmp_path.unlink(missing_ok=True)

    # ── Remote backup operations ──

    def upload_backup(self, local_zip: Path, backup_name: str) -> None:
        self.ensure_dir("backups")
        self.client.upload_file(str(local_zip), self._p("backups", backup_name), overwrite=True)

    def download_backup(self, backup_name: str, local_dest: Path) -> None:
        local_dest.parent.mkdir(parents=True, exist_ok=True)
        self.client.download_file(self._p("backups", backup_name), str(local_dest))

    def list_backups(self, save_id: Optional[str] = None) -> list[dict]:
        backups_path = self._p("backups")
        if not self.client.exists(backups_path):
            return []
        result = []
        for item in self.client.ls(backups_path):
            if item.get("type") != "file":
                continue
            name = PurePosixPath(item["name"]).name
            if save_id and not name.startswith(save_id):
                continue
            result.append({
                "name": name,
                "size": item.get("content_length") or 0,
                "mtime": _parse_mtime(item.get("modified")),
            })
        return sorted(result, key=lambda x: x["name"], reverse=True)

    def delete_backup(self, backup_name: str) -> None:
        p = self._p("backups", backup_name)
        if self.client.exists(p):
            self.client.remove(p)
