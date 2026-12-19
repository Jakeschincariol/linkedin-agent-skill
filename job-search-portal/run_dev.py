#!/usr/bin/env python3
"""Bootstrap the local environment and run the FastAPI + Vite development servers."""

import hashlib
import os
import shutil
import subprocess
import sys
import time
import venv
from pathlib import Path


ROOT = Path(__file__).resolve().parent
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
VENV = BACKEND / ".venv"
REQUIREMENTS = BACKEND / "requirements.txt"


def load_local_env() -> None:
    env_file = ROOT / ".env"
    if not env_file.is_file():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        value = value.strip().strip("\"'")
        os.environ.setdefault(key.strip(), value)
    for key in ("JOB_PORTAL_DATA_DIR", "JOB_PORTAL_DATABASE"):
        value = os.environ.get(key)
        if value and not Path(value).is_absolute():
            os.environ[key] = str((ROOT / value).resolve())


def python_executable() -> Path:
    if os.name == "nt":
        return VENV / "Scripts" / "python.exe"
    return VENV / "bin" / "python"


def bootstrap_python() -> Path:
    executable = python_executable()
    if not executable.is_file():
        venv.EnvBuilder(with_pip=True).create(VENV)
    digest = hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()
    marker = VENV / ".requirements-hash"
    if not marker.is_file() or marker.read_text(encoding="ascii") != digest:
        subprocess.run(
            [str(executable), "-m", "pip", "install", "-r", str(REQUIREMENTS)],
            cwd=ROOT,
            check=True,
        )
        marker.write_text(digest, encoding="ascii")
    return executable


def install_frontend() -> None:
    if os.name == "nt":
        command = [os.environ.get("COMSPEC", "cmd.exe"), "/c", "npm install"]
        subprocess.run(command, cwd=FRONTEND, check=True)
    else:
        subprocess.run(["npm", "install"], cwd=FRONTEND, check=True)


def stop_process(process: subprocess.Popen) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def main() -> int:
    if sys.version_info < (3, 11):
        raise SystemExit("Python 3.11 or newer is required.")
    if not shutil.which("node") or not shutil.which("npm"):
        raise SystemExit("Node.js 18+ and npm are required. Install Node.js, then run this command again.")
    load_local_env()
    Path(os.environ.get("JOB_PORTAL_DATA_DIR", ROOT / "data")).mkdir(parents=True, exist_ok=True)
    backend_python = bootstrap_python()
    if not (FRONTEND / "node_modules").is_dir():
        install_frontend()
    backend = subprocess.Popen(
        [
            str(backend_python),
            "-m",
            "uvicorn",
            "app.main:app",
            "--app-dir",
            str(BACKEND),
            "--host",
            "127.0.0.1",
            "--port",
            "8000",
        ],
        cwd=ROOT,
    )
    node = shutil.which("node")
    vite = FRONTEND / "node_modules" / "vite" / "bin" / "vite.js"
    frontend = subprocess.Popen(
        [node, str(vite), "--host", "127.0.0.1", "--port", "5173", "--strictPort"],
        cwd=FRONTEND,
    )
    print("\nJob Search Portal is starting.")
    print("  UI:      http://127.0.0.1:5173")
    print("  API:     http://127.0.0.1:8000/docs")
    print("  Data:    " + os.environ.get("JOB_PORTAL_DATA_DIR", str(ROOT / "data")))
    print("Press Ctrl+C to stop both local servers.\n")
    try:
        while backend.poll() is None and frontend.poll() is None:
            time.sleep(0.5)
        return backend.returncode or frontend.returncode or 0
    except KeyboardInterrupt:
        return 0
    finally:
        stop_process(frontend)
        stop_process(backend)


if __name__ == "__main__":
    raise SystemExit(main())
