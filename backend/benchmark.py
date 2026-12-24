"""Lightweight 5-10 second CPU, RAM, and Disk benchmark engine with 0-100 scoring."""

from __future__ import annotations

import concurrent.futures
import hashlib
import math
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np
import psutil


def _cpu_worker(duration_s: float) -> int:
    """Perform mixed integer/hash/floating-point work for duration_s seconds."""
    end_time = time.perf_counter() + duration_s
    iterations = 0
    payload = b"NetChronos-CPU-Benchmark-Block-2026" * 32  # 1 KB
    acc = 0.0
    while time.perf_counter() < end_time:
        digest = hashlib.sha256(payload).digest()
        acc += math.sqrt(digest[0] * 1337.0 + digest[1] + 1.0)
        iterations += 1
    if acc < 0:  # prevent optimization away
        return 0
    return iterations


def _run_cpu_benchmark(duration_s: float = 2.0) -> dict[str, Any]:
    logical = psutil.cpu_count(logical=True) or 4
    workers = max(1, min(logical, 8))

    # Single-thread phase (~0.8s)
    st_dur = max(0.5, duration_s * 0.35)
    t0 = time.perf_counter()
    st_ops = _cpu_worker(st_dur)
    st_elapsed = max(time.perf_counter() - t0, 0.01)
    st_ops_per_sec = st_ops / st_elapsed

    # Multi-thread phase (~1.2s)
    mt_dur = max(0.8, duration_s * 0.65)
    t1 = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        futures = [ex.submit(_cpu_worker, mt_dur) for _ in range(workers)]
        mt_ops = sum(f.result() for f in futures)
    mt_elapsed = max(time.perf_counter() - t1, 0.01)
    mt_ops_per_sec = mt_ops / mt_elapsed

    # Reference scaling tuned for modern laptops/desktops (smoothly clamped 10..100)
    st_norm = min(100.0, (st_ops_per_sec / 65000.0) * 100.0)
    mt_norm = min(100.0, (mt_ops_per_sec / (240000.0)) * 100.0)
    score = round(max(10.0, min(100.0, st_norm * 0.4 + mt_norm * 0.6)), 1)

    return {
        "score": score,
        "threads_used": workers,
        "single_thread_ops_s": round(st_ops_per_sec, 0),
        "multi_thread_ops_s": round(mt_ops_per_sec, 0),
        "duration_s": round(st_elapsed + mt_elapsed, 2),
    }


