"""Tier 1 unit tests for crash_atom (AST durable borrow-checker, AtomicTxn, WAL recovery)."""

from __future__ import annotations

from pathlib import Path

from hermetic_atom.crash_atom import (
    AtomicTxn,
    fault_inject_bundle,
    lint_durable_source,
    recover_bundle,
)


def test_ast_durable_lint_detects_bare_writes() -> None:
    bad_code = (
        "from pathlib import Path\n"
        "def save():\n"
        "    open('config.json', 'w').write('{}')\n"
        "    open('state.toml', mode='w').write('a=1')\n"
        "    Path('registry/idx.json').write_text('{}')\n"
        "    open('/tmp/scratch.txt', 'w').write('ok')\n"
    )
    violations = lint_durable_source(bad_code, filename="sample.py")
    assert len(violations) == 3
    codes = [v.code for v in violations]
    assert codes == ["BARE_OPEN_WRITE", "BARE_OPEN_WRITE", "BARE_PATH_WRITE"]


def test_atomic_txn_multifile_commit_and_idempotent_recovery(tmp_path: Path) -> None:
    bundle = tmp_path / "bundle"
    with AtomicTxn(bundle) as txn:
        txn.stage("a.json", '{"v":1}\n')
        txn.stage("b.toml", "v = 1\n")

    assert (bundle / "a.json").read_text(encoding="utf-8") == '{"v":1}\n'
    assert (bundle / "b.toml").read_text(encoding="utf-8") == "v = 1\n"

    rec1 = recover_bundle(bundle)
    rec2 = recover_bundle(bundle)
    assert rec1["recovered_state"] == "S_0"
    assert rec1 == rec2


def test_fault_inject_bundle_all_cutpoints_binary(tmp_path: Path) -> None:
    bundle = tmp_path / "bundle"
    with AtomicTxn(bundle) as txn:
        txn.stage("state.json", '{"version":1}\n')
    report = fault_inject_bundle(bundle)
    assert report["verdict"] == "WHITE"
    assert report["torn_gray_states"] == 0
    assert all(c["observed_state"] in ("S_0", "S_1") for c in report["cutpoints"])
