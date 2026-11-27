"""Cross-language contracts used by both independent distributions."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from egra_core.requirements import RULES


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="Node.js is unavailable")


def node(*args):
    return subprocess.run([NODE, *args], cwd=ROOT, env={**os.environ, "EGRA_TEST_PYTHON": sys.executable},
                          capture_output=True, text=True,
                          encoding="utf-8", check=True).stdout


def test_view_contract():
    node("--test", "tests/test_view_contract.cjs")


def test_frontend_validates_the_same_rules_as_the_solver():
    specs = json.loads(node("-e", "console.log(JSON.stringify(require('./frontend/run-adapter.js').specs))"))
    assert [(s["backendId"], s["id"], s["key"], s["delta"], s["rule"]) for s in specs] == [
        (r.requirement_id, r.module, r.parameter, r.delta, r.rule_id) for r in RULES
    ]


def test_model_download_and_viewer_use_the_same_distribution_asset():
    profile = json.loads(node("--input-type=module", "-e",
                              "import {braceProfile} from './frontend/brace-profile.mjs';"
                              "console.log(JSON.stringify(braceProfile));"))
    asset = ROOT / "frontend" / profile["url"]
    assert asset.suffix == ".glb"
    if not asset.is_file():
        assert profile.get("optional") is True
        assert (ROOT / "scripts/generate_synthetic_brace.py").is_file()
    viewer = (ROOT / "frontend/requirement-3d.mjs").read_text(encoding="utf-8")
    assert "loadBrace(braceProfile.url)" in viewer and "model-download" in viewer