def _run_ram_benchmark(block_mb: int = 128, passes: int = 4) -> dict[str, Any]:
    """Measure sequential memory write/copy bandwidth using NumPy."""
    block_bytes = block_mb * 1024 * 1024
    # Adapt block size if system has limited free RAM
    free_mb = psutil.virtual_memory().available / (1024 ** 2)
    if free_mb < block_mb * 4:
        block_mb = max(32, int(free_mb // 6))
        block_bytes = block_mb * 1024 * 1024

    t0 = time.perf_counter()
    src = np.ones(block_bytes // 8, dtype=np.float64)
    dst = np.empty_like(src)
    for _ in range(passes):
        np.copyto(dst, src)
        src += 1.0
    checksum = float(dst[0] + dst[-1])
    elapsed = max(time.perf_counter() - t0, 0.01)

    # Approximate total bytes moved (copy read+write + inplace read+write per pass)
    total_gb = (block_bytes * passes * 3.0) / (1024 ** 3)
    bandwidth_gbs = total_gb / elapsed

    # Reference: ~25 GB/s effective numpy bandwidth -> ~95+
    score = round(max(10.0, min(100.0, (bandwidth_gbs / 28.0) * 100.0)), 1)
    del src, dst

    return {
        "score": score,
        "block_mb": block_mb,
        "passes": passes,
        "bandwidth_gbs": round(bandwidth_gbs, 2),
        "duration_s": round(elapsed, 2),
        "checksum": round(checksum, 2),
    }


def _run_disk_benchmark(size_mb: int = 128, chunk_mb: int = 4) -> dict[str, Any]:
    """Measure sequential disk write and read throughput using a temporary file."""
    tmp_dir = Path(tempfile.gettempdir())
    # Ensure sufficient free disk space
    try:
        usage = psutil.disk_usage(str(tmp_dir))
        if usage.free < size_mb * 1024 * 1024 * 3:
            size_mb = max(32, int((usage.free / (1024 ** 2)) // 4))
    except Exception:
        pass

    chunk = os.urandom(chunk_mb * 1024 * 1024)
    chunks_count = max(1, size_mb // chunk_mb)
    actual_mb = chunks_count * chunk_mb
    tmp_path = tmp_dir / f"netchronos_bench_{os.getpid()}_{int(time.time()*1000)}.bin"

    write_mbps = 0.0
    read_mbps = 0.0
    t_write = 0.0
    t_read = 0.0
    try:
        # Sequential Write
        t0 = time.perf_counter()
        with open(tmp_path, "wb") as f:
            for _ in range(chunks_count):
                f.write(chunk)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        t_write = max(time.perf_counter() - t0, 0.01)
        write_mbps = actual_mb / t_write

        # Sequential Read
        t1 = time.perf_counter()
        with open(tmp_path, "rb") as f:
            while f.read(chunk_mb * 1024 * 1024):
                pass
        t_read = max(time.perf_counter() - t1, 0.01)
        read_mbps = actual_mb / t_read
    finally:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass

    # Reference: NVMe ~1500+ MB/s avg, SATA SSD ~450 MB/s, HDD ~120 MB/s
    avg_mbps = (write_mbps * 0.45) + (read_mbps * 0.55)
    # Logarithmic-friendly curve so SATA SSDs score decently (~60-75) and NVMe (~85-100)
    score = round(max(10.0, min(100.0, (math.log1p(avg_mbps) / math.log1p(2200.0)) * 100.0)), 1)

    return {
        "score": score,
        "test_size_mb": actual_mb,
        "write_mbps": round(write_mbps, 1),
        "read_mbps": round(read_mbps, 1),
        "duration_s": round(t_write + t_read, 2),
    }


def _score_to_tier(score: float) -> str:
    if score >= 88:
        return "Apex / Elite"
    if score >= 74:
        return "High Performance"
    if score >= 55:
        return "Balanced"
    return "Entry / Eco"


class BenchmarkEngine:
    """Thread-safe runner that prevents overlapping benchmark runs."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.running = False

    def run(self) -> dict[str, Any]:
        if not self._lock.acquire(blocking=False):
            return {
                "ok": False,
                "message": "Bir benchmark testi zaten çalışıyor. Lütfen bitmesini bekleyin.",
            }
        self.running = True
        started = time.perf_counter()
        try:
            cpu_res = _run_cpu_benchmark(duration_s=2.4)
            ram_res = _run_ram_benchmark(block_mb=128, passes=4)
            disk_res = _run_disk_benchmark(size_mb=128, chunk_mb=4)

            total_score = round(
                cpu_res["score"] * 0.40 + ram_res["score"] * 0.30 + disk_res["score"] * 0.30,
                1,
            )
            total_duration = round(time.perf_counter() - started, 2)

            return {
                "ok": True,
                "timestamp": time.time(),
                "total_score": total_score,
                "cpu_score": cpu_res["score"],
                "ram_score": ram_res["score"],
                "disk_score": disk_res["score"],
                "tier": _score_to_tier(total_score),
                "total_duration_s": total_duration,
                "details": {
                    "cpu": cpu_res,
                    "ram": ram_res,
                    "disk": disk_res,
                },
            }
        except Exception as exc:
            return {
                "ok": False,
                "message": f"Benchmark sırasında hata oluştu: {exc}",
            }
        finally:
            self.running = False
            self._lock.release()


class StressTestController:
    """Safe, non-blocking 10-second controlled CPU/RAM load generator for Demo mode."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active = False
        self._started_at: float | None = None
        self._ends_at: float | None = None
        self._duration_s = 10.0
        self._stop_event = threading.Event()
        self._last_completed_at: float | None = None

    def _cpu_burn(self, stop_event: threading.Event) -> None:
        x = 1.0001
        while not stop_event.is_set():
            # Lightly bounded CPU burst
            for _ in range(50000):
                x = math.sqrt(x * 1.0003 + 1.2345)
                if x > 1e6:
                    x = 1.0001

    def _run_demo(self, duration_s: float, ram_mb: int) -> None:
        workers: list[threading.Thread] = []
        mem_blocks: list[bytearray] = []
        try:
            logical = psutil.cpu_count(logical=True) or 4
            # Use up to 75% of logical threads so UI/OS remain completely responsive
            num_workers = max(2, min(6, int(logical * 0.75)))

            # Cap RAM allocation safely based on available memory
            free_mb = psutil.virtual_memory().available / (1024 ** 2)
            safe_ram_mb = int(min(ram_mb, max(64, free_mb * 0.15)))
            chunk_mb = 32
            for _ in range(max(1, safe_ram_mb // chunk_mb)):
                if self._stop_event.is_set():
                    break
                block = bytearray(chunk_mb * 1024 * 1024)
                # Touch pages so OS commits memory visibly
                for i in range(0, len(block), 4096):
                    block[i] = 1
                mem_blocks.append(block)

            for idx in range(num_workers):
                t = threading.Thread(
                    target=self._cpu_burn,
                    args=(self._stop_event,),
                    daemon=True,
                    name=f"netchronos-stress-{idx}",
                )
                t.start()
                workers.append(t)

            self._stop_event.wait(timeout=duration_s)
        except Exception:
            pass
        finally:
            self._stop_event.set()
            for t in workers:
                t.join(timeout=1.0)
            mem_blocks.clear()
            with self._lock:
                self._active = False
                self._last_completed_at = time.time()

    def start(self, duration_s: float = 10.0, ram_mb: int = 256) -> dict[str, Any]:
        duration_s = max(3.0, min(float(duration_s), 15.0))
        with self._lock:
            if self._active:
                rem = max(0.0, (self._ends_at or time.time()) - time.time())
                return {
                    "ok": False,
                    "running": True,
                    "remaining_seconds": round(rem, 1),
                    "message": f"Stres testi zaten çalışıyor ({rem:.1f} sn kaldı).",
                }
            self._active = True
            self._stop_event = threading.Event()
            self._duration_s = duration_s
            self._started_at = time.time()
            self._ends_at = self._started_at + duration_s

        t = threading.Thread(
            target=self._run_demo,
            args=(duration_s, ram_mb),
            daemon=True,
            name="netchronos-stress-coordinator",
        )
        t.start()

        return {
            "ok": True,
            "running": True,
            "duration_seconds": duration_s,
            "ends_at": self._ends_at,
            "message": f"Kontrollü demo stres testi başlatıldı ({int(duration_s)} sn). Test bitince kaynaklar otomatik serbest bırakılır.",
        }

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            rem = max(0.0, (self._ends_at or 0.0) - time.time()) if self._active else 0.0
            return {
                "running": self._active,
                "duration_seconds": self._duration_s,
                "remaining_seconds": round(rem, 1),
                "started_at": self._started_at,
                "last_completed_at": self._last_completed_at,
            }
