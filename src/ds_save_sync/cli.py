"""Click CLI for 3DS save sync."""
import sys
import time
from pathlib import Path

import click

from .config import load_config, save_config, get_config_path, CONFIG_DIR
from .models import SyncDirection, ConflictResolution, ProgressEvent
from .scanner import scan_saves, resolve_nintendo_3ds
from .webdav_client import WebdavClient
from .backup import BackupManager
from .syncer import Syncer
from .utils import EXCLUDED_EXTENSIONS, format_size


# ── Helpers ──

def _live_progress():
    """Return a progress callback that displays live status on stderr."""
    start = time.monotonic()

    def _cb(ev: ProgressEvent):
        elapsed = time.monotonic() - start
        idx = f"({ev.index}/{ev.total})" if ev.total else ""
        icon = {
            "upload": "↑", "download": "↓", "skip": "–",
            "conflict": "!", "delete_remote": "✘",
        }.get(ev.action, " ")

        if ev.action == "start":
            sys.stderr.write(f"\r[{elapsed:5.1f}s] {idx} {ev.save_id}...")
        elif ev.action == "done":
            sys.stderr.write(f"\r[{elapsed:5.1f}s] {idx} {ev.save_id} ✓\n")
        else:
            sys.stderr.write(f"\r[{elapsed:5.1f}s] {idx} {ev.save_id} {icon} {ev.rel_path}")
        sys.stderr.flush()

    return _cb


def _build_objects(config_path=None, progress_cb=None):
    cfg = load_config(config_path)
    wd = cfg["webdav"]
    p = cfg["paths"]
    sc = cfg["sync"]

    exclude = set(sc.get("exclude_extensions", [])) or EXCLUDED_EXTENSIONS

    client = WebdavClient(
        url=wd["url"],
        username=wd["username"],
        password=wd["password"],
        auth_dir=wd.get("auth_dir", "3ds-save-sync"),
        exclude_extensions=exclude,
        timeout=wd.get("timeout", 120.0),
        verify_ssl=wd.get("verify_ssl", True),
    )

    n3ds = resolve_nintendo_3ds(Path(p["nintendo_3ds"]))
    bm = BackupManager(
        nintendo_3ds_dir=n3ds,
        max_backups=sc.get("max_backups", 5),
        backup_enabled=sc.get("backup_before_overwrite", True),
    )

    direction = SyncDirection(sc.get("direction", "bidirectional"))
    conflict = ConflictResolution(sc.get("conflict_resolution", "newest"))

    syncer = Syncer(
        nintendo_3ds_dir=n3ds,
        webdav_client=client,
        backup_manager=bm,
        direction=direction,
        conflict_resolution=conflict,
        exclude_extensions=exclude,
        progress_cb=progress_cb,
    )

    return cfg, client, bm, syncer, n3ds, exclude


def _print_result(res, verbose=False):
    tag = "OK" if res.success else "FAIL"
    click.echo(f"  [{tag}] {res.save_id}")
    for f in res.files_uploaded:
        click.echo(f"         ↑ {f}")
    for f in res.files_downloaded:
        click.echo(f"         ↓ {f}")
    for f in res.files_deleted_remote:
        click.echo(f"         ✘ remote {f}")
    for f in res.files_deleted_local:
        click.echo(f"         ✘ local {f}")
    for f in res.files_skipped:
        if verbose:
            click.echo(f"         – {f}")
    for f in res.files_conflicted:
        click.echo(f"         ! {f}")
    for e in res.errors:
        click.echo(f"         ERROR: {e}", err=True)


# ── CLI group ──

@click.group()
@click.version_option(version="1.0.0")
def cli():
    """3DS Save Sync — WebDAV-based save sync for Citra emulator."""


# ── init ──

