"""Unified GREEN <-> BLUE hermetic replay and crash-only atomic persistence pipeline."""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from hermetic_atom.crash_atom import AtomicTxn, recover_bundle
from hermetic_atom.hermetic_bisect import HermeticEnvelope, run_in_envelope, verify_replay
from hermetic_atom.rust_bridge import (
    MAX_STDIN_BYTES,
    MAX_WIRE_CHARS,
    _call_rust_worker,
    find_rust_worker,
)


def seal_and_verify(
    cmd: Sequence[str],
    out_dir: Path,
    *,
    runs: int = 2,
    envelope: HermeticEnvelope | None = None,
    workspace_source: Path | None = None,
    timeout: float = 30.0,
    use_rust: bool = True,
) -> dict[str, Any]:
    """Run command in 7-coord hermetic envelope, bisect divergence, and seal via AtomicTxn."""
    env = envelope or HermeticEnvelope()
    replay = verify_replay(
        cmd,
        runs=runs,
        envelope=env,
        workspace_source=workspace_source,
        timeout=timeout,
        use_rust=use_rust,
    )
    primary = run_in_envelope(
        cmd,
        env,
        workspace_source=workspace_source,
        timeout=timeout,
        use_rust=use_rust,
    )
    tape_lines = [
        json.dumps({"hex": frame.hex()}, separators=(",", ":"))
        for frame in primary["frames"]
    ]
    tape_payload = ("\n".join(tape_lines) + ("\n" if tape_lines else "")).encode("utf-8")
    cert_payload = json.dumps(replay, indent=2, sort_keys=True).encode("utf-8")

    with AtomicTxn(out_dir, use_rust=use_rust) as txn:
        txn.stage("certificate.json", cert_payload)
        txn.stage("event_tape.jsonl", tape_payload)
    recovery = recover_bundle(out_dir, use_rust=use_rust)
    return {
        "ok": True,
        "verdict": replay["verdict"],
        "out_dir": str(out_dir),
        "replay": replay,
        "recovery": recovery,
    }


def doctor(*, use_rust: bool = True) -> dict[str, Any]:
    """Report runtime health, Rust worker status, and bounded guardrails."""
    worker_path = find_rust_worker()
    rust_ok = False
    if use_rust and worker_path is not None:
        ping = _call_rust_worker({"cmd": "ping"})
        rust_ok = bool(ping and ping.get("ok"))
    return {
        "ok": True,
        "package": "hermetic-atom",
        "version": "0.1.0",
        "python_version": sys.version.split()[0],
        "rust_worker_found": worker_path is not None,
        "rust_worker_healthy": rust_ok,
        "fallback_available": True,
        "max_stdin_bytes": MAX_STDIN_BYTES,
        "max_wire_chars": MAX_WIRE_CHARS,
    }
