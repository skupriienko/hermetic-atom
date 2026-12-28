"""Static AST durable-write borrow-checker and crash-only AtomicTxn WAL barrier."""

from __future__ import annotations

import ast
import contextlib
import errno
import fnmatch
import hashlib
import hmac
import json
import os
import shutil
import tempfile
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermetic_atom.contracts import invariant_contract
from hermetic_atom.rust_bridge import (
    compute_wal_manifest_digest,
    simulate_cutpoint_bridge,
    verify_wal_manifest_bridge,
)

MUTATING_MODES: frozenset[str] = frozenset(("w", "a", "+", "x"))
BARE_PATH_METHODS: frozenset[str] = frozenset(("write_text", "write_bytes"))
DEFAULT_DURABLE_GLOBS: tuple[str, ...] = (
    "*.json",
    "*.toml",
    "*.yaml",
    "*.yml",
    "*.cfg",
    "*.conf",
    "*.ini",
    "*.wal",
    "state/*",
    "config/*",
    "registry/*",
)
EPHEMERAL_PREFIXES: tuple[str, ...] = ("/tmp/", "/var/tmp/", "tmp/")
WAL_FILENAME = ".atomic_wal.json"


class SimulatedCrashError(RuntimeError):
    """Raised deterministically at a requested syscall cutpoint."""


class PreRenameIntegrityError(OSError):
    """Raised when pre-rename length or SHA-256 verification fails."""


@dataclass(frozen=True, slots=True)
class DurableViolation:
    """Single static AST durable-write violation."""

    file: str
    lineno: int
    code: str
    detail: str


def _is_ephemeral_target(target_str: str | None) -> bool:
    """Return True if a static literal path points to an ephemeral temp location."""
    if target_str is None:
        return False
    return target_str.startswith(EPHEMERAL_PREFIXES)


def _matches_durable_globs(target_str: str | None, durable_globs: Sequence[str]) -> bool:
    """Return True if a path matches durable_globs (or is dynamic/unknown)."""
    if target_str is None:
        return True
    if _is_ephemeral_target(target_str):
        return False
    name = Path(target_str).name
    return any(
        fnmatch.fnmatch(target_str, pat) or fnmatch.fnmatch(name, pat)
        for pat in durable_globs
    )