@cli.command()
def init():
    """Create initial configuration interactively."""
    cfg_path = get_config_path()
    if cfg_path.exists():
        if not click.confirm(f"Config already exists at {cfg_path}. Overwrite?"):
            return

    click.echo("Setting up 3DS Save Sync...")
    click.echo("")

    url = click.prompt("WebDAV URL", default="https://webdav.123pan.cn/webdav")
    username = click.prompt("WebDAV username")
    password = click.prompt("WebDAV password", hide_input=True)
    auth_dir = click.prompt("WebDAV auth directory", default="3ds-save-sync")

    default_3ds = str(
        Path.home() / "AppData/Roaming/Citra/sdmc/Nintendo 3DS"
    )
    nintendo_3ds = click.prompt("Nintendo 3DS directory", default=default_3ds)

    direction = click.prompt(
        "Sync direction (upload/download/bidirectional)",
        default="bidirectional",
        show_choices=True,
    )
    conflict = click.prompt(
        "Conflict resolution (newest/skip)",
        default="newest",
        show_choices=True,
    )

    config = {
        "webdav": {
            "url": url,
            "username": username,
            "password": password,
            "auth_dir": auth_dir,
        },
        "paths": {
            "nintendo_3ds": nintendo_3ds,
        },
        "sync": {
            "direction": direction,
            "conflict_resolution": conflict,
            "backup_before_overwrite": True,
            "max_backups": 5,
            "exclude_extensions": sorted(EXCLUDED_EXTENSIONS),
        },
    }

    save_config(config)
    click.echo(f"Config saved to {cfg_path}")
    click.echo("Tip: set WEBDAV_PASSWORD environment variable to avoid storing password in config.")


# ── status ──

@cli.command()
@click.option("--verbose", "-v", is_flag=True, help="Show all files")
def status(verbose):
    """Show local vs cloud sync status."""
    try:
        cfg, client, bm, syncer, n3ds, exclude = _build_objects()
    except FileNotFoundError as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)

    # Local
    click.echo("=== Local saves ===")
    local_games = scan_saves(n3ds, exclude)
    if not local_games:
        click.echo("  (none found)")
    for g in local_games:
        click.echo(f"  {g.save_id}  ({g.file_count} files, {format_size(g.total_size)})")

    # Remote
    click.echo("\n=== Cloud saves ===")
    remote_dirs = client.list_game_dirs()
    if not remote_dirs:
        click.echo("  (none)")
    for h, l in remote_dirs:
        mf = client.list_files(f"{h}_{l}")
        total_size = sum(f.size for f in mf.values())
        click.echo(f"  {h}_{l}  ({len(mf)} files, {format_size(total_size)})")

    # Diff
    local_ids = {g.save_id for g in local_games}
    remote_ids = {f"{h}_{l}" for h, l in remote_dirs}

    only_local = local_ids - remote_ids
    only_remote = remote_ids - local_ids
    common = local_ids & remote_ids

    if only_local:
        click.echo(f"\n→ Only local (will upload): {', '.join(sorted(only_local))}")
    if only_remote:
        click.echo(f"→ Only cloud (will download): {', '.join(sorted(only_remote))}")
    if common:
        click.echo(f"→ In sync: {len(common)} save(s)")


# ── upload ──

@cli.command()
@click.argument("save_id", required=False, default=None)
@click.option("--verbose", "-v", is_flag=True)
def upload(save_id, verbose):
    """Upload local saves to cloud. If SAVE_ID is given (e.g. 00040000_001b5000), upload only that one."""
    progress_cb = _live_progress()
    try:
        cfg, client, bm, syncer, n3ds, exclude = _build_objects(progress_cb=progress_cb)
    except FileNotFoundError as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)

    if save_id:
        if "_" not in save_id:
            click.echo("Error: save_id must be in format title_high_title_low (e.g. 00040000_001b5000)", err=True)
            sys.exit(1)
        title_high, title_low = save_id.split("_", 1)
        results = [syncer.upload_single(title_high, title_low)]
    else:
        syncer.direction = SyncDirection.UPLOAD
        results = syncer.sync_all()

    sys.stderr.write("\r" + " " * 80 + "\r")
    sys.stderr.flush()

    if not results:
        click.echo("Nothing to upload.")
        return

    for res in results:
        _print_result(res, verbose)

    total_up = sum(len(r.files_uploaded) for r in results)
    click.echo(f"\nDone. {total_up} file(s) uploaded.")


# ── download ──

