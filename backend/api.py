"""FastAPI REST & WebSocket server for NetChronos."""

from __future__ import annotations

import asyncio
import contextlib
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .benchmark import BenchmarkEngine, StressTestController
from .cleaner import clean_selected_files, scan_cleanup_targets
from .collector import SystemCollector
from .db import MetricsDB
from .diagnostics import (
    check_camera,
    generate_html_report,
    get_battery_report,
    list_audio_input_devices,
    test_microphone_level,
)
from .ml_engine import AnomalyEngine

BASE_DIR = Path(__file__).resolve().parent.parent
UI_DIR = BASE_DIR / "ui"


class AudioTestRequest(BaseModel):
    duration_seconds: float = Field(default=1.2, ge=0.3, le=4.0)
    device_index: int | None = None


class CleanRequest(BaseModel):
    confirm: bool = False
    paths: list[str] = Field(default_factory=list)
    category_ids: list[str] = Field(default_factory=list)


class ConnectionManager:
    def __init__(self) -> None:
        self._connections: set[WebSocket] = set()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._connections.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self._connections.discard(ws)

    async def broadcast_json(self, payload: dict[str, Any]) -> None:
        if not self._connections:
            return
        dead: list[WebSocket] = []
        for ws in list(self._connections):
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._connections.discard(ws)


# Global service instances
db = MetricsDB()
collector = SystemCollector()
ml_engine = AnomalyEngine()
benchmark_engine = BenchmarkEngine()
stress_controller = StressTestController()
ws_manager = ConnectionManager()

_latest_payload: dict[str, Any] = {}
_latest_top_processes: list[dict[str, Any]] = []
_bg_task: asyncio.Task[None] | None = None


async def _metrics_loop() -> None:
    """Continuously collect metrics every 1s, score with ML, persist & broadcast."""
    global _latest_payload, _latest_top_processes
    tick = 0
    while True:
        try:
            snapshot = await asyncio.to_thread(collector.collect)
            ai_state = await asyncio.to_thread(ml_engine.evaluate, snapshot)

            # Refresh top processes on anomaly or every 3 seconds
            if ai_state.get("is_anomaly") or tick % 3 == 0 or not _latest_top_processes:
                _latest_top_processes = await asyncio.to_thread(collector.get_top_processes, 5)

            payload = {
                "type": "metrics",
                "metrics": snapshot,
                "ai": ai_state,
                "top_processes": _latest_top_processes,
                "stress_test": stress_controller.get_status(),
            }
            _latest_payload = payload

            # Persist to SQLite every 2 ticks or immediately on anomaly
            if tick % 2 == 0 or ai_state.get("is_anomaly"):
                await asyncio.to_thread(db.insert_metric, snapshot, ai_state)

            if ai_state.get("should_log"):
                await asyncio.to_thread(
                    db.insert_anomaly,
                    ai_state.get("severity", "warning"),
                    float(ai_state.get("health_score", 0.0)),
                    float(ai_state.get("anomaly_score", 0.0)),
                    ai_state.get("reasons", []),
                    snapshot,
                )

            # Prune metrics older than 7 days once per hour
            if tick > 0 and tick % 3600 == 0:
                await asyncio.to_thread(db.prune_old_metrics)

            await ws_manager.broadcast_json(payload)
            tick += 1
        except asyncio.CancelledError:
            break
        except Exception:
            # Never let a single hiccup stop the monitoring loop
            pass
        await asyncio.sleep(1.0)


@contextlib.asynccontextmanager
async def lifespan(_app: FastAPI):
    global _bg_task
    _bg_task = asyncio.create_task(_metrics_loop())
    try:
        yield
    finally:
        if _bg_task is not None:
            _bg_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await _bg_task
        collector.close()
        db.close()


app = FastAPI(
    title="NetChronos API",
    version="1.0.0",
    lifespan=lifespan,
)

# Static UI assets
if UI_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(UI_DIR)), name="static")


@app.get("/", include_in_schema=False)
async def serve_index() -> FileResponse:
    index_path = UI_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="UI index.html not found.")
    return FileResponse(index_path)


@app.get("/api/health")
async def api_health() -> dict[str, Any]:
    return {"status": "ok", "ts": time.time()}


@app.get("/api/system/info")
async def api_system_info() -> dict[str, Any]:
    return await asyncio.to_thread(collector.get_system_info)


@app.get("/api/metrics/current")
async def api_metrics_current() -> dict[str, Any]:
    if _latest_payload:
        return _latest_payload
    snapshot = await asyncio.to_thread(collector.collect)
    ai_state = await asyncio.to_thread(ml_engine.evaluate, snapshot)
    return {"type": "metrics", "metrics": snapshot, "ai": ai_state}


@app.get("/api/metrics/history")
async def api_metrics_history(limit: int = 120) -> dict[str, Any]:
    rows = await asyncio.to_thread(db.get_recent_metrics, limit)
    return {"items": rows}


@app.get("/api/diagnostics/battery")
async def api_diagnostics_battery() -> dict[str, Any]:
    return await asyncio.to_thread(get_battery_report)


@app.get("/api/diagnostics/audio/devices")
async def api_diagnostics_audio_devices() -> dict[str, Any]:
    return await asyncio.to_thread(list_audio_input_devices)


