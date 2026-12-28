"""Tier 4 deterministic SplitMix64 fuzzing for uneven tapes, crash cutpoints, and 4 MiB guard."""

from __future__ import annotations

import contextlib
from pathlib import Path

import pytest

from hermetic_atom.crash_atom import AtomicTxn, SimulatedCrashError, recover_bundle
from hermetic_atom.rust_bridge import MAX_STDIN_BYTES, bisect_prefix_hashes_bridge


def _splitmix64(state: int) -> tuple[int, int]:
    state = (state + 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF
    z = state
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFFF
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & 0xFFFFFFFFFFFFFFFF
    return state, z ^ (z >> 31)


def test_splitmix64_uneven_and_empty_tape_fuzz() -> None:
    seed = 4913
    for _ in range(50):
        seed, len_a = _splitmix64(seed)
        seed, len_b = _splitmix64(seed)
        na = len_a % 16
        nb = len_b % 16
        fa = [f"f-{i}".encode() for i in range(na)]
        fb = [f"f-{i}".encode() for i in range(nb)]
        if na > 0 and nb > 0:
            seed, flip = _splitmix64(seed)
            if flip % 2 == 0:
                idx = flip % min(na, nb)
                fb[idx] = b"mutated"
        rust_res = bisect_prefix_hashes_bridge(fa, fb, use_rust=True)
        py_res = bisect_prefix_hashes_bridge(fa, fb, use_rust=False)
        assert rust_res["diverged"] == py_res["diverged"]
        assert rust_res["event_index"] == py_res["event_index"]
        assert rust_res["byte_offset"] == py_res["byte_offset"]


def test_splitmix64_double_crash_recovery_fuzz(tmp_path: Path) -> None:
    seed = 342
    for trial in range(12):
        bundle = tmp_path / f"b_{trial}"
        with AtomicTxn(bundle) as txn:
            txn.stage("s.json", b'{"s":0}\n')
        seed, k = _splitmix64(seed)
        txn2 = AtomicTxn(bundle, simulate_cutpoint=int(k % 4))
        txn2.stage("s.json", b'{"s":1}\n')
        with contextlib.suppress(SimulatedCrashError):
            txn2.commit()
        rec1 = recover_bundle(bundle)
        snap1 = (bundle / "s.json").read_bytes()
        rec2 = recover_bundle(bundle)
        snap2 = (bundle / "s.json").read_bytes()
        assert rec1["recovered_state"] in ("S_0", "S_1")
        assert rec2["recovered_state"] == "S_0"
        assert snap1 == snap2
        assert snap1 in (b'{"s":0}\n', b'{"s":1}\n')


def test_payload_over_4mib_rejected() -> None:
    oversized = b"A" * (MAX_STDIN_BYTES + 1024)
    with pytest.raises(ValueError, match="4194304"):
        bisect_prefix_hashes_bridge([oversized], [oversized], use_rust=True)
