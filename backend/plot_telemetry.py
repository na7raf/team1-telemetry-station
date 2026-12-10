"""Generate Matplotlib telemetry plots from MySQL (with CSV backup fallback)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import mysql.connector
from mysql.connector import Error as MySQLError
import pandas as pd

from db_config import DEFAULT_CSV_PATH, DEFAULT_PLOTS_DIR, get_db_config

QUERY_SQL = (
    "SELECT id, device_id, temp_c, pressure_hpa, humidity_pct, altitude_m, recorded_at "
    "FROM telemetry_readings "
    "ORDER BY recorded_at ASC, id ASC"
)

NUMERIC_COLUMNS = ("temp_c", "pressure_hpa", "humidity_pct", "altitude_m")


def load_from_mysql() -> pd.DataFrame:
    """Fetch telemetry readings from MySQL into a normalized DataFrame."""
    cfg = get_db_config()
    conn = mysql.connector.connect(**cfg)
    try:
        cursor = conn.cursor()
        try:
            cursor.execute(QUERY_SQL)
            rows = cursor.fetchall()
            columns = [desc[0] for desc in cursor.description]
        finally:
            cursor.close()
    finally:
        conn.close()

    df = pd.DataFrame(rows, columns=columns)
    return normalize_dataframe(df)


def load_from_csv(csv_path: Path) -> pd.DataFrame:
    """Load telemetry readings from the local CSV backup file."""
    if not csv_path.is_file():
        raise FileNotFoundError(f"CSV backup file not found: {csv_path}")
    df = pd.read_csv(csv_path)
    return normalize_dataframe(df)


def normalize_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    """Convert DECIMAL/string telemetry columns to numeric and datetime types."""
    if df.empty:
        return df
    df = df.copy()
    for col in NUMERIC_COLUMNS:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["recorded_at"] = pd.to_datetime(df["recorded_at"], utc=True, errors="coerce")
    df = df.dropna(subset=[*NUMERIC_COLUMNS, "recorded_at"])
    return df.sort_values("recorded_at").reset_index(drop=True)


def load_telemetry(csv_path: Path) -> tuple[pd.DataFrame, str]:
    """Load telemetry from MySQL first, falling back to CSV if MySQL is unreachable."""
    try:
        df = load_from_mysql()
        if not df.empty:
            return df, "MySQL"
        print("[warn] MySQL returned 0 rows; checking CSV backup...", flush=True)
    except MySQLError as exc:
        print(f"[warn] MySQL unreachable ({exc}); falling back to CSV: {csv_path}", flush=True)

    df = load_from_csv(csv_path)
    return df, f"CSV ({csv_path.name})"


def plot_time_series(df: pd.DataFrame, out_path: Path, source_label: str) -> None:
    """Save a 4-panel time-series chart of temperature, pressure, humidity, and altitude."""
    fig, axes = plt.subplots(4, 1, figsize=(11, 10), sharex=True)
    metrics = [
        ("temp_c", "Temperature (C)", "#e74c3c"),
        ("pressure_hpa", "Pressure (hPa)", "#2980b9"),
        ("humidity_pct", "Humidity (%)", "#27ae60"),
        ("altitude_m", "Altitude (m)", "#8e44ad"),
    ]

    devices = list(df["device_id"].astype(str).unique())
    for ax, (col, ylabel, default_color) in zip(axes, metrics):
        for device_id in devices:
            sub = df[df["device_id"].astype(str) == device_id]
            kwargs = {"label": device_id, "linewidth": 1.6, "marker": "o", "markersize": 3}
            if len(devices) == 1:
                kwargs["color"] = default_color
            ax.plot(sub["recorded_at"], sub[col], **kwargs)
        ax.set_ylabel(ylabel)
        ax.grid(True, linestyle="--", alpha=0.4)
        if len(devices) > 1 or col == "temp_c":
            ax.legend(loc="upper right", fontsize=8)

    axes[0].set_title(f"Telemetry Time Series ({len(df)} readings from {source_label})")
    axes[-1].set_xlabel("Recorded At (UTC)")
    axes[-1].xaxis.set_major_formatter(mdates.DateFormatter("%H:%M:%S"))
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def plot_pressure_vs_altitude(df: pd.DataFrame, out_path: Path, source_label: str) -> None:
    """Save a pressure-vs-altitude scatter chart."""
    fig, ax = plt.subplots(figsize=(9, 6))
    scatter = ax.scatter(
        df["altitude_m"],
        df["pressure_hpa"],
        c=df["temp_c"],
        cmap="coolwarm",
        edgecolors="black",
        linewidths=0.4,
        alpha=0.85,
        s=42,
    )
    cbar = fig.colorbar(scatter, ax=ax)
    cbar.set_label("Temperature (C)")

    ax.set_title(f"Barometric Pressure vs Altitude ({len(df)} readings from {source_label})")
    ax.set_xlabel("Altitude (m)")
    ax.set_ylabel("Pressure (hPa)")
    ax.grid(True, linestyle="--", alpha=0.4)
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Plot telemetry charts from MySQL or CSV backup")
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV_PATH)
    parser.add_argument("--plots-dir", type=Path, default=DEFAULT_PLOTS_DIR)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    df, source_label = load_telemetry(args.csv)
    if df.empty:
        print("[error] No telemetry data available to plot.", file=sys.stderr)
        return 1

    args.plots_dir.mkdir(parents=True, exist_ok=True)
    ts_path = args.plots_dir / "time_series.png"
    pa_path = args.plots_dir / "pressure_vs_altitude.png"

    plot_time_series(df, ts_path, source_label)
    plot_pressure_vs_altitude(df, pa_path, source_label)

    print(f"[ok] loaded {len(df)} rows from {source_label}")
    print(f"[ok] generated {ts_path}")
    print(f"[ok] generated {pa_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
