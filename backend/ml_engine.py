"""Isolation Forest live anomaly detection & 0-100 System Health Score engine."""

from __future__ import annotations

import pickle
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import StandardScaler

DEFAULT_MODEL_PATH = Path(__file__).resolve().parent.parent / "models" / "isolation_forest.pkl"
MIN_SAMPLES_TO_TRAIN = 30
AUTO_RETRAIN_INTERVAL = 180  # retrain every N new samples


class AnomalyEngine:
    """Real-time Isolation Forest anomaly detector with persistent model state."""

    FEATURE_NAMES = [
        "cpu_percent",
        "ram_percent",
        "gpu_percent",
        "vram_percent",
        "disk_read_mbps",
        "disk_write_mbps",
        "net_up_mbps",
        "net_down_mbps",
        "cpu_temp",
        "gpu_temp",
    ]

    def __init__(self, model_path: Path | str | None = None, window_size: int = 600) -> None:
        self.model_path = Path(model_path) if model_path else DEFAULT_MODEL_PATH
        self.model_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._buffer: deque[list[float]] = deque(maxlen=window_size)
        self._scaler: StandardScaler | None = None
        self._model: IsolationForest | None = None
        self._trained_at: float | None = None
        self._samples_since_train = 0
        self._last_anomaly_logged_at = 0.0
        self._total_anomalies = 0
        self._load_model()

    def _extract_features(self, snapshot: dict[str, Any]) -> list[float]:
        cpu = snapshot.get("cpu", {})
        ram = snapshot.get("ram", {})
        gpu = snapshot.get("gpu", {})
        disk = snapshot.get("disk", {})
        net = snapshot.get("network", {})

        def _num(val: Any) -> float:
            if val is None:
                return 0.0
            try:
                return float(val)
            except (TypeError, ValueError):
                return 0.0

        return [
            _num(cpu.get("percent")),
            _num(ram.get("percent")),
            _num(gpu.get("percent")),
            _num(gpu.get("vram_percent")),
            _num(disk.get("read_mbps")),
            _num(disk.get("write_mbps")),
            _num(net.get("up_mbps")),
            _num(net.get("down_mbps")),
            _num(cpu.get("temperature")),
            _num(gpu.get("temperature")),
        ]

    def _save_model(self) -> None:
        if self._model is None or self._scaler is None:
            return
        try:
            payload = {
                "model": self._model,
                "scaler": self._scaler,
                "trained_at": self._trained_at,
                "feature_names": self.FEATURE_NAMES,
            }
            with open(self.model_path, "wb") as f:
                pickle.dump(payload, f)
        except Exception:
            pass

    def _load_model(self) -> None:
        if not self.model_path.exists():
            return
        try:
            with open(self.model_path, "rb") as f:
                payload = pickle.load(f)
            if (
                payload.get("feature_names") == self.FEATURE_NAMES
                and payload.get("model") is not None
                and payload.get("scaler") is not None
            ):
                self._model = payload["model"]
                self._scaler = payload["scaler"]
                self._trained_at = payload.get("trained_at")
        except Exception:
            self._model = None
            self._scaler = None

    def _fit_locked(self) -> bool:
        if len(self._buffer) < MIN_SAMPLES_TO_TRAIN:
            return False
        X = np.asarray(list(self._buffer), dtype=np.float64)
        scaler = StandardScaler()
        X_scaled = scaler.fit_transform(X)
        model = IsolationForest(
            n_estimators=100,
            contamination=0.05,
            random_state=42,
            n_jobs=1,
        )
        model.fit(X_scaled)
        self._scaler = scaler
        self._model = model
        self._trained_at = time.time()
        self._samples_since_train = 0
        self._save_model()
        return True

    def retrain(self) -> dict[str, Any]:
        with self._lock:
            if len(self._buffer) < MIN_SAMPLES_TO_TRAIN:
                return {
                    "ok": False,
                    "message": f"Eğitim için en az {MIN_SAMPLES_TO_TRAIN} örnek gerekli (mevcut: {len(self._buffer)}).",
                    "samples_collected": len(self._buffer),
                    "samples_required": MIN_SAMPLES_TO_TRAIN,
                }
            ok = self._fit_locked()
            return {
                "ok": ok,
                "message": "Isolation Forest modeli güncel sistem davranışıyla yeniden eğitildi."
                if ok
                else "Model eğitilemedi.",
                "trained_at": self._trained_at,
                "samples_used": len(self._buffer),
            }

    def _identify_reasons(self, snapshot: dict[str, Any], is_anomaly: bool) -> list[str]:
        reasons: list[str] = []
        cpu_pct = float(snapshot.get("cpu", {}).get("percent") or 0.0)
        ram_pct = float(snapshot.get("ram", {}).get("percent") or 0.0)
        gpu_pct = float(snapshot.get("gpu", {}).get("percent") or 0.0)
        cpu_temp = snapshot.get("cpu", {}).get("temperature")
        gpu_temp = snapshot.get("gpu", {}).get("temperature")
        disk_w = float(snapshot.get("disk", {}).get("write_mbps") or 0.0)
        disk_r = float(snapshot.get("disk", {}).get("read_mbps") or 0.0)
        net_down = float(snapshot.get("network", {}).get("down_mbps") or 0.0)
        net_up = float(snapshot.get("network", {}).get("up_mbps") or 0.0)

        if cpu_pct >= 88:
            reasons.append(f"Yüksek CPU yükü (%{cpu_pct:.0f})")
        if ram_pct >= 88:
            reasons.append(f"Kritik RAM kullanımı (%{ram_pct:.0f})")
        if gpu_pct >= 92:
            reasons.append(f"Yoğun GPU kullanımı (%{gpu_pct:.0f})")
        if cpu_temp is not None and float(cpu_temp) >= 85:
            reasons.append(f"Yüksek CPU sıcaklığı ({cpu_temp}°C)")
        if gpu_temp is not None and float(gpu_temp) >= 83:
            reasons.append(f"Yüksek GPU sıcaklığı ({gpu_temp}°C)")
        if disk_w >= 250 or disk_r >= 400:
            reasons.append(f"Ani Disk I/O sıçraması ({disk_r:.0f}/{disk_w:.0f} MB/s)")
        if net_down >= 40 or net_up >= 20:
            reasons.append(f"Yüksek ağ trafiği (↓{net_down:.1f} / ↑{net_up:.1f} MB/s)")

        if not reasons and is_anomaly:
            reasons.append("Sistem metriklerinde temel profile göre olağandışı sapma")
        return reasons

    def _compute_health_score(
        self,
        snapshot: dict[str, Any],
        is_anomaly: bool,
        anomaly_score: float,
    ) -> float:
        score = 100.0
        cpu_pct = float(snapshot.get("cpu", {}).get("percent") or 0.0)
        ram_pct = float(snapshot.get("ram", {}).get("percent") or 0.0)
        gpu_pct = snapshot.get("gpu", {}).get("percent")
        cpu_temp = snapshot.get("cpu", {}).get("temperature")
        gpu_temp = snapshot.get("gpu", {}).get("temperature")

        # Load penalties (gentle below 60%, steeper near 90-100%)
        if cpu_pct > 55:
            score -= (cpu_pct - 55) * 0.45
        if ram_pct > 65:
            score -= (ram_pct - 65) * 0.55
        if gpu_pct is not None and float(gpu_pct) > 80:
            score -= (float(gpu_pct) - 80) * 0.25

        # Temperature penalties (only if sensor exists)
        if cpu_temp is not None and float(cpu_temp) > 72:
            score -= (float(cpu_temp) - 72) * 0.9
        if gpu_temp is not None and float(gpu_temp) > 72:
            score -= (float(gpu_temp) - 72) * 0.8

        # Anomaly penalty
        if is_anomaly:
            penalty = min(18.0, 6.0 + max(0.0, -anomaly_score) * 45.0)
            score -= penalty

        return round(max(0.0, min(100.0, score)), 1)

    def evaluate(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        """Evaluate one live metric snapshot and return anomaly & health status."""
        features = self._extract_features(snapshot)
        with self._lock:
            self._buffer.append(features)
            self._samples_since_train += 1

            # Initial training when warmup completes
            if self._model is None and len(self._buffer) >= MIN_SAMPLES_TO_TRAIN:
                self._fit_locked()
            elif (
                self._model is not None
                and self._samples_since_train >= AUTO_RETRAIN_INTERVAL
                and len(self._buffer) >= MIN_SAMPLES_TO_TRAIN
            ):
                self._fit_locked()

            if self._model is None or self._scaler is None:
                health = self._compute_health_score(snapshot, False, 0.0)
                return {
                    "state": "warmup",
                    "model_ready": False,
                    "samples_collected": len(self._buffer),
                    "samples_required": MIN_SAMPLES_TO_TRAIN,
                    "is_anomaly": False,
                    "anomaly_score": 0.0,
                    "health_score": health,
                    "severity": "normal",
                    "reasons": [],
                    "trained_at": self._trained_at,
                    "total_anomalies": self._total_anomalies,
                    "should_log": False,
                }

            x_scaled = self._scaler.transform(np.asarray([features], dtype=np.float64))
            pred = int(self._model.predict(x_scaled)[0])  # -1 = anomaly, 1 = normal
            raw_score = float(self._model.decision_function(x_scaled)[0])
            is_anomaly = pred == -1

            reasons = self._identify_reasons(snapshot, is_anomaly)
            health = self._compute_health_score(snapshot, is_anomaly, raw_score)

            severity = "normal"
            if is_anomaly or health < 65:
                severity = "critical" if (health < 50 or raw_score < -0.14) else "warning"

            should_log = False
            now = time.time()
            if is_anomaly:
                self._total_anomalies += 1
                if now - self._last_anomaly_logged_at >= 10.0:
                    self._last_anomaly_logged_at = now
                    should_log = True

            return {
                "state": "active",
                "model_ready": True,
                "samples_collected": len(self._buffer),
                "samples_required": MIN_SAMPLES_TO_TRAIN,
                "is_anomaly": is_anomaly,
                "anomaly_score": round(raw_score, 4),
                "health_score": health,
                "severity": severity,
                "reasons": reasons,
                "trained_at": self._trained_at,
                "total_anomalies": self._total_anomalies,
                "should_log": should_log,
            }

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "state": "active" if self._model is not None else "warmup",
                "model_ready": self._model is not None,
                "model_path": str(self.model_path),
                "samples_collected": len(self._buffer),
                "samples_required": MIN_SAMPLES_TO_TRAIN,
                "trained_at": self._trained_at,
                "total_anomalies": self._total_anomalies,
                "feature_names": self.FEATURE_NAMES,
            }
