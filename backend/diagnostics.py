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


def generate_html_report(
    system_info: dict[str, Any],
    metrics: dict[str, Any],
    battery: dict[str, Any],
    benchmarks: list[dict[str, Any]],
    ai_status: dict[str, Any],
    anomalies: list[dict[str, Any]],
    top_processes: list[dict[str, Any]],
) -> str:
    """Generate a standalone dark-themed HTML system report (OMEN Gaming Hub aesthetic)."""
    esc = html.escape
    generated_at = time.strftime("%d.%m.%Y %H:%M:%S")
    cpu = metrics.get("cpu", {})
    ram = metrics.get("ram", {})
    gpu = metrics.get("gpu", {})
    disk = metrics.get("disk", {})
    net = metrics.get("network", {})

    gpus_html = "".join(
        f"<li><strong>{esc(str(g.get('name', 'GPU')))}</strong> "
        f"<span class='muted'>({esc(str(g.get('vendor', 'N/A')))} • {esc(str(g.get('source', 'wmi')).upper())} • Driver: {esc(str(g.get('driver_version', 'N/A')))})</span></li>"
        for g in (system_info.get("gpus") or [])
    ) or "<li class='muted'>GPU bilgisi alınamadı.</li>"

    latest_bench = benchmarks[0] if benchmarks else None
    bench_html = (
        f"""
        <div class="grid-4">
          <div class="kpi"><span>Toplam Skor</span><strong class="red">{esc(str(latest_bench.get('total_score', '--')))}</strong></div>
          <div class="kpi"><span>CPU Skoru</span><strong>{esc(str(latest_bench.get('cpu_score', '--')))}</strong></div>
          <div class="kpi"><span>RAM Skoru</span><strong class="cyan">{esc(str(latest_bench.get('ram_score', '--')))}</strong></div>
          <div class="kpi"><span>Disk Skoru</span><strong class="cyan">{esc(str(latest_bench.get('disk_score', '--')))}</strong></div>
        </div>
        <p class="muted" style="margin-top:8px;">Sınıf: <strong class="cyan">{esc(str(latest_bench.get('tier', 'N/A')))}</strong></p>
        """
        if latest_bench
        else "<p class='muted'>Henüz kaydedilmiş benchmark sonucu yok.</p>"
    )

    if battery.get("has_battery"):
        batt_html = f"""
        <div class="grid-4">
          <div class="kpi"><span>Batarya Sağlığı</span><strong class="cyan">{esc(str(battery.get('health_percent', 'N/A')))}%</strong></div>
          <div class="kpi"><span>Döngü Sayısı</span><strong class="red">{esc(str(battery.get('cycle_count', 'N/A')))}</strong></div>
          <div class="kpi"><span>Tasarım Kapasitesi</span><strong>{esc(str(battery.get('design_capacity_mwh', 'N/A')))} mWh</strong></div>
          <div class="kpi"><span>Tam Şarj</span><strong>{esc(str(battery.get('full_charge_capacity_mwh', 'N/A')))} mWh</strong></div>
        </div>
        """
    else:
        batt_html = f"<p class='muted'>{esc(str(battery.get('message', 'Batarya algılanmadı.')))}</p>"

    proc_rows = "".join(
        f"<tr><td>{esc(str(p.get('name', '')))}</td><td>{esc(str(p.get('pid', '')))}</td>"
        f"<td class='red'>{esc(str(p.get('cpu_percent', 0)))}%</td>"
        f"<td class='cyan'>{esc(str(p.get('memory_mb', 0)))} MB</td></tr>"
        for p in (top_processes or [])
    ) or "<tr><td colspan='4' class='muted'>Süreç bilgisi yok.</td></tr>"

    anom_rows = "".join(
        f"<tr><td>{esc(time.strftime('%d.%m.%Y %H:%M:%S', time.localtime(float(a.get('ts', 0)))))}</td>"
        f"<td>{esc(str(a.get('severity', 'warning')).upper())}</td>"
        f"<td>{esc(str(a.get('health_score', '--')))}</td>"
        f"<td>{esc(', '.join(a.get('reasons') or []) or '--')}</td></tr>"
        for a in (anomalies or [])[:15]
    ) or "<tr><td colspan='4' class='muted'>Anomali kaydı yok.</td></tr>"

    return f"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>NetChronos Sistem Raporu — {esc(str(system_info.get('hostname', 'PC')))}</title>
