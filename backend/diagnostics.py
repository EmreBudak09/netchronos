"""Hardware diagnostics: Windows battery report parser, microphone test & camera check."""

from __future__ import annotations

import base64
import html
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import numpy as np
import psutil

try:
    import sounddevice as sd  # type: ignore

    _SD_AVAILABLE = True
except Exception:
    sd = None
    _SD_AVAILABLE = False

try:
    import cv2  # type: ignore

    _CV2_AVAILABLE = True
except Exception:
    cv2 = None
    _CV2_AVAILABLE = False


def _parse_mwh(text: str | None) -> int | None:
    if not text:
        return None
    cleaned = re.sub(r"[^\d]", "", text)
    if not cleaned:
        return None
    try:
        return int(cleaned)
    except ValueError:
        return None


def _extract_label_value(raw_html: str, labels: list[str]) -> str | None:
    """Extract cell value following a label cell in Windows powercfg HTML report."""
    for label in labels:
        pattern = re.compile(
            rf"<span[^>]*class=\"label\"[^>]*>\s*{re.escape(label)}\s*</span>\s*</td>\s*<td[^>]*>(.*?)</td>",
            re.IGNORECASE | re.DOTALL,
        )
        m = pattern.search(raw_html)
        if m:
            val = re.sub(r"<[^>]+>", "", m.group(1))
            val = html.unescape(val).strip()
            if val and val != "-":
                return val

        # Fallback pattern without span class="label"
        pattern2 = re.compile(
            rf"<td[^>]*>\s*{re.escape(label)}\s*</td>\s*<td[^>]*>(.*?)</td>",
            re.IGNORECASE | re.DOTALL,
        )
        m2 = pattern2.search(raw_html)
        if m2:
            val = re.sub(r"<[^>]+>", "", m2.group(1))
            val = html.unescape(val).strip()
            if val and val != "-":
                return val
    return None


def get_battery_report() -> dict[str, Any]:
    """Run Windows powercfg /batteryreport and parse health % and cycle count."""
    live_batt = None
    try:
        b = psutil.sensors_battery()
        if b is not None:
            secs_left = None
            if b.secsleft not in (
                psutil.POWER_TIME_UNLIMITED,
                psutil.POWER_TIME_UNKNOWN,
                -1,
                -2,
            ):
                secs_left = int(b.secsleft)
            live_batt = {
                "percent": round(float(b.percent), 1),
                "plugged": bool(b.power_plugged),
                "secs_left": secs_left,
            }
    except Exception:
        live_batt = None

    if sys.platform != "win32":
        return {
            "supported": False,
            "has_battery": live_batt is not None,
            "live": live_batt,
            "message": "powercfg /batteryreport yalnızca Windows işletim sisteminde desteklenir.",
        }

    tmp_file = Path(tempfile.gettempdir()) / f"netchronos_battery_{int(time.time())}.html"
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            ["powercfg", "/batteryreport", "/output", str(tmp_file)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            creationflags=creationflags,
        )

        if proc.returncode != 0 or not tmp_file.exists():
            return {
                "supported": True,
                "has_battery": live_batt is not None,
                "live": live_batt,
                "design_capacity_mwh": None,
                "full_charge_capacity_mwh": None,
                "health_percent": None,
                "cycle_count": None,
                "message": "Bu sistemde batarya algılanmadı (masaüstü bilgisayar olabilir) veya rapor oluşturulamadı.",
                "raw_stderr": (proc.stderr or "").strip()[:300],
            }

        raw_html = tmp_file.read_text(encoding="utf-8", errors="ignore")

        name = _extract_label_value(raw_html, ["NAME", "AD"])
        manufacturer = _extract_label_value(raw_html, ["MANUFACTURER", "ÜRETİCİ"])
        chemistry = _extract_label_value(raw_html, ["CHEMISTRY", "KİMYA"])
        design_str = _extract_label_value(
            raw_html, ["DESIGN CAPACITY", "TASARIM KAPASİTESİ"]
        )
        full_str = _extract_label_value(
            raw_html, ["FULL CHARGE CAPACITY", "TAM ŞARJ KAPASİTESİ"]
        )
        cycle_str = _extract_label_value(raw_html, ["CYCLE COUNT", "DÖNGÜ SAYISI"])

        design_mwh = _parse_mwh(design_str)
        full_mwh = _parse_mwh(full_str)
        cycle_count = _parse_mwh(cycle_str)

        health_pct = None
        if design_mwh and full_mwh and design_mwh > 0:
            health_pct = round(min((full_mwh / design_mwh) * 100.0, 100.0), 1)

        has_battery = bool(live_batt is not None or design_mwh or full_mwh)

        return {
            "supported": True,
            "has_battery": has_battery,
            "live": live_batt,
            "name": name,
            "manufacturer": manufacturer,
            "chemistry": chemistry,
            "design_capacity_mwh": design_mwh,
            "full_charge_capacity_mwh": full_mwh,
            "health_percent": health_pct,
            "cycle_count": cycle_count,
            "wear_percent": round(max(100.0 - health_pct, 0.0), 1) if health_pct is not None else None,
            "message": (
                "Batarya raporu başarıyla analiz edildi."
                if has_battery
                else "Sistemde takılı batarya bulunamadı."
            ),
        }
    except subprocess.TimeoutExpired:
        return {
            "supported": True,
            "has_battery": live_batt is not None,
            "live": live_batt,
            "message": "Batarya raporu zaman aşımına uğradı.",
        }
    except Exception as exc:
        return {
            "supported": True,
            "has_battery": live_batt is not None,
            "live": live_batt,
            "message": f"Batarya raporu okunamadı: {exc}",
        }
    finally:
        try:
            if tmp_file.exists():
                tmp_file.unlink()
        except OSError:
            pass


