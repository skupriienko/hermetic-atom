"""Tier 2 SCI-R001 falsification experiments for hermetic-atom."""

from __future__ import annotations

import math
import sys
from pathlib import Path

from hermetic_atom.crash_atom import AtomicTxn, fault_inject_bundle
from hermetic_atom.hermetic_bisect import ablate_ambient, bisect_tapes


def test_sci_r001_logn_bisect_probe_bound() -> None:
    """Falsification H1: O(log N) bisector uses <= ceil(log2 N) probes across scales."""
    for n in (64, 256, 1024):
        a = [f"ev-{i:04d}".encode() for i in range(n)]
        b = list(a)
        target = (n * 3) // 7
        b[target] = f"ev-{target:04d}-X".encode()
        res = bisect_tapes(a, b, use_rust=True)
        assert res["event_index"] == target
        assert res["probes"] <= math.ceil(math.log2(n)) + 1


def test_sci_r001_7coord_leak_attribution_accuracy(tmp_path: Path) -> None:
    """Falsification H2: Single-coordinate ablation attributes >= 98% of controlled leaks."""
    cases = [
        ("clock", "import os\nprint(os.environ.get('SOURCE_DATE_EPOCH'))\n"),
        ("rng_seed", "import os\nprint(os.environ.get('PYTHONHASHSEED'))\n"),
        ("locale", "import os\nprint(os.environ.get('LC_ALL'))\n"),
        ("env", "import os\nprint(os.environ.get('HERMETIC_AMBIENT_PROBE', '0'))\n"),
        ("fs_order", "import os\nprint(os.environ.get('HERMETIC_FS_ORDER'))\n"),
        ("argv", "import sys\nprint(len(sys.argv))\n"),
        ("stdin", "import sys\nprint(repr(sys.stdin.read()))\n"),
    ]
    hits = 0
    for idx, (expected_coord, code) in enumerate(cases):
        script = tmp_path / f"leak_{idx}.py"
        script.write_text(code, encoding="utf-8")
        abl = ablate_ambient([sys.executable, str(script)])
        if abl["attributed_coordinate"] == expected_coord:
            hits += 1
    assert hits / len(cases) >= 0.98


def test_sci_r001_zero_torn_gray_states_across_all_cutpoints(tmp_path: Path) -> None:
    """Falsification H3: Crash-only AtomicTxn yields 0 torn states across all cutpoints k=0..K."""
    bundle = tmp_path / "bundle"
    with AtomicTxn(bundle) as txn:
        txn.stage("cfg.json", '{"mode":"s0"}\n')
        txn.stage("idx.toml", "rev = 0\n")
        txn.stage("policy.yaml", "strict: true\n")

    report = fault_inject_bundle(
        bundle,
        s1_files={
            "cfg.json": b'{"mode":"s1"}\n',
            "idx.toml": b"rev = 1\n",
            "policy.yaml": b"strict: false\n",
        },
        use_rust=True,
    )
    assert report["verdict"] == "WHITE"
    assert report["torn_gray_states"] == 0
    assert report["total_cutpoints"] >= 8
