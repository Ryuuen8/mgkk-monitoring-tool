"""Start the standalone MGKK Monitoring server and open a browser window.

This file lives in the root of a portable bundle:

    MGKK-Monitor/
      python/     embedded CPython + installed dependencies
      server/     backend application package ("app")
      web/        built frontend (index.html + assets)
      profiles/   device profiles
      data/       SQLite database, logs, Prometheus data (created on first run)
      launcher.py

Nothing leaves the machine: the server binds 127.0.0.1 only. uvicorn runs inside
this process, so closing the console window stops the server cleanly.
"""

from __future__ import annotations

import logging
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parent
SERVER = ROOT / "server"
WEB = ROOT / "web"
PROFILES = ROOT / "profiles"
DATA = ROOT / "data"
LAUNCHER_LOG = DATA / "launcher.log"
SERVER_LOG = DATA / "server.log"
PORT_FILE = DATA / "port.txt"
HOST = "127.0.0.1"
START_TIMEOUT_SECONDS = 90
PROMETHEUS_TIMEOUT_SECONDS = 20
PORT_ATTEMPTS = 3


def log(message: str) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    with LAUNCHER_LOG.open("a", encoding="utf-8") as handle:
        handle.write(f"{stamp} {message}\n")


def fatal(message: str) -> None:
    log(f"ERROR {message}")
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, message, "MGKK Monitor", 0x10)
    except Exception:  # noqa: BLE001 - a console build has no message box
        pass
    print(message, file=sys.stderr)
    raise SystemExit(1)


def configure_logging() -> None:
    """Show backend logs in the console and keep a copy next to the database."""
    DATA.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    try:
        handlers.append(logging.FileHandler(SERVER_LOG, encoding="utf-8"))
    except OSError:
        pass
    for handler in handlers:
        handler.setFormatter(formatter)
    logging.basicConfig(level=logging.INFO, handlers=handlers, force=True)


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((HOST, 0))
        return int(sock.getsockname()[1])


def healthy(port: int) -> bool:
    return _http_ok(f"http://{HOST}:{port}/health", timeout=1)


def _http_ok(url: str, timeout: float) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return 200 <= int(getattr(response, "status", 0)) < 300
    except (urllib.error.URLError, OSError, ValueError):
        return False


