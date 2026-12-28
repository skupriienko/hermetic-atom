"""Tier 2 integration tests for CLI, unified seal-and-verify, MCP self-test, and Rust parity."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from hermetic_atom.cli import main as cli_main
from hermetic_atom.mcp_server import run_self_test
from hermetic_atom.pipeline import doctor, seal_and_verify
from hermetic_atom.rust_bridge import MAX_WIRE_CHARS


def test_seal_and_verify_rust_vs_no_rust_parity(tmp_path: Path) -> None:
    script = tmp_path / "det_job.py"
    script.write_text(
        "import os\nprint(f'epoch={os.environ.get(\"SOURCE_DATE_EPOCH\")}')\n",
        encoding="utf-8",
    )
    out_rust = tmp_path / "out_rust"
    out_py = tmp_path / "out_py"
    res_rust = seal_and_verify([sys.executable, str(script)], out_rust, runs=2, use_rust=True)
    res_py = seal_and_verify([sys.executable, str(script)], out_py, runs=2, use_rust=False)

    assert res_rust["verdict"] == "WHITE"
    assert res_py["verdict"] == "WHITE"
    assert res_rust["replay"]["merkle_root"] == res_py["replay"]["merkle_root"]
    assert (out_rust / "certificate.json").is_file()
    assert (out_rust / "event_tape.jsonl").is_file()


def test_cli_doctor_and_seal_and_verify_json(
    tmp_path: Path,
    capsys: object,
) -> None:
    assert cli_main(["doctor", "--json"]) == 0
    script = tmp_path / "job.py"
    script.write_text("print('deterministic-output')\n", encoding="utf-8")
    out_dir = tmp_path / "sealed"
    rc = cli_main(
        [
            "seal-and-verify",
            "--out",
            str(out_dir),
            "--json",
            "--no-rust",
            "--",
            sys.executable,
            str(script),
        ]
    )
    assert rc == 0


def test_mcp_self_test_and_wire_ceiling() -> None:
    assert run_self_test() == 0
    doc_json = json.dumps(doctor(use_rust=True))
    assert len(doc_json) <= MAX_WIRE_CHARS


def test_mcp_stdio_roundtrip() -> None:
    req = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}) + "\n"
    proc = subprocess.run(
        [sys.executable, "-m", "hermetic_atom.mcp_server"],
        input=req.encode("utf-8"),
        capture_output=True,
        shell=False,
        timeout=10.0,
        check=False,
    )
    assert proc.returncode == 0
    resp = json.loads(proc.stdout.decode("utf-8").strip())
    assert resp["result"]["serverInfo"]["name"] == "hermetic-atom"
