"""SQLite (WAL mode) time-series persistence layer for NetChronos."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "netchronos.db"


class MetricsDB:
    """Thread-safe SQLite database configured in WAL mode."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(
            str(self.db_path),
            check_same_thread=False,
            timeout=15.0,
        )
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA synchronous=NORMAL;")
            cur.execute("PRAGMA foreign_keys=ON;")
            cur.execute("PRAGMA busy_timeout=5000;")

            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS metrics (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    cpu_percent REAL,
                    ram_percent REAL,
                    gpu_percent REAL,
                    vram_percent REAL,
                    disk_read_mbps REAL,
                    disk_write_mbps REAL,
                    net_up_mbps REAL,
                    net_down_mbps REAL,
                    cpu_temp REAL,
                    gpu_temp REAL,
                    health_score REAL,
                    is_anomaly INTEGER DEFAULT 0,
                    anomaly_score REAL
                );
                """
            )
            cur.execute("CREATE INDEX IF NOT EXISTS idx_metrics_ts ON metrics(ts);")

            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS benchmarks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    cpu_score REAL NOT NULL,
                    ram_score REAL NOT NULL,
                    disk_score REAL NOT NULL,
                    total_score REAL NOT NULL,
                    tier TEXT,
                    details_json TEXT
                );
                """
            )

            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS cleanups (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    files_deleted INTEGER NOT NULL,
                    bytes_freed INTEGER NOT NULL,
                    skipped_count INTEGER NOT NULL,
                    categories_json TEXT
                );
                """
            )

            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS anomalies (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    severity TEXT NOT NULL,
                    health_score REAL,
                    anomaly_score REAL,
                    reasons_json TEXT,
                    snapshot_json TEXT
                );
                """
            )
            self._conn.commit()

    def insert_metric(self, snapshot: dict[str, Any], ai: dict[str, Any] | None = None) -> None:
        cpu = snapshot.get("cpu", {})
        ram = snapshot.get("ram", {})
        gpu = snapshot.get("gpu", {})
        disk = snapshot.get("disk", {})
        net = snapshot.get("network", {})
        ai = ai or {}

        with self._lock:
            self._conn.execute(
                """
                INSERT INTO metrics (
                    ts, cpu_percent, ram_percent, gpu_percent, vram_percent,
                    disk_read_mbps, disk_write_mbps, net_up_mbps, net_down_mbps,
                    cpu_temp, gpu_temp, health_score, is_anomaly, anomaly_score
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot.get("timestamp", time.time()),
                    cpu.get("percent"),
                    ram.get("percent"),
                    gpu.get("percent"),
                    gpu.get("vram_percent"),
                    disk.get("read_mbps"),
                    disk.get("write_mbps"),
                    net.get("up_mbps"),
                    net.get("down_mbps"),
                    cpu.get("temperature"),
                    gpu.get("temperature"),
                    ai.get("health_score"),
                    1 if ai.get("is_anomaly") else 0,
                    ai.get("anomaly_score"),
                ),
            )
            self._conn.commit()

    def get_recent_metrics(self, limit: int = 120) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 5000))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT ts, cpu_percent, ram_percent, gpu_percent, vram_percent,
                       disk_read_mbps, disk_write_mbps, net_up_mbps, net_down_mbps,
                       cpu_temp, gpu_temp, health_score, is_anomaly, anomaly_score
                FROM metrics
                ORDER BY ts DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def insert_benchmark(self, result: dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO benchmarks (ts, cpu_score, ram_score, disk_score, total_score, tier, details_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    result.get("timestamp", time.time()),
                    result.get("cpu_score", 0.0),
                    result.get("ram_score", 0.0),
                    result.get("disk_score", 0.0),
                    result.get("total_score", 0.0),
                    result.get("tier", "Balanced"),
                    json.dumps(result.get("details", {}), ensure_ascii=False),
                ),
            )
            self._conn.commit()

    def get_benchmark_history(self, limit: int = 20) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 200))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, ts, cpu_score, ram_score, disk_score, total_score, tier, details_json
                FROM benchmarks
                ORDER BY ts DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            try:
                item["details"] = json.loads(item.pop("details_json") or "{}")
            except json.JSONDecodeError:
                item["details"] = {}
            out.append(item)
        return out

    def insert_cleanup(
        self,
        files_deleted: int,
        bytes_freed: int,
        skipped_count: int,
        categories: dict[str, int] | list[str],
    ) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO cleanups (ts, files_deleted, bytes_freed, skipped_count, categories_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    time.time(),
                    int(files_deleted),
                    int(bytes_freed),
                    int(skipped_count),
                    json.dumps(categories, ensure_ascii=False),
                ),
            )
            self._conn.commit()

    def get_cleanup_history(self, limit: int = 20) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 200))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, ts, files_deleted, bytes_freed, skipped_count, categories_json
                FROM cleanups
                ORDER BY ts DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            try:
                item["categories"] = json.loads(item.pop("categories_json") or "{}")
            except json.JSONDecodeError:
                item["categories"] = {}
            out.append(item)
        return out

    def insert_anomaly(
        self,
        severity: str,
        health_score: float,
        anomaly_score: float,
        reasons: list[str],
        snapshot: dict[str, Any],
    ) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO anomalies (ts, severity, health_score, anomaly_score, reasons_json, snapshot_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    time.time(),
                    severity,
                    health_score,
                    anomaly_score,
                    json.dumps(reasons, ensure_ascii=False),
                    json.dumps(
                        {
                            "cpu_percent": snapshot.get("cpu", {}).get("percent"),
                            "ram_percent": snapshot.get("ram", {}).get("percent"),
                            "gpu_percent": snapshot.get("gpu", {}).get("percent"),
                            "disk_read_mbps": snapshot.get("disk", {}).get("read_mbps"),
                            "disk_write_mbps": snapshot.get("disk", {}).get("write_mbps"),
                            "net_down_mbps": snapshot.get("network", {}).get("down_mbps"),
                            "net_up_mbps": snapshot.get("network", {}).get("up_mbps"),
                        },
                        ensure_ascii=False,
                    ),
                ),
            )
            self._conn.commit()

    def get_anomalies(self, limit: int = 50) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 200))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, ts, severity, health_score, anomaly_score, reasons_json, snapshot_json
                FROM anomalies
                ORDER BY ts DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            try:
                item["reasons"] = json.loads(item.pop("reasons_json") or "[]")
            except json.JSONDecodeError:
                item["reasons"] = []
            try:
                item["snapshot"] = json.loads(item.pop("snapshot_json") or "{}")
            except json.JSONDecodeError:
                item["snapshot"] = {}
            out.append(item)
        return out

    def prune_old_metrics(self, max_age_seconds: int = 7 * 24 * 3600) -> None:
        cutoff = time.time() - max_age_seconds
        with self._lock:
            self._conn.execute("DELETE FROM metrics WHERE ts < ?", (cutoff,))
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()