def running_port() -> int | None:
    """Return the port of an already running instance, if there is one."""
    try:
        port = int(PORT_FILE.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    return port if healthy(port) else None


def start_api(port: int) -> tuple[uvicorn.Server, threading.Thread]:
    if str(SERVER) not in sys.path:
        sys.path.insert(0, str(SERVER))
    config = uvicorn.Config(
        "app.main:app",
        host=HOST,
        port=port,
        log_config=None,
        access_log=False,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="mgkk-api", daemon=True)
    thread.start()
    return server, thread


def wait_until_ready(
    server: uvicorn.Server, thread: threading.Thread, port: int
) -> str:
    """Wait for the API; report whether it is ready, died, or timed out."""
    deadline = time.monotonic() + START_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if server.started and healthy(port):
            return "ready"
        if not thread.is_alive():
            return "died"
        time.sleep(0.25)
    return "timeout"


def start_prometheus(api_port: int) -> subprocess.Popen[bytes] | None:
    """Start the bundled Prometheus sidecar, when present and healthy."""
    exe = ROOT / "prometheus" / "prometheus.exe"
    if not exe.is_file():
        return None

    port = free_port()
    storage = DATA / "prometheus"
    storage.mkdir(parents=True, exist_ok=True)
    config = DATA / "prometheus.yml"
    config.write_text(
        "global:\n"
        "  scrape_interval: 15s\n"
        "  evaluation_interval: 15s\n"
        "\n"
        "scrape_configs:\n"
        "  - job_name: mgkk\n"
        "    static_configs:\n"
        f"      - targets: ['{HOST}:{api_port}']\n",
        encoding="utf-8",
    )
    log(f"starting prometheus on {HOST}:{port}")
    process = subprocess.Popen(
        [
            str(exe),
            f"--config.file={config}",
            f"--storage.tsdb.path={storage}",
            f"--web.listen-address={HOST}:{port}",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        cwd=str(ROOT / "prometheus"),
    )

    deadline = time.monotonic() + PROMETHEUS_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if _http_ok(f"http://{HOST}:{port}/-/ready", timeout=1):
            os.environ["PROMETHEUS_URL"] = f"http://{HOST}:{port}"
            log("prometheus ready")
            return process
        if process.poll() is not None:
            break
        time.sleep(0.3)

    log("prometheus did not become ready; metric history stays empty")
    process.terminate()
    return None


def main() -> int:
    DATA.mkdir(parents=True, exist_ok=True)
    configure_logging()

    existing = running_port()
    if existing is not None:
        log(f"instance already running on {existing}; opening browser")
        print(f"MGKK Monitor is already running on http://{HOST}:{existing}/")
        webbrowser.open(f"http://{HOST}:{existing}/")
        return 0

    for path, label in (
        (SERVER / "app" / "main.py", "Backend"),
        (WEB / "index.html", "Frontend"),
    ):
        if not path.is_file():
            fatal(f"{label} is missing from this bundle:\n{path}")

    os.environ.update(
        {
            "APP_MODE": "standalone",
            "MGKK_DATA_DIR": str(DATA),
            "WEB_DIST": str(WEB),
            "PROFILES_DIR": str(PROFILES),
            "PYTHONPATH": str(SERVER),
            "PYTHONUTF8": "1",
        }
    )
    os.environ.setdefault("SYSLOG_HOST", "0.0.0.0")
    os.environ.setdefault("SYSLOG_PORT", os.getenv("MGKK_SYSLOG_PORT", "5514"))
    os.environ.setdefault("SYSLOG_MIN_SEVERITY", "7")
    os.environ.setdefault("TRAP_HOST", "0.0.0.0")
    os.environ.setdefault("TRAP_PORT", os.getenv("MGKK_TRAP_PORT", "162"))
    os.environ.setdefault(
        "TRAP_SNMP_COMMUNITY",
        os.getenv("MGKK_TRAP_COMMUNITY", "MGKK-LAB-TRAP"),
    )
    os.environ.setdefault("LOG_LEVEL", "INFO")
    # Let the launcher decide whether Prometheus is available.
    os.environ.pop("PROMETHEUS_URL", None)

    server: uvicorn.Server | None = None
    thread: threading.Thread | None = None
    port = 0
    for attempt in range(1, PORT_ATTEMPTS + 1):
        port = free_port()
        log(f"starting server on {HOST}:{port} (attempt {attempt})")
        server, thread = start_api(port)
        outcome = wait_until_ready(server, thread, port)
        if outcome == "ready":
            break
        server.should_exit = True
        thread.join(10)
        server = None
        thread = None
        if outcome == "timeout":
            fatal(f"The server did not start within {START_TIMEOUT_SECONDS}s.\n{SERVER_LOG}")
        log(f"server could not bind {HOST}:{port}; trying another port")
    if server is None or thread is None:
        fatal(f"The server could not start on any port.\n{SERVER_LOG}")

    PORT_FILE.write_text(str(port), encoding="utf-8")
    prometheus = start_prometheus(port)

    print(f"MGKK Monitor is running on http://{HOST}:{port}/")
    print("Close this window to stop the server.")
    log("server ready; opening browser")
    webbrowser.open(f"http://{HOST}:{port}/")

    try:
        while thread.is_alive():
            thread.join(0.5)
    except KeyboardInterrupt:
        print("Stopping MGKK Monitor...")
    finally:
        server.should_exit = True
        thread.join(15)
        PORT_FILE.unlink(missing_ok=True)
        if prometheus is not None:
            prometheus.terminate()
            try:
                prometheus.wait(10)
            except subprocess.TimeoutExpired:
                prometheus.kill()
        log("server stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
