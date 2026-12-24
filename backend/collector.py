"""Dynamic hardware metrics collector with zero hardcoded hardware assumptions.

Supports NVIDIA GPUs via pynvml (nvidia-ml-py), with graceful fallbacks to WMI
(Windows) and platform introspection for AMD, Intel, or virtual GPUs.
"""

from __future__ import annotations

import os
import platform
import socket
import subprocess
import sys
import threading
import time
from typing import Any

import psutil

# Optional NVIDIA NVML library
try:
    import pynvml  # type: ignore

    _PYNVML_AVAILABLE = True
except Exception:
    pynvml = None
    _PYNVML_AVAILABLE = False

# Optional Windows WMI / COM libraries
if sys.platform == "win32":
    try:
        import wmi  # type: ignore

        _WMI_AVAILABLE = True
    except Exception:
        wmi = None
        _WMI_AVAILABLE = False

    try:
        import pythoncom  # type: ignore

        _PYTHONCOM_AVAILABLE = True
    except Exception:
        pythoncom = None
        _PYTHONCOM_AVAILABLE = False

    try:
        import winreg
    except Exception:
        winreg = None
else:
    wmi = None
    pythoncom = None
    winreg = None
    _WMI_AVAILABLE = False
    _PYTHONCOM_AVAILABLE = False


def _bytes_to_gb(val: float | int) -> float:
    return round(float(val) / (1024 ** 3), 2)


def _bytes_to_mb(val: float | int) -> float:
    return round(float(val) / (1024 ** 2), 2)


def _detect_cpu_name() -> str:
    """Detect real CPU model name without hardcoding."""
    if sys.platform == "win32" and winreg is not None:
        try:
            key = winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
            )
            name, _ = winreg.QueryValueEx(key, "ProcessorNameString")
            winreg.CloseKey(key)
            if name and str(name).strip():
                return " ".join(str(name).split())
        except Exception:
            pass

    if _WMI_AVAILABLE:
        try:
            if _PYTHONCOM_AVAILABLE:
                pythoncom.CoInitialize()
            c = wmi.WMI()
            cpus = c.Win32_Processor()
            if cpus and cpus[0].Name:
                return " ".join(str(cpus[0].Name).split())
        except Exception:
            pass

    proc = platform.processor()
    if proc:
        return proc
    return platform.machine() or "Unknown CPU"


def _detect_wmi_gpus() -> list[dict[str, Any]]:
    """Fallback GPU detection on Windows via WMI (works for AMD, Intel, NVIDIA, VMs)."""
    gpus: list[dict[str, Any]] = []
    if sys.platform != "win32":
        return gpus

    if _WMI_AVAILABLE:
        try:
            if _PYTHONCOM_AVAILABLE:
                pythoncom.CoInitialize()
            c = wmi.WMI()
            for ctrl in c.Win32_VideoController():
                name = (getattr(ctrl, "Name", None) or "Unknown GPU").strip()
                adapter_ram = getattr(ctrl, "AdapterRAM", None)
                vram_total_mb = 0.0
                if adapter_ram is not None:
                    try:
                        # AdapterRAM is unsigned 32-bit in WMI (may cap at 4GB)
                        ram_val = int(adapter_ram)
                        if ram_val < 0:
                            ram_val += 2 ** 32
                        if ram_val > 0:
                            vram_total_mb = round(ram_val / (1024 ** 2), 1)
                    except Exception:
                        vram_total_mb = 0.0

                driver_version = getattr(ctrl, "DriverVersion", None) or "N/A"
                vendor = "Unknown"
                lower = name.lower()
                if "nvidia" in lower:
                    vendor = "NVIDIA"
                elif "amd" in lower or "radeon" in lower:
                    vendor = "AMD"
                elif "intel" in lower:
                    vendor = "Intel"

                gpus.append(
                    {
                        "name": name,
                        "vendor": vendor,
                        "vram_total_mb": vram_total_mb,
                        "driver_version": str(driver_version),
                        "source": "wmi",
                    }
                )
        except Exception:
            pass

    if not gpus:
        # Second fallback: PowerShell Get-CimInstance
        try:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=4,
                creationflags=creationflags,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                for line in proc.stdout.splitlines():
                    name = line.strip()
                    if not name:
                        continue
                    lower = name.lower()
                    vendor = (
                        "NVIDIA"
                        if "nvidia" in lower
                        else "AMD"
                        if ("amd" in lower or "radeon" in lower)
                        else "Intel"
                        if "intel" in lower
                        else "Unknown"
                    )
                    gpus.append(
                        {
                            "name": name,
                            "vendor": vendor,
                            "vram_total_mb": 0.0,
                            "driver_version": "N/A",
                            "source": "cim",
                        }
                    )
        except Exception:
            pass

    return gpus