def list_audio_input_devices() -> dict[str, Any]:
    """List available microphone input devices."""
    if not _SD_AVAILABLE:
        return {
            "available": False,
            "devices": [],
            "message": "sounddevice kütüphanesi yüklü değil.",
        }
    try:
        devices = sd.query_devices()
        default_in = None
        try:
            default_in = sd.default.device[0]
        except Exception:
            default_in = None

        inputs = []
        for idx, dev in enumerate(devices):
            if int(dev.get("max_input_channels", 0)) > 0:
                inputs.append(
                    {
                        "index": idx,
                        "name": dev.get("name", f"Input {idx}"),
                        "channels": int(dev.get("max_input_channels", 0)),
                        "sample_rate": int(dev.get("default_samplerate", 44100)),
                        "is_default": idx == default_in,
                    }
                )
        return {
            "available": len(inputs) > 0,
            "devices": inputs,
            "message": f"{len(inputs)} mikrofon cihazı algılandı." if inputs else "Mikrofon cihazı bulunamadı.",
        }
    except Exception as exc:
        return {
            "available": False,
            "devices": [],
            "message": f"Ses cihazları sorgulanamadı: {exc}",
        }


def test_microphone_level(duration_seconds: float = 1.2, device_index: int | None = None) -> dict[str, Any]:
    """Record a short microphone sample and report RMS, peak dBFS and 0-100 level."""
    if not _SD_AVAILABLE:
        return {
            "ok": False,
            "message": "sounddevice kütüphanesi kullanılabilir değil.",
        }

    duration_seconds = max(0.3, min(float(duration_seconds), 4.0))
    samplerate = 44100

    try:
        if device_index is not None:
            dev_info = sd.query_devices(device_index, "input")
        else:
            dev_info = sd.query_devices(None, "input")
        samplerate = int(dev_info.get("default_samplerate", 44100)) or 44100
        dev_name = str(dev_info.get("name", "Varsayılan Mikrofon"))
    except Exception as exc:
        return {
            "ok": False,
            "message": f"Aktif mikrofon bulunamadı: {exc}",
        }

    try:
        frames = int(samplerate * duration_seconds)
        recording = sd.rec(
            frames,
            samplerate=samplerate,
            channels=1,
            dtype="float32",
            device=device_index,
        )
        sd.wait()

        samples = np.asarray(recording, dtype=np.float32).flatten()
        if samples.size == 0:
            return {"ok": False, "message": "Ses örneği boş döndü."}

        rms = float(np.sqrt(np.mean(np.square(samples))))
        peak = float(np.max(np.abs(samples)))
        rms_db = round(20.0 * float(np.log10(max(rms, 1e-6))), 1)
        peak_db = round(20.0 * float(np.log10(max(peak, 1e-6))), 1)
        # Map [-60 dB, 0 dB] -> [0, 100]
        level_pct = round(max(0.0, min(100.0, (rms_db + 60.0) / 60.0 * 100.0)), 1)

        if level_pct < 5:
            signal_status = "Sessiz / Çok Düşük"
        elif level_pct < 25:
            signal_status = "Düşük Sinyal"
        elif level_pct < 75:
            signal_status = "Sağlıklı"
        else:
            signal_status = "Yüksek / Kırpılma Riski"

        return {
            "ok": True,
            "device_name": dev_name,
            "duration_seconds": duration_seconds,
            "sample_rate": samplerate,
            "rms": round(rms, 5),
            "peak": round(peak, 5),
            "rms_dbfs": rms_db,
            "peak_dbfs": peak_db,
            "level_percent": level_pct,
            "signal_status": signal_status,
            "message": f"Mikrofon testi tamamlandı: {signal_status} ({rms_db} dBFS).",
        }
    except Exception as exc:
        return {
            "ok": False,
            "message": f"Mikrofon kaydı başarısız: {exc}",
        }


