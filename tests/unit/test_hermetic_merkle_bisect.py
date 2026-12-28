"""Tier 1 unit tests for hermetic_bisect (envelope, Merkle chain, O(log N) bisect, ablation)."""

from __future__ import annotations

import math
import sys
from pathlib import Path

from hermetic_atom.hermetic_bisect import (
    COORDINATES,
    HermeticEnvelope,
    ablate_ambient,
    bisect_tapes,
    verify_replay,
)
from hermetic_atom.rust_bridge import build_merkle_tape_bridge


def test_seven_coordinate_envelope_defaults() -> None:
    assert len(COORDINATES) == 7
    env = HermeticEnvelope()
    mapped = env.to_env_dict({}, Path("/tmp/work"))
    assert mapped["SOURCE_DATE_EPOCH"] == "1700000000"
    assert mapped["PYTHONHASHSEED"] == "0"
    assert mapped["LC_ALL"] == "C"
    assert mapped["TZ"] == "UTC"
    assert mapped["PYTHONDONTWRITEBYTECODE"] == "1"


def test_merkle_tape_rust_python_parity() -> None:
    frames = [b"frame-0", b"frame-1", b"frame-2", b"frame-3"]
    h_rust, r_rust, eng_r = build_merkle_tape_bridge(frames, use_rust=True)
    h_py, r_py, eng_p = build_merkle_tape_bridge(frames, use_rust=False)
    assert eng_r == "rust"
    assert eng_p == "python"
    assert h_rust == h_py
    assert r_rust == r_py


def test_bisect_logn_probes_and_first_byte() -> None:
    n = 128
    a = [f"event-{i:04d}-payload".encode() for i in range(n)]
    b = list(a)
    b[73] = b"event-0073-paylOad"
    res = bisect_tapes(a, b, use_rust=True)
    assert res["verdict"] == "BLACK"
    assert res["event_index"] == 73
    assert res["byte_offset"] == 15
    assert res["probes"] <= math.ceil(math.log2(n)) + 1


def test_verify_replay_white_and_ablate_clock_leak(tmp_path: Path) -> None:
    script = tmp_path / "clock_reader.py"
    script.write_text(
        "import os\nprint(os.environ.get('SOURCE_DATE_EPOCH', 'none'))\n",
        encoding="utf-8",
    )
    verdict = verify_replay([sys.executable, str(script)], runs=2)
    assert verdict["verdict"] == "WHITE"

    abl = ablate_ambient([sys.executable, str(script)])
    assert abl["attributed_coordinate"] == "clock"
    assert abl["sensitive_coordinates"] == ["clock"]
