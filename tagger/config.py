"""Persistent settings stored in ~/.config/tagger/config.json (owner-only permissions)."""
import json
import os
from pathlib import Path

CONFIG_PATH = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "tagger" / "config.json"

DEFAULTS = {"client_id": "", "client_secret": "", "key_notation": "musical"}
KEY_NOTATIONS = ("musical", "camelot")


def load() -> dict:
    cfg = dict(DEFAULTS)
    if CONFIG_PATH.exists():
        cfg.update(json.loads(CONFIG_PATH.read_text()))
    # Environment variables override the stored credentials.
    cfg["client_id"] = os.environ.get("SPOTIFY_CLIENT_ID", cfg["client_id"])
    cfg["client_secret"] = os.environ.get("SPOTIFY_CLIENT_SECRET", cfg["client_secret"])
    return cfg


def save(cfg: dict) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(CONFIG_PATH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({k: cfg[k] for k in DEFAULTS}, f, indent=2)
    os.chmod(CONFIG_PATH, 0o600)
