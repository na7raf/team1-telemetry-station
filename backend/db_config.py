"""Shared database configuration and environment loader for backend scripts."""

from __future__ import annotations

import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
DEFAULT_CSV_PATH = BACKEND_DIR / "telemetry_backup.csv"
DEFAULT_PLOTS_DIR = BACKEND_DIR / "plots"
DEFAULT_ENV_PATH = BACKEND_DIR / ".env"


def load_env_file(env_path: Path = DEFAULT_ENV_PATH) -> None:
    """Load KEY=VALUE pairs from a local .env file without overriding existing env vars."""
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def get_db_config() -> dict[str, object]:
    """Return MySQL connection parameters from TELEMETRY_DB_* environment variables."""
    load_env_file()
    port_raw = os.environ.get("TELEMETRY_DB_PORT", "3306").strip() or "3306"
    return {
        "host": os.environ.get("TELEMETRY_DB_HOST", "localhost"),
        "user": os.environ.get("TELEMETRY_DB_USER", "root"),
        "password": os.environ.get("TELEMETRY_DB_PASSWORD", ""),
        "database": os.environ.get("TELEMETRY_DB_NAME", "telemetry_station"),
        "port": int(port_raw),
    }