def check_camera(camera_index: int = 0, include_preview: bool = True) -> dict[str, Any]:
    """Check camera availability, capture a single frame, and optionally return a base64 preview."""
    if not _CV2_AVAILABLE:
        return {
            "ok": False,
            "available": False,
            "message": "opencv-python (cv2) yüklü değil.",
        }

    cap = None
    try:
        # Use DirectShow on Windows first for faster open and better compatibility
        if sys.platform == "win32":
            cap = cv2.VideoCapture(int(camera_index), cv2.CAP_DSHOW)
            if not cap or not cap.isOpened():
                if cap:
                    cap.release()
                cap = cv2.VideoCapture(int(camera_index))
        else:
            cap = cv2.VideoCapture(int(camera_index))

        if not cap or not cap.isOpened():
            return {
                "ok": False,
                "available": False,
                "camera_index": camera_index,
                "message": "Kamera algılanamadı veya başka bir uygulama tarafından kullanılıyor.",
            }

        # Warm-up reads so auto-exposure settles
        frame = None
        ret = False
        for _ in range(4):
            ret, frame = cap.read()

        if not ret or frame is None:
            return {
                "ok": False,
                "available": True,
                "camera_index": camera_index,
                "message": "Kamera açıldı ancak görüntü karesi okunamadı.",
            }

        height, width = frame.shape[:2]
        brightness = round(float(np.mean(frame)), 1)
        preview_data_url = None

        if include_preview:
            target_w = 480
            scale = min(1.0, target_w / max(width, 1))
            if scale < 1.0:
                resized = cv2.resize(
                    frame,
                    (int(width * scale), int(height * scale)),
                    interpolation=cv2.INTER_AREA,
                )
            else:
                resized = frame
            ok_enc, buf = cv2.imencode(".jpg", resized, [int(cv2.IMWRITE_JPEG_QUALITY), 75])
            if ok_enc:
                b64 = base64.b64encode(buf.tobytes()).decode("ascii")
                preview_data_url = f"data:image/jpeg;base64,{b64}"

        return {
            "ok": True,
            "available": True,
            "camera_index": camera_index,
            "width": int(width),
            "height": int(height),
            "avg_brightness": brightness,
            "is_covered": brightness < 8.0,
            "preview_data_url": preview_data_url,
            "message": (
                f"Kamera aktif ({width}x{height})."
                + (" Uyarı: Görüntü çok karanlık (kapak kapalı olabilir)." if brightness < 8.0 else "")
            ),
        }
    except Exception as exc:
        return {
            "ok": False,
            "available": False,
            "camera_index": camera_index,
            "message": f"Kamera kontrolü başarısız: {exc}",
        }
    finally:
        if cap is not None:
            try:
                cap.release()
            except Exception:
                pass
