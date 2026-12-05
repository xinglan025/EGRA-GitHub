"""A healthy service on the requested port must belong to the requested edition."""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shutil
import site
import socket
import subprocess
import sys
from threading import Thread
import time
from urllib.request import urlopen
import venv

import pytest


ROOT = Path(__file__).resolve().parents[1]
POWERSHELL = shutil.which("pwsh")


@pytest.mark.skipif(not POWERSHELL, reason="PowerShell 7 is unavailable")
@pytest.mark.parametrize(("same_edition", "running_mode", "running_model", "requested_mode", "requested_model", "reuse"), [
    (True, "offline", None, "offline", "", True),
    (False, "offline", None, "offline", "", False),
    (True, "offline", None, "deepseek", "", False),
    (True, "deepseek", "deepseek-v4-pro", "offline", "", False),
    (True, "deepseek", "deepseek-v4-pro", "deepseek", "", True),
    (True, "deepseek", "custom-a", "deepseek", "custom-b", False),
    (True, "glm", "glm-5.3", "glm", "", True),
    (True, "deepseek", "glm-5.3", "glm", "", False),
    (True, "codex-cli", "custom-a", "codex-cli", "custom-a", True),
    (True, None, None, "offline", "", False),
])
def test_launcher_checks_the_edition_and_agent_before_reusing_a_port(
        same_edition, running_mode, running_model, requested_mode, requested_model, reuse):
    local = (ROOT / "frontend/assets/models/knee-brace-cad.glb").is_file()
    edition = "local-cad" if local == same_edition else "public-synthetic"

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            payload = json.dumps({"application": "egra-demo", "status": "ok", "version": "1.0.0",
                                  "distribution": edition, "agent_mode": running_mode,
                                  "agent_model": running_model}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            launcher = ROOT / ("启动演示.ps1" if local else "start.ps1")
            entries = [[POWERSHELL, "-NoProfile", "-File", str(launcher)]]
            if local and os.name == "nt":
                entries.append([os.environ["ComSpec"], "/d", "/c", str(ROOT / "启动演示.cmd")])
            for entry in entries:
                env = dict(os.environ, EGRA_AGENT_MODE=requested_mode, EGRA_AGENT_MODEL=requested_model)
                result = subprocess.run([*entry, "-Check", "-Port", str(server.server_port)],
                                        capture_output=True, timeout=20, env=env)
                assert (result.returncode == 0) == reuse, result.stderr
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.skipif(os.name != "nt" or not POWERSHELL or sys.version_info[:2] != (3, 12),
                    reason="The Windows launcher requires PowerShell 7 and Python 3.12")
def test_captured_start_returns_while_service_is_healthy_and_stop_releases_tree(tmp_path):
    # A fresh venv owns the real Windows launcher executable. Its read-only import
    # path reuses the installed dependencies without a network installation.
    private_env = tmp_path / ".venv"
    venv.EnvBuilder(with_pip=False).create(private_env)
    (private_env / "Lib/site-packages/demo-test.pth").write_text(
        f"import sys; sys.path.extend({ascii(site.getsitepackages())})\n", encoding="ascii")
    lock = ROOT / "requirements-lock.txt"
    shutil.copy2(lock, tmp_path)
    (private_env / "egra-dependencies.sha256").write_text(sha256(lock.read_bytes()).hexdigest(), encoding="ascii")
    for script in ("start.ps1", "stop.ps1"):
        shutil.copy2(ROOT / script, tmp_path)
    shutil.copytree(ROOT / "backend", tmp_path / "backend", ignore=shutil.ignore_patterns("__pycache__"))
    if (ROOT / "datasets/manifest.json").is_file():
        shutil.copytree(ROOT / "datasets", tmp_path / "datasets")
    models = tmp_path / "frontend/assets/models"
    models.mkdir(parents=True)
    local = ROOT / "frontend/assets/models/knee-brace-cad.glb"
    model = local if local.is_file() else local.with_name("knee-brace-synthetic.glb")
    if model.is_file():
        shutil.copy2(model, models)
    generator = ROOT / "scripts/generate_synthetic_brace.py"
    if generator.is_file():
        (tmp_path / "scripts").mkdir()
        shutil.copy2(generator, tmp_path / "scripts")
    edition = "local-cad" if model == local else "public-synthetic"
    database = tmp_path / "isolated.sqlite3"
    env = dict(os.environ, EGRA_DB_PATH=str(database), EGRA_DATA_ROOT=str(tmp_path / "datasets"))
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    prefix = [POWERSHELL, "-NoProfile", "-File"]
    start = [*prefix, str(tmp_path / "start.ps1"), "-NoBrowser", "-Port", str(port)]
    stop = [*prefix, str(tmp_path / "stop.ps1"), "-Port", str(port)]
    pid_file = tmp_path / f"server-{port}.pid"
    with ThreadPoolExecutor(1) as launch:
        result = launch.submit(subprocess.run, start, capture_output=True, timeout=60, env=env)
        try:
            # The caller must receive stdout EOF even while the worker stays alive.
            deadline = time.monotonic() + 45
            while not pid_file.exists() and not result.done() and time.monotonic() < deadline:
                time.sleep(0.1)
            returned = result.result(timeout=8)
            assert returned.returncode == 0, returned.stderr
            assert f"Started EGRA {edition}".encode() in returned.stdout
            with urlopen(f"http://127.0.0.1:{port}/api/health", timeout=3) as response:
                assert json.load(response)["distribution"] == edition
            assert database.is_file()
            pid = int(pid_file.read_text(encoding="ascii"))
            children = subprocess.check_output(
                [POWERSHELL, "-NoProfile", "-Command",
                 f'(Get-CimInstance Win32_Process -Filter "ParentProcessId={pid}").ProcessId'],
                timeout=15, text=True).split()
            tracked = [pid, *(int(value) for value in children)]
        finally:
            subprocess.run(stop, check=True, capture_output=True, timeout=20, env=env)
    ids = ",".join(map(str, tracked))
    remaining = subprocess.check_output(
        [POWERSHELL, "-NoProfile", "-Command",
         f"(Get-Process -Id {ids} -ErrorAction SilentlyContinue).Id; exit 0"], timeout=10).strip()
    assert not remaining
    with socket.socket() as probe:
        probe.settimeout(1)
        assert probe.connect_ex(("127.0.0.1", port)) != 0