<style>
  body {{ margin:0; padding:28px; background:#0d0f14; color:#eef1f7; font-family:"Segoe UI",system-ui,sans-serif; }}
  .wrap {{ max-width:980px; margin:0 auto; }}
  header {{ display:flex; justify-content:space-between; align-items:center; border-bottom:1px solid rgba(255,255,255,0.1); padding-bottom:16px; margin-bottom:20px; }}
  .brand {{ font-size:24px; font-weight:800; letter-spacing:1.5px; }}
  .brand span {{ color:#ff2e4c; }}
  .sub {{ font-size:12px; color:#00e5ff; letter-spacing:1.4px; }}
  .card {{ background:#151821; border:1px solid rgba(255,255,255,0.08); border-radius:14px; padding:18px 20px; margin-bottom:16px; }}
  h2 {{ margin:0 0 12px; font-size:12px; letter-spacing:1.5px; color:#8b94a8; text-transform:uppercase; }}
  .grid-4 {{ display:grid; grid-template-columns:repeat(4,1fr); gap:12px; }}
  .kpi {{ background:rgba(255,255,255,0.03); border:1px solid rgba(255,255,255,0.06); border-radius:10px; padding:12px; }}
  .kpi span {{ display:block; font-size:11px; color:#8b94a8; margin-bottom:4px; }}
  .kpi strong {{ font-size:19px; }}
  .red {{ color:#ff2e4c; }}
  .cyan {{ color:#00e5ff; }}
  .muted {{ color:#8b94a8; font-size:13px; }}
  ul {{ margin:8px 0 0; padding-left:18px; line-height:1.7; }}
  table {{ width:100%; border-collapse:collapse; font-size:13px; }}
  th, td {{ text-align:left; padding:8px 10px; border-bottom:1px solid rgba(255,255,255,0.07); }}
  th {{ color:#8b94a8; font-size:11px; text-transform:uppercase; letter-spacing:0.8px; }}
  footer {{ text-align:center; color:#8b94a8; font-size:12px; margin-top:20px; }}
  @media (max-width:720px) {{ .grid-4 {{ grid-template-columns:repeat(2,1fr); }} }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <div class="brand">NET<span>CHRONOS</span></div>
      <div class="sub">SYSTEM DIAGNOSTIC REPORT</div>
    </div>
    <div style="text-align:right;" class="muted">
      <div><strong>{esc(str(system_info.get('hostname', 'Unknown')))}</strong> ({esc(str(system_info.get('device_type', 'PC')))})</div>
      <div>Oluşturulma: {esc(generated_at)}</div>
    </div>
  </header>

  <section class="card">
    <h2>Donanım Özeti</h2>
    <div class="grid-4">
      <div class="kpi"><span>İşletim Sistemi</span><strong style="font-size:14px;">{esc(str(system_info.get('os', 'N/A')))}</strong></div>
      <div class="kpi"><span>İşlemci (CPU)</span><strong style="font-size:13px;">{esc(str(system_info.get('cpu_name', 'N/A')))}</strong></div>
      <div class="kpi"><span>Çekirdek</span><strong>{esc(str(system_info.get('cpu_cores_physical', 0)))}F / {esc(str(system_info.get('cpu_cores_logical', 0)))}M</strong></div>
      <div class="kpi"><span>Toplam Bellek</span><strong class="cyan">{esc(str(system_info.get('ram_total_gb', '--')))} GB</strong></div>
    </div>
    <ul>{gpus_html}</ul>
  </section>

  <section class="card">
    <h2>Anlık Telemetri</h2>
    <div class="grid-4">
      <div class="kpi"><span>CPU Yükü</span><strong class="red">{esc(str(cpu.get('percent', 0)))}%</strong></div>
      <div class="kpi"><span>RAM Yükü</span><strong class="cyan">{esc(str(ram.get('percent', 0)))}%</strong></div>
      <div class="kpi"><span>Disk R / W</span><strong style="font-size:14px;">{esc(str(disk.get('read_mbps', 0)))} / {esc(str(disk.get('write_mbps', 0)))} MB/s</strong></div>
      <div class="kpi"><span>Ağ ↓ / ↑</span><strong style="font-size:14px;">{esc(str(net.get('down_mbps', 0)))} / {esc(str(net.get('up_mbps', 0)))} MB/s</strong></div>
    </div>
    <p class="muted" style="margin-top:8px;">GPU: {esc(str(gpu.get('name', 'N/A')))} • Sıcaklık: {esc(str(gpu.get('temperature', 'N/A')))}°C • Aktif İşlem: {esc(str(metrics.get('process_count', '--')))}</p>
  </section>

  <section class="card">
    <h2>Batarya Sağlığı</h2>
    {batt_html}
  </section>

  <section class="card">
    <h2>Son Benchmark Skoru</h2>
    {bench_html}
  </section>

  <section class="card">
    <h2>AI Anomali Durumu (Isolation Forest)</h2>
    <div class="grid-4">
      <div class="kpi"><span>Model Durumu</span><strong class="cyan">{esc(str(ai_status.get('state', 'warmup')).upper())}</strong></div>
      <div class="kpi"><span>Sağlık Skoru</span><strong class="cyan">{esc(str(ai_status.get('health_score', '--')))}</strong></div>
      <div class="kpi"><span>Toplanan Örnek</span><strong>{esc(str(ai_status.get('samples_collected', 0)))}</strong></div>
      <div class="kpi"><span>Toplam Anomali</span><strong class="red">{esc(str(ai_status.get('total_anomalies', 0)))}</strong></div>
    </div>
  </section>

  <section class="card">
    <h2>En Yoğun 5 Süreç (Kök Neden)</h2>
    <table>
      <thead><tr><th>Süreç</th><th>PID</th><th>CPU</th><th>RAM</th></tr></thead>
      <tbody>{proc_rows}</tbody>
    </table>
  </section>

  <section class="card">
    <h2>Son Anomali Kayıtları</h2>
    <table>
      <thead><tr><th>Zaman</th><th>Seviye</th><th>Sağlık</th><th>Nedenler</th></tr></thead>
      <tbody>{anom_rows}</tbody>
    </table>
  </section>

  <footer>NetChronos System Command Suite — Otomatik Üretilmiş Sistem Raporu</footer>
</div>
</body>
</html>"""
