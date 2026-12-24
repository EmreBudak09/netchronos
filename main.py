"""NetChronos desktop entry point.

Starts the FastAPI backend in a background thread and opens a native
pywebview window styled for the OMEN Gaming Hub dark aesthetic.
Supports `--headless` flag to run only the web server in a browser.
"""

from __future__ import annotations

import argparse
import socket
import threading
import time
import urllib.request

import uvicorn

from backend.api import app


def _find_free_port(preferred: int = 8765) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", preferred))
            return preferred
        except OSError:
            s.bind(("127.0.0.1", 0))
            return int(s.getsockname()[1])


def _wait_for_server(url: str, timeout: float = 15.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.5) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.2)
    return False


def _run_server(host: str, port: int) -> None:
    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        log_level="warning",
        access_log=False,
    )
    server = uvicorn.Server(config)
    server.run()


def main() -> None:
    parser = argparse.ArgumentParser(description="NetChronos System Suite")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address")
    parser.add_argument("--port", type=int, default=8765, help="Preferred port")
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Run FastAPI server only (open in browser instead of pywebview)",
    )
    args = parser.parse_args()

    port = _find_free_port(args.port)
    base_url = f"http://{args.host}:{port}"

    if args.headless:
        print(f"[NetChronos] Sunucu başlatılıyor: {base_url}")
        _run_server(args.host, port)
        return

    server_thread = threading.Thread(
        target=_run_server,
        args=(args.host, port),
        daemon=True,
        name="netchronos-fastapi",
    )
    server_thread.start()

    if not _wait_for_server(f"{base_url}/api/health", timeout=15.0):
        print("[NetChronos] HATA: Arka plan API sunucusu başlatılamadı.")
        return

    try:
        import webview  # type: ignore

        webview.create_window(
            title="NetChronos // System Command Suite",
            url=base_url,
            width=1280,
            height=800,
            min_size=(1024, 660),
            background_color="#0d0f14",
        )
        webview.start(debug=False)
    except Exception as exc:
        print(f"[NetChronos] pywebview başlatılamadı ({exc}). Sunucu şu adreste çalışıyor: {base_url}")
        try:
            while server_thread.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