@app.post("/api/diagnostics/audio/test")
async def api_diagnostics_audio_test(req: AudioTestRequest) -> dict[str, Any]:
    return await asyncio.to_thread(
        test_microphone_level,
        req.duration_seconds,
        req.device_index,
    )


@app.get("/api/diagnostics/camera/check")
async def api_diagnostics_camera_check(index: int = 0, preview: bool = True) -> dict[str, Any]:
    return await asyncio.to_thread(check_camera, index, preview)


@app.post("/api/cleaner/scan")
async def api_cleaner_scan() -> dict[str, Any]:
    return await asyncio.to_thread(scan_cleanup_targets)


@app.post("/api/cleaner/clean")
async def api_cleaner_clean(req: CleanRequest) -> dict[str, Any]:
    result = await asyncio.to_thread(
        clean_selected_files,
        req.paths,
        req.category_ids,
        req.confirm,
    )
    if result.get("ok"):
        await asyncio.to_thread(
            db.insert_cleanup,
            result.get("files_deleted", 0),
            result.get("bytes_freed", 0),
            result.get("skipped_count", 0),
            result.get("categories", {}),
        )
    return result


@app.get("/api/cleaner/history")
async def api_cleaner_history(limit: int = 15) -> dict[str, Any]:
    rows = await asyncio.to_thread(db.get_cleanup_history, limit)
    return {"items": rows}


@app.post("/api/benchmark/run")
async def api_benchmark_run() -> dict[str, Any]:
    result = await asyncio.to_thread(benchmark_engine.run)
    if result.get("ok"):
        await asyncio.to_thread(db.insert_benchmark, result)
    return result


@app.get("/api/benchmark/history")
async def api_benchmark_history(limit: int = 15) -> dict[str, Any]:
    rows = await asyncio.to_thread(db.get_benchmark_history, limit)
    return {"items": rows}


@app.get("/api/ai/status")
async def api_ai_status() -> dict[str, Any]:
    return await asyncio.to_thread(ml_engine.get_status)


@app.get("/api/ai/anomalies")
async def api_ai_anomalies(limit: int = 40) -> dict[str, Any]:
    rows = await asyncio.to_thread(db.get_anomalies, limit)
    return {"items": rows}


@app.post("/api/ai/retrain")
async def api_ai_retrain() -> dict[str, Any]:
    rows = await asyncio.to_thread(db.get_recent_metrics, 2000)
    return await asyncio.to_thread(ml_engine.train_model, rows)


# ---- Phase 2 Endpoints ----
@app.post("/api/ml/train")
async def api_ml_train() -> dict[str, Any]:
    rows = await asyncio.to_thread(db.get_recent_metrics, 2000)
    return await asyncio.to_thread(ml_engine.train_model, rows)


@app.get("/api/ml/forecast")
async def api_ml_forecast() -> dict[str, Any]:
    rows = await asyncio.to_thread(db.get_recent_metrics, 120)
    return await asyncio.to_thread(ml_engine.forecast_next_5m, rows)


@app.get("/api/ml/root-cause")
async def api_ml_root_cause(limit: int = 5) -> dict[str, Any]:
    procs = await asyncio.to_thread(collector.get_top_processes, limit)
    ai_info = _latest_payload.get("ai", {}) if _latest_payload else {}
    return {
        "ok": True,
        "ts": time.time(),
        "is_anomaly": bool(ai_info.get("is_anomaly")),
        "reasons": ai_info.get("reasons", []),
        "processes": procs,
    }


@app.post("/api/demo/stress-test")
async def api_demo_stress_test(duration_seconds: float = 10.0) -> dict[str, Any]:
    return await asyncio.to_thread(stress_controller.start, duration_seconds, 256)


@app.get("/api/demo/stress-test/status")
async def api_demo_stress_test_status() -> dict[str, Any]:
    return stress_controller.get_status()


@app.get("/api/export-report", response_class=HTMLResponse)
async def api_export_report() -> HTMLResponse:
    sys_info = await asyncio.to_thread(collector.get_system_info)
    metrics = _latest_payload.get("metrics") if _latest_payload else await asyncio.to_thread(collector.collect)
    ai_status = await asyncio.to_thread(ml_engine.get_status)
    if _latest_payload.get("ai"):
        ai_status["health_score"] = _latest_payload["ai"].get("health_score")
    battery = await asyncio.to_thread(get_battery_report)
    benchmarks = await asyncio.to_thread(db.get_benchmark_history, 5)
    anomalies = await asyncio.to_thread(db.get_anomalies, 20)
    top_procs = await asyncio.to_thread(collector.get_top_processes, 5)

    report_html = await asyncio.to_thread(
        generate_html_report,
        sys_info,
        metrics,
        battery,
        benchmarks,
        ai_status,
        anomalies,
        top_procs,
    )
    filename = f"netchronos-report-{time.strftime('%Y%m%d-%H%M%S')}.html"
    return HTMLResponse(
        content=report_html,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.websocket("/ws/metrics")
async def ws_metrics(ws: WebSocket) -> None:
    await ws_manager.connect(ws)
    try:
        if _latest_payload:
            await ws.send_json(_latest_payload)
        while True:
            # Keep socket alive; ignore client pings or echo
            _ = await ws.receive_text()
    except WebSocketDisconnect:
        ws_manager.disconnect(ws)
    except Exception:
        ws_manager.disconnect(ws)
