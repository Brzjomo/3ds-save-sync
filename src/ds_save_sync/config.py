"""Configuration management for 3DS save sync."""
import os
from pathlib import Path
from typing import Optional

import toml

CONFIG_DIR = Path(os.environ.get("APPDATA", Path.home() / ".config")) / "ds_save_sync"
CONFIG_PATH = CONFIG_DIR / "config.toml"


def get_config_path() -> Path:
    return CONFIG_PATH


def _repair_toml_backslashes(raw: str) -> str:
    """Escape unescaped backslashes inside double-quoted TOML values."""
    lines = raw.split("\n")
    for i, line in enumerate(lines):
        stripped = line.strip()
        if "=" in stripped:
            _, _, val = stripped.partition("=")
            val = val.strip()
            if val.startswith('"') and val.endswith('"'):
                inner = val[1:-1]
                if "\\" in inner:
                    lines[i] = line.replace(val, '"' + inner.replace("\\", "\\\\") + '"')
    return "\n".join(lines)


def load_config(config_path: Optional[Path] = None) -> dict:
    path = config_path or CONFIG_PATH
    if not path.exists():
        raise FileNotFoundError(
            f"Config not found at {path}. Run '3dssavesync init' first."
        )

    raw = path.read_text(encoding="utf-8")

    try:
        config = toml.loads(raw)
    except toml.TomlDecodeError:
        repaired = _repair_toml_backslashes(raw)
        config = toml.loads(repaired)
        save_config(config, path)

    env_password = os.environ.get("WEBDAV_PASSWORD")
    if env_password:
        config.setdefault("webdav", {})["password"] = env_password

    return config


def save_config(config: dict, config_path: Optional[Path] = None) -> None:
    path = config_path or CONFIG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)

    lines = []
    for section in ["webdav", "paths", "sync"]:
        if section not in config:
            continue
        lines.append(f"[{section}]")
        for k, v in config[section].items():
            lines.append(f"{k} = {_format_toml(v)}")
        lines.append("")

    path.write_text("\n".join(lines), encoding="utf-8")


def _format_toml(v):
    if isinstance(v, str):
        escaped = v.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    elif isinstance(v, bool):
        return "true" if v else "false"
    elif isinstance(v, int):
        return str(v)
    elif isinstance(v, list):
        items = ", ".join(_format_toml(i) for i in v)
        return f"[{items}]"
    return str(v)