@cli.command()
@click.argument("save_id", required=False, default=None)
@click.option("--verbose", "-v", is_flag=True)
def download(save_id, verbose):
    """Download cloud saves to local. If SAVE_ID is given, download only that one."""
    progress_cb = _live_progress()
    try:
        cfg, client, bm, syncer, n3ds, exclude = _build_objects(progress_cb=progress_cb)
    except FileNotFoundError as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)

    if save_id:
        if "_" not in save_id:
            click.echo("Error: save_id must be in format title_high_title_low (e.g. 00040000_001b5000)", err=True)
            sys.exit(1)
        title_high, title_low = save_id.split("_", 1)
        results = [syncer.download_single(title_high, title_low)]
    else:
        # Force download mode
        syncer.direction = SyncDirection.DOWNLOAD
        results = syncer.sync_all()

    sys.stderr.write("\r" + " " * 80 + "\r")
    sys.stderr.flush()

    if not results:
        click.echo("Nothing to download.")
        return

    for res in results:
        _print_result(res, verbose)

    total_dl = sum(len(r.files_downloaded) for r in results)
    click.echo(f"\nDone. {total_dl} file(s) downloaded.")


# ── sync ──

@cli.command()
@click.option("--verbose", "-v", is_flag=True)
def sync(verbose):
    """Bidirectional sync (default). Latest files win per file."""
    progress_cb = _live_progress()
    try:
        cfg, client, bm, syncer, n3ds, exclude = _build_objects(progress_cb=progress_cb)
    except FileNotFoundError as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)

    results = syncer.sync_all()

    sys.stderr.write("\r" + " " * 80 + "\r")
    sys.stderr.flush()

    if not results:
        click.echo("Nothing to sync.")
        return

    for res in results:
        _print_result(res, verbose)

    total_up = sum(len(r.files_uploaded) for r in results)
    total_dl = sum(len(r.files_downloaded) for r in results)
    click.echo(f"\nDone. {total_up} file(s) uploaded, {total_dl} file(s) downloaded.")


# ── backup ──

@cli.group()
def backup():
    """Manage backups."""


@backup.command("list")
@click.argument("save_id", required=False, default=None)
def backup_list(save_id):
    """List local and cloud backups."""
    try:
        cfg, client, bm, syncer, n3ds, exclude = _build_objects()
    except FileNotFoundError as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)

    click.echo("=== Local backups ===")
    local_bups = bm.list_local_backups(save_id)
    if not local_bups:
        click.echo("  (none)")
    for b in local_bups:
        click.echo(f"  {b['name']}  ({format_size(b['size'])})")

    click.echo("\n=== Cloud backups ===")
    remote_bups = client.list_backups(save_id)
    if not remote_bups:
        click.echo("  (none)")
    for b in remote_bups:
        click.echo(f"  {b['name']}  ({format_size(b['size'])})")


@backup.command("restore")
@click.argument("backup_name")
@click.argument("save_id")
def backup_restore(backup_name, save_id):
    """Restore a local backup (by filename) to a save_id directory."""
    try:
        cfg, client, bm, syncer, n3ds, exclude = _build_objects()
    except FileNotFoundError as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)

    if "_" not in save_id:
        click.echo("Error: save_id must be in format title_high_title_low", err=True)
        sys.exit(1)

    restore_dir = n3ds / "title" / save_id.replace("_", "/")
    try:
        bm.restore_from_local(backup_name, restore_dir)
        click.echo(f"Restored {backup_name} → {restore_dir}")
    except FileNotFoundError as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)


# ── config ──

@cli.group()
def config():
    """View or change configuration."""


@config.command("show")
def config_show():
    """Show current configuration."""
    try:
        cfg = load_config()
    except FileNotFoundError as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)

    for section, values in cfg.items():
        click.echo(f"[{section}]")
        for k, v in values.items():
            masked = "****" if k == "password" and v else str(v)
            click.echo(f"  {k} = {masked}")
        click.echo("")


@config.command("set")
@click.argument("key")
@click.argument("value")
def config_set(key, value):
    """Set a config value. Use dot notation for nested keys, e.g. webdav.url <url>."""
    try:
        cfg = load_config()
    except FileNotFoundError as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)

    parts = key.split(".", 1)
    if len(parts) == 1:
        raise click.UsageError("Use section.key format, e.g. webdav.url")

    section, k = parts
    if section not in cfg:
        raise click.UsageError(f"Unknown section: {section}")

    # Try to preserve type
    old = cfg[section].get(k)
    if isinstance(old, bool):
        typed = value.lower() in ("true", "1", "yes")
    elif isinstance(old, int):
        typed = int(value)
    elif isinstance(old, list):
        typed = [v.strip() for v in value.split(",")]
    else:
        typed = value

    cfg[section][k] = typed
    save_config(cfg)
    click.echo(f"Set {key} = {typed}")
