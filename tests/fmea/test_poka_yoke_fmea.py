"""Tier 5 FMEA Poka-Yoke tests covering FM-344-01..04 and FMEA-342-01..04."""

from __future__ import annotations

import errno
import json
import os
import sys
from pathlib import Path

import pytest

from hermetic_atom.crash_atom import (
    AtomicTxn,
    SimulatedCrashError,
    lint_durable_source,
    recover_bundle,
)
from hermetic_atom.hermetic_bisect import bisect_tapes, verify_replay
from hermetic_atom.rust_bridge import MAX_WIRE_CHARS


def test_uneven_tape_prefix_match_returns_eof_extra_event_witness() -> None:
    """FM-344-01: Prefix-matching uneven tapes report explicit EOF/EXTRA_EVENT."""
    short = [b"ev0", b"ev1"]
    long = [b"ev0", b"ev1", b"ev2"]
    res_eof = bisect_tapes(short, long, use_rust=True)
    assert res_eof["verdict"] == "BLACK"
    assert res_eof["event_index"] == 2
    assert res_eof["byte_offset"] == 0
    assert res_eof["reason"] == "EOF"

    res_extra = bisect_tapes(long, short, use_rust=True)
    assert res_extra["verdict"] == "BLACK"
    assert res_extra["event_index"] == 2
    assert res_extra["byte_offset"] == 0
    assert res_extra["reason"] == "EXTRA_EVENT"


def test_isolated_replay_workspaces_prevent_pycache_contamination(tmp_path: Path) -> None:
    """FM-344-02: Primary and replay runs execute in fresh isolated workspaces."""
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "helper_mod.py").write_text("VALUE = 'hermetic'\n", encoding="utf-8")
    (ws / "main.py").write_text(
        "import helper_mod\nprint(helper_mod.VALUE)\n",
        encoding="utf-8",
    )
    res = verify_replay([sys.executable, "main.py"], runs=2, workspace_source=ws)
    assert res["verdict"] == "WHITE"
    assert not (ws / "__pycache__").exists()


def test_large_diverging_frame_stays_under_8000_char_wire_ceiling() -> None:
    """FM-344-03: Large diverging frame witness stays strictly <= 8,000 chars."""
    big_a = b"X" * 100_000
    big_b = b"X" * 50_000 + b"Y" + b"X" * 49_999
    res = bisect_tapes([big_a], [big_b], use_rust=True)
    assert res["verdict"] == "BLACK"
    assert res["byte_offset"] == 50_000
    assert len(json.dumps(res)) <= MAX_WIRE_CHARS


def test_length_delimited_merkle_blocks_concat_boundary_collision() -> None:
    """FM-344-04: Length-delimited Merkle nodes prevent ['ab','c'] vs ['a','bc'] collision."""
    res = bisect_tapes([b"ab", b"c"], [b"a", b"bc"], use_rust=True)
    assert res["verdict"] == "BLACK"
    assert res["event_index"] == 0
    assert res["byte_offset"] == 1


def test_cross_device_mount_fails_closed_before_replace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FMEA-342-01 [MEDIUM (M)]: Cross-device temp/target mount fails closed with EXDEV."""
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "state.json").write_bytes(b'{"s":0}\n')
    other_tmp = tmp_path / "other_mount"
    other_tmp.mkdir()

    real_stat = os.stat

    class FakeStat:
        def __init__(self, st_dev: int, st_mode: int) -> None:
            self.st_dev = st_dev
            self.st_mode = st_mode

    def fake_stat(path: object, *args: object, **kwargs: object) -> object:
        actual = real_stat(str(path))
        if Path(str(path)) == other_tmp:
            return FakeStat(999999, actual.st_mode)
        return actual

    monkeypatch.setattr(os, "stat", fake_stat)
    txn = AtomicTxn(bundle, temp_dir=other_tmp)
    txn.stage("state.json", b'{"s":1}\n')
    with pytest.raises(OSError) as exc_info:
        txn.commit()
    assert exc_info.value.errno == errno.EXDEV
    assert (bundle / "state.json").read_bytes() == b'{"s":0}\n'


def test_multifile_crash_between_renames_recovers_to_exact_s1(tmp_path: Path) -> None:
    """FMEA-342-02: Crash between multi-file renames recovers deterministically to exact S_1."""
    bundle = tmp_path / "bundle"
    with AtomicTxn(bundle) as txn:
        txn.stage("a.json", b'{"v":0}\n')
        txn.stage("b.json", b'{"v":0}\n')

    # Commit cutpoint for 2 files is k=3; k=4 aborts after renaming a.json, before b.json
    txn2 = AtomicTxn(bundle, simulate_cutpoint=4)
    txn2.stage("a.json", b'{"v":1}\n')
    txn2.stage("b.json", b'{"v":1}\n')
    with pytest.raises(SimulatedCrashError):
        txn2.commit()

    rec = recover_bundle(bundle)
    assert rec["recovered_state"] == "S_1"
    assert (bundle / "a.json").read_bytes() == b'{"v":1}\n'
    assert (bundle / "b.json").read_bytes() == b'{"v":1}\n'


def test_enospc_mid_write_preserves_intact_s0_and_cleans_temp(tmp_path: Path) -> None:
    """FMEA-342-03 [MEDIUM (M)]: ENOSPC mid-write preserves S_0 intact and unlinks temp."""
    bundle = tmp_path / "bundle"
    with AtomicTxn(bundle) as txn:
        txn.stage("state.json", b'{"s":0}\n')

    txn2 = AtomicTxn(bundle, simulate_enospc=True)
    txn2.stage("state.json", b'{"s":1,"payload":"longer"}\n')
    with pytest.raises(OSError) as exc_info:
        txn2.commit()
    assert exc_info.value.errno == errno.ENOSPC
    assert (bundle / "state.json").read_bytes() == b'{"s":0}\n'
    leftover_temps = [p for p in bundle.iterdir() if p.name.startswith(".atomic_")]
    assert leftover_temps == []


def test_ast_detects_keyword_mode_w_and_ignores_ephemeral_tmp() -> None:
    """FMEA-342-04: AST detects open(p, mode='w') and ignores ephemeral /tmp paths."""
    src = (
        "open('config.json', mode='w').write('x')\n"
        "open('/tmp/ephemeral.log', mode='w').write('ok')\n"
    )
    violations = lint_durable_source(src, filename="check.py")
    assert len(violations) == 1
    assert violations[0].lineno == 1
    assert violations[0].code == "BARE_OPEN_WRITE"