def _extract_str_literal(node: ast.AST | None) -> str | None:
    """Extract constant string literal from an AST node when available."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "Path"
        and node.args
    ):
        return _extract_str_literal(node.args[0])
    return None


def _extract_open_mode(node: ast.Call) -> str | None:
    """Extract file mode from positional or keyword arguments of open()."""
    if len(node.args) >= 2:
        return _extract_str_literal(node.args[1])
    for kw in node.keywords:
        if kw.arg == "mode":
            return _extract_str_literal(kw.value)
    return None


def _extract_open_target(node: ast.Call) -> str | None:
    """Extract target path string from positional or keyword arguments of open()."""
    if node.args:
        return _extract_str_literal(node.args[0])
    for kw in node.keywords:
        if kw.arg == "file":
            return _extract_str_literal(kw.value)
    return None


def _inspect_call_node(
    node: ast.Call,
    filename: str,
    durable_globs: Sequence[str],
) -> DurableViolation | None:
    """Inspect a single AST Call node for non-atomic durable writes."""
    if isinstance(node.func, ast.Name) and node.func.id == "open":
        mode = _extract_open_mode(node)
        if mode is not None and any(ch in mode for ch in MUTATING_MODES):
            target = _extract_open_target(node)
            if _matches_durable_globs(target, durable_globs):
                return DurableViolation(filename, node.lineno, "BARE_OPEN_WRITE", mode)
    if isinstance(node.func, ast.Attribute) and node.func.attr in BARE_PATH_METHODS:
        target = _extract_str_literal(node.func.value)
        if _matches_durable_globs(target, durable_globs):
            return DurableViolation(filename, node.lineno, "BARE_PATH_WRITE", node.func.attr)
    return None


def lint_durable_source(
    source: str,
    *,
    filename: str = "<string>",
    durable_globs: Sequence[str] = DEFAULT_DURABLE_GLOBS,
) -> list[DurableViolation]:
    """Audit Python source code for bare mutating writes outside AtomicTxn."""
    tree = ast.parse(source, filename=filename)
    violations: list[DurableViolation] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            found = _inspect_call_node(node, filename, durable_globs)
            if found is not None:
                violations.append(found)
    violations.sort(key=lambda v: (v.file, v.lineno, v.code))
    return violations


def lint_durable_path(
    target: Path,
    *,
    durable_globs: Sequence[str] = DEFAULT_DURABLE_GLOBS,
) -> dict[str, Any]:
    """Recursively lint Python files at target for bare durable writes."""
    files = [target] if target.is_file() else sorted(target.rglob("*.py"))
    violations: list[DurableViolation] = []
    scanned = 0
    for py_file in files:
        parts = py_file.parts
        if any(skip in parts for skip in (".venv", "__pycache__", ".git", "tests")):
            continue
        scanned += 1
        src = py_file.read_text(encoding="utf-8")
        violations.extend(
            lint_durable_source(src, filename=str(py_file), durable_globs=durable_globs)
        )
    return {
        "ok": True,
        "verdict": "WHITE" if not violations else "BLACK",
        "files_scanned": scanned,
        "violation_count": len(violations),
        "violations": [
            {"file": v.file, "lineno": v.lineno, "code": v.code, "detail": v.detail}
            for v in violations
        ],
    }


def _fsync_dir(directory: Path) -> None:
    """Flush directory metadata entries to disk via POSIX fsync."""
    flags = os.O_RDONLY
    fd = os.open(directory, flags)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _assert_same_mount(dir_a: Path, dir_b: Path) -> None:
    """Fail closed with EXDEV before writing if temp and target span filesystems."""
    stat_a = os.stat(dir_a)
    stat_b = os.stat(dir_b)
    if stat_a.st_dev != stat_b.st_dev:
        raise OSError(errno.EXDEV, "Cross-device temp/target mount forbidden", str(dir_b))


def _write_verified_temp(
    tmp_path: Path,
    payload: bytes,
    *,
    simulate_enospc: bool = False,
) -> str:
    """Write payload to sibling temp, verify length & SHA-256, fsync, or unlink cleanly."""
    expected_sha = hashlib.sha256(payload).hexdigest()
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    try:
        if simulate_enospc:
            half = payload[: len(payload) // 2]
            os.write(fd, half)
            raise OSError(errno.ENOSPC, "Simulated no space left on device", str(tmp_path))
        written = 0
        view = memoryview(payload)
        while written < len(payload):
            n = os.write(fd, view[written:])
            if n <= 0:
                raise OSError(errno.ENOSPC, "Short write to temp file", str(tmp_path))
            written += n
        os.fsync(fd)
    except Exception:
        os.close(fd)
        tmp_path.unlink(missing_ok=True)
        raise
    os.close(fd)
    actual_bytes = tmp_path.read_bytes()
    if len(actual_bytes) != len(payload):
        tmp_path.unlink(missing_ok=True)
        raise PreRenameIntegrityError("Pre-rename byte length mismatch")
    actual_sha = hashlib.sha256(actual_bytes).hexdigest()
    if not hmac.compare_digest(actual_sha.encode("ascii"), expected_sha.encode("ascii")):
        tmp_path.unlink(missing_ok=True)
        raise PreRenameIntegrityError("Pre-rename SHA-256 mismatch")
    return expected_sha


class AtomicTxn:
    """Linear affine crash-only multi-file POSIX atomic transaction."""

    def __init__(
        self,
        bundle_dir: Path,
        *,
        temp_dir: Path | None = None,
        simulate_cutpoint: int | None = None,
        simulate_enospc: bool = False,
        use_rust: bool = True,
    ) -> None:
        self.bundle_dir = bundle_dir
        self.temp_dir = temp_dir or bundle_dir
        self.simulate_cutpoint = simulate_cutpoint
        self.simulate_enospc = simulate_enospc
        self.use_rust = use_rust
        self._staged: dict[str, bytes] = {}
        self._consumed = False
        self._txn_id = uuid.uuid4().hex[:12]

    def stage(self, rel_path: str, payload: bytes | str) -> None:
        """Stage a relative file write inside this unconsumed transaction."""
        if self._consumed:
            raise RuntimeError("AtomicTxn token already consumed")
        raw = payload.encode("utf-8") if isinstance(payload, str) else payload
        self._staged[rel_path] = raw

    def _maybe_abort(self, cutpoint: int) -> None:
        """Abort deterministically if simulate_cutpoint matches."""
        if self.simulate_cutpoint is not None and cutpoint == self.simulate_cutpoint:
            raise SimulatedCrashError(f"Simulated crash at cutpoint k={cutpoint}")

    def commit(self) -> dict[str, Any]:
        """Execute two-phase WAL commit with same-mount guard and pre-rename digest check."""
        if self._consumed:
            raise RuntimeError("AtomicTxn token already consumed")
        self._consumed = True
        self.bundle_dir.mkdir(parents=True, exist_ok=True)
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        _assert_same_mount(self.temp_dir, self.bundle_dir)

        self._maybe_abort(0)
        entries: list[dict[str, Any]] = []
        tmp_map: list[tuple[Path, Path]] = []
        for idx, (rel_path, payload) in enumerate(sorted(self._staged.items()), start=1):
            target = self.bundle_dir / rel_path
            target.parent.mkdir(parents=True, exist_ok=True)
            _assert_same_mount(self.temp_dir, target.parent)
            tmp_file = target.parent / f".atomic_tmp_{self._txn_id}_{idx}_{target.name}"
            digest = _write_verified_temp(
                tmp_file,
                payload,
                simulate_enospc=self.simulate_enospc,
            )
            entries.append(
                {
                    "path": rel_path,
                    "size": len(payload),
                    "sha256": digest,
                    "tmp_name": tmp_file.relative_to(self.bundle_dir).as_posix(),
                }
            )
            tmp_map.append((tmp_file, target))
            self._maybe_abort(idx)

        manifest_sha = compute_wal_manifest_digest(entries)
        wal_payload = json.dumps(
            {
                "version": "wal/v1",
                "txn_id": self._txn_id,
                "status": "COMMITTED",
                "manifest_sha256": manifest_sha,
                "entries": entries,
            },
            sort_keys=True,
        ).encode("utf-8")
        wal_tmp = self.bundle_dir / f".atomic_wal_tmp_{self._txn_id}.json"
        _write_verified_temp(wal_tmp, wal_payload)
        os.replace(wal_tmp, self.bundle_dir / WAL_FILENAME)
        _fsync_dir(self.bundle_dir)
        commit_k = len(entries) + 1
        self._maybe_abort(commit_k)

        for step_idx, (tmp_file, target) in enumerate(tmp_map, start=commit_k + 1):
            os.replace(tmp_file, target)
            _fsync_dir(target.parent)
            self._maybe_abort(step_idx)

        (self.bundle_dir / WAL_FILENAME).unlink(missing_ok=True)
        _fsync_dir(self.bundle_dir)
        return {
            "ok": True,
            "txn_id": self._txn_id,
            "manifest_sha256": manifest_sha,
            "files": len(entries),
        }

    def __enter__(self) -> AtomicTxn:
        return self

    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        if exc_type is None and not self._consumed:
            self.commit()


def _cleanup_orphan_temps(bundle_dir: Path) -> None:
    """Remove any unreferenced .atomic_tmp_* or .atomic_wal_tmp_* files."""
    for path in bundle_dir.rglob(".atomic_*"):
        if path.name != WAL_FILENAME and path.is_file():
            path.unlink(missing_ok=True)


@invariant_contract(
    "crash_only_recovery_binary",
    predicate=lambda res: res.get("recovered_state") in ("S_0", "S_1"),
)
def recover_bundle(bundle_dir: Path, *, use_rust: bool = True) -> dict[str, Any]:
    """Idempotently recover a bundle directory to exact S_0 or S_1."""
    wal_path = bundle_dir / WAL_FILENAME
    if not wal_path.is_file():
        _cleanup_orphan_temps(bundle_dir)
        return {"ok": True, "recovered_state": "S_0", "action": "clean_rollback"}
    try:
        wal = json.loads(wal_path.read_text(encoding="utf-8"))
        entries = list(wal.get("entries", []))
        manifest_sha = str(wal.get("manifest_sha256", ""))
        check = verify_wal_manifest_bridge(manifest_sha, entries, use_rust=use_rust)
        valid = wal.get("status") == "COMMITTED" and bool(check.get("valid"))
    except Exception:
        valid = False
    if not valid:
        wal_path.unlink(missing_ok=True)
        _cleanup_orphan_temps(bundle_dir)
        return {"ok": True, "recovered_state": "S_0", "action": "invalid_wal_rollback"}
    for entry in entries:
        tmp_file = bundle_dir / str(entry["tmp_name"])
        target = bundle_dir / str(entry["path"])
        if tmp_file.is_file():
            os.replace(tmp_file, target)
            _fsync_dir(target.parent)
    wal_path.unlink(missing_ok=True)
    _fsync_dir(bundle_dir)
    _cleanup_orphan_temps(bundle_dir)
    return {"ok": True, "recovered_state": "S_1", "action": "wal_replay_complete"}


def _snapshot_bundle_hashes(bundle_dir: Path) -> dict[str, str]:
    """Compute sorted relative SHA-256 map ignoring atomic WAL/temp metadata."""
    out: dict[str, str] = {}
    for path in sorted(bundle_dir.rglob("*")):
        if not path.is_file() or path.name.startswith(".atomic_"):
            continue
        out[path.relative_to(bundle_dir).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def _run_single_cutpoint(
    bundle_dir: Path,
    k: int,
    updates: dict[str, bytes],
    s0_snap: dict[str, str],
    expected_s1: dict[str, str],
    use_rust: bool,
) -> dict[str, Any]:
    """Execute and recover one isolated cutpoint k in a temp copy."""
    with tempfile.TemporaryDirectory(prefix="crash_atom_cut_") as tmp:
        work = Path(tmp) / "bundle"
        if bundle_dir.exists():
            shutil.copytree(bundle_dir, work)
        else:
            work.mkdir(parents=True, exist_ok=True)
        txn = AtomicTxn(work, simulate_cutpoint=k, use_rust=use_rust)
        for rel, raw in updates.items():
            txn.stage(rel, raw)
        with contextlib.suppress(SimulatedCrashError):
            txn.commit()
        rec = recover_bundle(work, use_rust=use_rust)
        recover_bundle(work, use_rust=use_rust)
        actual_snap = _snapshot_bundle_hashes(work)
        if actual_snap == s0_snap:
            observed = "S_0"
        elif actual_snap == expected_s1:
            observed = "S_1"
        else:
            observed = "TORN_GRAY"
        return {
            "cutpoint_k": k,
            "observed_state": observed,
            "recovery_action": rec["action"],
        }


def fault_inject_bundle(
    bundle_dir: Path,
    *,
    s1_files: dict[str, bytes] | None = None,
    use_rust: bool = True,
) -> dict[str, Any]:
    """Test every syscall cutpoint k=0..K on isolated copies and prove zero torn states."""
    s0_snap = _snapshot_bundle_hashes(bundle_dir) if bundle_dir.exists() else {}
    updates = s1_files or {
        "state.json": b'{"version":2,"status":"sealed"}\n',
        "manifest.toml": b"version = 2\n",
    }
    expected_s1 = dict(s0_snap)
    for rel, raw in updates.items():
        expected_s1[rel] = hashlib.sha256(raw).hexdigest()

    total_k = 2 * len(updates) + 1
    commit_k = len(updates) + 1
    cutpoint_results = [
        _run_single_cutpoint(bundle_dir, k, updates, s0_snap, expected_s1, use_rust)
        for k in range(total_k + 1)
    ]
    torn_count = sum(1 for item in cutpoint_results if item["observed_state"] == "TORN_GRAY")
    sim = simulate_cutpoint_bridge(commit_k, total_k, use_rust=use_rust)
    return {
        "ok": True,
        "verdict": "WHITE" if torn_count == 0 and sim["all_binary"] else "BLACK",
        "total_cutpoints": total_k + 1,
        "torn_gray_states": torn_count,
        "cutpoints": cutpoint_results,
        "engine": sim["engine"],
    }