class SystemCollector:
    """Thread-safe collector for live CPU, RAM, GPU, VRAM, Disk I/O, Network & Temps."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._nvml_initialized = False
        self._nvml_handle = None
        self._nvml_name: str | None = None
        self._nvml_driver: str | None = None
        self._nvml_count = 0

        self._cpu_name = _detect_cpu_name()
        self._wmi_gpus: list[dict[str, Any]] = []
        self._wmi_temp_supported = True

        self._init_nvml()
        if not self._nvml_initialized:
            self._wmi_gpus = _detect_wmi_gpus()
        else:
            # Also store secondary GPUs (e.g., iGPU on laptops) for system info
            self._wmi_gpus = _detect_wmi_gpus()

        # Prime delta counters
        psutil.cpu_percent(interval=None, percpu=True)
        self._last_time = time.monotonic()
        try:
            self._last_disk = psutil.disk_io_counters()
        except Exception:
            self._last_disk = None
        try:
            self._last_net = psutil.net_io_counters()
        except Exception:
            self._last_net = None

        self._last_snapshot: dict[str, Any] | None = None
        self._proc_cache: dict[int, psutil.Process] = {}
        self._cpu_logical = max(1, psutil.cpu_count(logical=True) or 1)
        # Prime process CPU counters lightly once
        try:
            for p in psutil.process_iter(["pid"]):
                try:
                    p.cpu_percent(interval=None)
                    self._proc_cache[p.pid] = p
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                    continue
        except Exception:
            pass

    def _init_nvml(self) -> None:
        if not _PYNVML_AVAILABLE:
            return
        try:
            pynvml.nvmlInit()
            count = pynvml.nvmlDeviceGetCount()
            if count > 0:
                self._nvml_count = count
                self._nvml_handle = pynvml.nvmlDeviceGetHandleByIndex(0)
                name = pynvml.nvmlDeviceGetName(self._nvml_handle)
                if isinstance(name, bytes):
                    name = name.decode("utf-8", errors="ignore")
                self._nvml_name = str(name)
                try:
                    drv = pynvml.nvmlSystemGetDriverVersion()
                    if isinstance(drv, bytes):
                        drv = drv.decode("utf-8", errors="ignore")
                    self._nvml_driver = str(drv)
                except Exception:
                    self._nvml_driver = "N/A"
                self._nvml_initialized = True
        except Exception:
            self._nvml_initialized = False
            self._nvml_handle = None

    def _get_cpu_temperature(self) -> float | None:
        # 1. psutil sensors (Linux / some Windows drivers)
        try:
            if hasattr(psutil, "sensors_temperatures"):
                temps = psutil.sensors_temperatures()
                if temps:
                    for key in ("coretemp", "k10temp", "cpu_thermal", "zenpower", "acpitz"):
                        if key in temps and temps[key]:
                            vals = [t.current for t in temps[key] if t.current and t.current > 0]
                            if vals:
                                return round(sum(vals) / len(vals), 1)
                    for entries in temps.values():
                        vals = [t.current for t in entries if t.current and t.current > 0]
                        if vals:
                            return round(sum(vals) / len(vals), 1)
        except Exception:
            pass

        # 2. Windows WMI MSAcpi_ThermalZoneTemperature (only if supported)
        if sys.platform == "win32" and _WMI_AVAILABLE and self._wmi_temp_supported:
            try:
                if _PYTHONCOM_AVAILABLE:
                    pythoncom.CoInitialize()
                c = wmi.WMI(namespace=r"root\wmi")
                zones = c.MSAcpi_ThermalZoneTemperature()
                vals = []
                for z in zones:
                    raw = getattr(z, "CurrentTemperature", None)
                    if raw:
                        celsius = (float(raw) / 10.0) - 273.15
                        if 5.0 <= celsius <= 125.0:
                            vals.append(celsius)
                if vals:
                    return round(max(vals), 1)
                self._wmi_temp_supported = False
            except Exception:
                self._wmi_temp_supported = False

        return None

    def _collect_gpu(self) -> dict[str, Any]:
        if self._nvml_initialized and self._nvml_handle is not None:
            try:
                util = pynvml.nvmlDeviceGetUtilizationRates(self._nvml_handle)
                mem = pynvml.nvmlDeviceGetMemoryInfo(self._nvml_handle)
                temp = None
                try:
                    temp = float(
                        pynvml.nvmlDeviceGetTemperature(
                            self._nvml_handle, pynvml.NVML_TEMPERATURE_GPU
                        )
                    )
                except Exception:
                    temp = None

                power_w = None
                try:
                    power_w = round(pynvml.nvmlDeviceGetPowerUsage(self._nvml_handle) / 1000.0, 1)
                except Exception:
                    power_w = None

                fan_pct = None
                try:
                    fan_pct = float(pynvml.nvmlDeviceGetFanSpeed(self._nvml_handle))
                except Exception:
                    fan_pct = None

                vram_total_mb = round(mem.total / (1024 ** 2), 1)
                vram_used_mb = round(mem.used / (1024 ** 2), 1)
                vram_pct = round((mem.used / mem.total) * 100.0, 1) if mem.total else 0.0

                return {
                    "available": True,
                    "source": "nvml",
                    "vendor": "NVIDIA",
                    "name": self._nvml_name or "NVIDIA GPU",
                    "driver_version": self._nvml_driver or "N/A",
                    "percent": round(float(util.gpu), 1),
                    "memory_controller_percent": round(float(util.memory), 1),
                    "vram_used_mb": vram_used_mb,
                    "vram_total_mb": vram_total_mb,
                    "vram_percent": vram_pct,
                    "temperature": temp,
                    "power_watts": power_w,
                    "fan_percent": fan_pct,
                }
            except Exception:
                # Fall back to WMI info without crashing
                pass

        # Fallback for AMD / Intel / non-NVIDIA systems
        if self._wmi_gpus:
            primary = self._wmi_gpus[0]
            return {
                "available": True,
                "source": primary.get("source", "wmi"),
                "vendor": primary.get("vendor", "Unknown"),
                "name": primary.get("name", "Detected GPU"),
                "driver_version": primary.get("driver_version", "N/A"),
                "percent": None,  # Live utilization requires vendor API/perf counter
                "memory_controller_percent": None,
                "vram_used_mb": None,
                "vram_total_mb": primary.get("vram_total_mb", 0.0) or None,
                "vram_percent": None,
                "temperature": None,
                "power_watts": None,
                "fan_percent": None,
                "note": "NVML yok; WMI fallback ile donanım bilgisi gösteriliyor.",
            }

        return {
            "available": False,
            "source": "none",
            "vendor": "Unknown",
            "name": "GPU algılanamadı",
            "driver_version": "N/A",
            "percent": None,
            "memory_controller_percent": None,
            "vram_used_mb": None,
            "vram_total_mb": None,
            "vram_percent": None,
            "temperature": None,
            "power_watts": None,
            "fan_percent": None,
            "note": "Bu sistemde desteklenen GPU sensörü bulunamadı.",
        }

    def collect(self) -> dict[str, Any]:
        with self._lock:
            now_mono = time.monotonic()
            dt = max(now_mono - self._last_time, 0.1)
            self._last_time = now_mono

            # CPU
            per_core = psutil.cpu_percent(interval=None, percpu=True)
            cpu_pct = round(sum(per_core) / len(per_core), 1) if per_core else round(psutil.cpu_percent(interval=None), 1)
            cpu_freq = None
            try:
                freq = psutil.cpu_freq()
                if freq:
                    cpu_freq = {
                        "current_mhz": round(freq.current, 0),
                        "min_mhz": round(freq.min, 0) if freq.min else None,
                        "max_mhz": round(freq.max, 0) if freq.max else None,
                    }
            except Exception:
                cpu_freq = None

            cpu_temp = self._get_cpu_temperature()

            # RAM
            vm = psutil.virtual_memory()
            swap = None
            try:
                sw = psutil.swap_memory()
                swap = {
                    "used_gb": _bytes_to_gb(sw.used),
                    "total_gb": _bytes_to_gb(sw.total),
                    "percent": round(sw.percent, 1),
                }
            except Exception:
                pass

            # GPU
            gpu_info = self._collect_gpu()

            # Disk I/O rates
            read_mbps = 0.0
            write_mbps = 0.0
            try:
                cur_disk = psutil.disk_io_counters()
                if cur_disk and self._last_disk:
                    read_delta = max(cur_disk.read_bytes - self._last_disk.read_bytes, 0)
                    write_delta = max(cur_disk.write_bytes - self._last_disk.write_bytes, 0)
                    read_mbps = round((read_delta / (1024 ** 2)) / dt, 2)
                    write_mbps = round((write_delta / (1024 ** 2)) / dt, 2)
                self._last_disk = cur_disk
            except Exception:
                pass

            # Disk partitions summary
            partitions = []
            try:
                for p in psutil.disk_partitions(all=False):
                    if "cdrom" in (p.opts or "").lower() or p.fstype == "":
                        continue
                    try:
                        usage = psutil.disk_usage(p.mountpoint)
                        partitions.append(
                            {
                                "device": p.device,
                                "mountpoint": p.mountpoint,
                                "fstype": p.fstype,
                                "used_gb": _bytes_to_gb(usage.used),
                                "total_gb": _bytes_to_gb(usage.total),
                                "free_gb": _bytes_to_gb(usage.free),
                                "percent": round(usage.percent, 1),
                            }
                        )
                    except (PermissionError, OSError):
                        continue
            except Exception:
                pass

            # Network I/O rates
            up_mbps = 0.0
            down_mbps = 0.0
            total_sent_mb = 0.0
            total_recv_mb = 0.0
            try:
                cur_net = psutil.net_io_counters()
                if cur_net:
                    total_sent_mb = _bytes_to_mb(cur_net.bytes_sent)
                    total_recv_mb = _bytes_to_mb(cur_net.bytes_recv)
                    if self._last_net:
                        sent_delta = max(cur_net.bytes_sent - self._last_net.bytes_sent, 0)
                        recv_delta = max(cur_net.bytes_recv - self._last_net.bytes_recv, 0)
                        up_mbps = round((sent_delta / (1024 ** 2)) / dt, 3)
                        down_mbps = round((recv_delta / (1024 ** 2)) / dt, 3)
                    self._last_net = cur_net
            except Exception:
                pass

            # Battery quick status
            battery_info = None
            try:
                batt = psutil.sensors_battery()
                if batt is not None:
                    secs_left = None
                    if batt.secsleft not in (
                        psutil.POWER_TIME_UNLIMITED,
                        psutil.POWER_TIME_UNKNOWN,
                        -1,
                        -2,
                    ):
                        secs_left = int(batt.secsleft)
                    battery_info = {
                        "percent": round(float(batt.percent), 1),
                        "plugged": bool(batt.power_plugged),
                        "secs_left": secs_left,
                    }
            except Exception:
                battery_info = None

            # Top processes snapshot (lightweight)
            process_count = 0
            try:
                process_count = len(psutil.pids())
            except Exception:
                process_count = 0

            snapshot = {
                "timestamp": time.time(),
                "uptime_seconds": int(time.time() - psutil.boot_time()),
                "process_count": process_count,
                "cpu": {
                    "name": self._cpu_name,
                    "percent": cpu_pct,
                    "per_core": [round(float(x), 1) for x in per_core],
                    "cores_physical": psutil.cpu_count(logical=False) or 0,
                    "cores_logical": psutil.cpu_count(logical=True) or 0,
                    "freq": cpu_freq,
                    "temperature": cpu_temp,
                },
                "ram": {
                    "percent": round(float(vm.percent), 1),
                    "used_gb": _bytes_to_gb(vm.used),
                    "available_gb": _bytes_to_gb(vm.available),
                    "total_gb": _bytes_to_gb(vm.total),
                    "swap": swap,
                },
                "gpu": gpu_info,
                "disk": {
                    "read_mbps": read_mbps,
                    "write_mbps": write_mbps,
                    "partitions": partitions,
                },
                "network": {
                    "up_mbps": up_mbps,
                    "down_mbps": down_mbps,
                    "total_sent_mb": total_sent_mb,
                    "total_recv_mb": total_recv_mb,
                },
                "battery": battery_info,
            }
            self._last_snapshot = snapshot
            return snapshot

    def get_system_info(self) -> dict[str, Any]:
        """Static system summary gathered dynamically at runtime."""
        has_battery = False
        try:
            has_battery = psutil.sensors_battery() is not None
        except Exception:
            has_battery = False

        gpus = []
        if self._nvml_initialized:
            gpus.append(
                {
                    "name": self._nvml_name or "NVIDIA GPU",
                    "vendor": "NVIDIA",
                    "driver_version": self._nvml_driver or "N/A",
                    "source": "nvml",
                }
            )
        for g in self._wmi_gpus:
            if not any(existing["name"].lower() == g["name"].lower() for existing in gpus):
                gpus.append(
                    {
                        "name": g.get("name", "GPU"),
                        "vendor": g.get("vendor", "Unknown"),
                        "driver_version": g.get("driver_version", "N/A"),
                        "source": g.get("source", "wmi"),
                    }
                )

        vm = psutil.virtual_memory()
        return {
            "hostname": socket.gethostname(),
            "os": f"{platform.system()} {platform.release()}",
            "os_version": platform.version(),
            "architecture": platform.machine(),
            "device_type": "Laptop" if has_battery else "Desktop",
            "cpu_name": self._cpu_name,
            "cpu_cores_physical": psutil.cpu_count(logical=False) or 0,
            "cpu_cores_logical": psutil.cpu_count(logical=True) or 0,
            "ram_total_gb": _bytes_to_gb(vm.total),
            "gpus": gpus,
            "nvml_active": self._nvml_initialized,
            "python_version": platform.python_version(),
            "boot_time": psutil.boot_time(),
            "username": os.environ.get("USERNAME") or os.environ.get("USER") or "user",
        }

    def get_top_processes(self, limit: int = 5) -> list[dict[str, Any]]:
        """Return top CPU/RAM consuming processes safely without crashing."""
        limit = max(1, min(int(limit), 25))
        entries: list[dict[str, Any]] = []
        active_pids: set[int] = set()

        try:
            for proc in psutil.process_iter(["pid", "name", "memory_info", "memory_percent"]):
                try:
                    pid = int(proc.info.get("pid") or 0)
                    name = (proc.info.get("name") or "").strip()
                    if pid == 0 or not name or name.lower() in ("system idle process", "idle"):
                        continue
                    active_pids.add(pid)

                    cached = self._proc_cache.get(pid)
                    if cached is None:
                        cached = proc
                        self._proc_cache[pid] = cached
                        raw_cpu = cached.cpu_percent(interval=None)
                    else:
                        raw_cpu = cached.cpu_percent(interval=None)

                    cpu_pct = round(min(100.0, float(raw_cpu) / self._cpu_logical), 1)
                    mem_info = proc.info.get("memory_info")
                    mem_mb = round((mem_info.rss / (1024 ** 2)), 1) if mem_info else 0.0
                    mem_pct = round(float(proc.info.get("memory_percent") or 0.0), 1)

                    entries.append(
                        {
                            "pid": pid,
                            "name": name,
                            "cpu_percent": cpu_pct,
                            "memory_mb": mem_mb,
                            "memory_percent": mem_pct,
                        }
                    )
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, OSError):
                    continue
        except Exception:
            return []

        # Clean up dead processes from cache
        for dead_pid in list(self._proc_cache.keys()):
            if dead_pid not in active_pids:
                self._proc_cache.pop(dead_pid, None)

        # Rank primarily by CPU load, with RAM MB as tie-breaker/weight
        entries.sort(key=lambda x: (x["cpu_percent"], x["memory_mb"]), reverse=True)
        return entries[:limit]

    def close(self) -> None:
        if self._nvml_initialized and _PYNVML_AVAILABLE:
            try:
                pynvml.nvmlShutdown()
            except Exception:
                pass
            self._nvml_initialized = False
