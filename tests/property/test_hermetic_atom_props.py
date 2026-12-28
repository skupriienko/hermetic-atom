"""Tier 3 property-based tests using Hypothesis for Rust vs Python parity and idempotence."""

from __future__ import annotations

import tempfile
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from hermetic_atom.crash_atom import AtomicTxn, recover_bundle
from hermetic_atom.rust_bridge import bisect_prefix_hashes_bridge


@given(
    frames_a=st.lists(st.binary(min_size=0, max_size=32), min_size=0, max_size=12),
    frames_b=st.lists(st.binary(min_size=0, max_size=32), min_size=0, max_size=12),
)
@settings(max_examples=120, deadline=None)
def test_prop_bisect_rust_python_exact_parity(
    frames_a: list[bytes],
    frames_b: list[bytes],
) -> None:
    res_rust = bisect_prefix_hashes_bridge(frames_a, frames_b, use_rust=True)
    res_py = bisect_prefix_hashes_bridge(frames_a, frames_b, use_rust=False)
    assert res_rust["diverged"] == res_py["diverged"]
    assert res_rust["event_index"] == res_py["event_index"]
    assert res_rust["byte_offset"] == res_py["byte_offset"]
    assert res_rust["reason"] == res_py["reason"]
    assert res_rust["root_a"] == res_py["root_a"]
    assert res_rust["root_b"] == res_py["root_b"]


@given(
    payload=st.binary(min_size=1, max_size=256),
    name=st.sampled_from(["a.json", "b.toml", "c.yaml"]),
)
@settings(max_examples=40, deadline=None)
def test_prop_recover_idempotent(payload: bytes, name: str) -> None:
    with tempfile.TemporaryDirectory(prefix="prop_rec_") as tmp:
        bundle = Path(tmp) / "bundle"
        with AtomicTxn(bundle) as txn:
            txn.stage(name, payload)
        r1 = recover_bundle(bundle)
        r2 = recover_bundle(bundle)
        assert r1 == r2
        assert (bundle / name).read_bytes() == payload
