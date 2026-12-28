"""Hermetic 7-coordinate execution envelope, Merkle tape recorder, and O(log N) bisector."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess  # nosec B404
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermetic_atom.contracts import invariant_contract, rule_contract
from hermetic_atom.rust_bridge import (
    MAX_STDIN_BYTES,
    MAX_WIRE_CHARS,
    bisect_prefix_hashes_bridge,
    build_merkle_tape_bridge,
)

COORDINATES: tuple[str, ...] = (
    "clock",
    "rng_seed",
    "env",
    "locale",
    "fs_order",
    "argv",
    "stdin",
)


@dataclass(frozen=True, slots=True)
class HermeticEnvelope:
    """Seven-coordinate user-space hermetic execution vector."""

    clock_epoch: int = 1700000000
    rng_seed: int = 0
    env_allowlist: tuple[str, ...] = ("PATH", "HOME", "LANG", "LC_ALL", "TZ")
    locale: str = "C"
    fs_order: str = "sorted"
    argv: tuple[str, ...] = ()
    stdin_bytes: bytes = b""

    def to_env_dict(self, base_env: dict[str, str], workdir: Path) -> dict[str, str]:
        """Build a clean, deterministic environment mapping for subprocess execution."""
        clean: dict[str, str] = {}
        for key in self.env_allowlist:
            if key in base_env:
                clean[key] = base_env[key]
        clean.setdefault("PATH", os.defpath)
        clean["SOURCE_DATE_EPOCH"] = str(self.clock_epoch)
        clean["PYTHONHASHSEED"] = str(self.rng_seed)
        clean["LC_ALL"] = self.locale
        clean["LANG"] = self.locale
        clean["TZ"] = "UTC"
        clean["PYTHONDONTWRITEBYTECODE"] = "1"
        clean["HERMETIC_FS_ORDER"] = self.fs_order
        clean["HERMETIC_WORKDIR"] = str(workdir)
        return clean


def _copy_workspace(src: Path, dst: Path) -> None:
    """Copy source workspace into an isolated temp directory without cache artifacts."""
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache", ".mypy_cache")
    shutil.copytree(src, dst, dirs_exist_ok=True, ignore=ignore)


def _snapshot_tree(root: Path) -> list[dict[str, str]]:
    """Capture sorted relative file paths and SHA-256 digests in a workspace."""
    entries: list[dict[str, str]] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        if "__pycache__" in rel or rel.endswith(".pyc"):
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        entries.append({"path": rel, "sha256": digest})
    return entries


def _encode_event_frames(
    stdout_bytes: bytes,
    stderr_bytes: bytes,
    returncode: int,
    tree_entries: list[dict[str, str]],
) -> list[bytes]:
    """Encode execution outputs into canonical byte frames for Merkle chaining."""
    frames: list[bytes] = []
    for line in stdout_bytes.splitlines(keepends=True):
        frames.append(b"OUT:" + line)
    for line in stderr_bytes.splitlines(keepends=True):
        frames.append(b"ERR:" + line)
    frames.append(f"RC:{returncode}".encode("ascii"))
    for entry in tree_entries:
        frames.append(f"FS:{entry['path']}:{entry['sha256']}".encode())
    return frames


@rule_contract(
    "bounded_command_and_stdin",
    precondition=lambda cmd, envelope, **_: (
        len(cmd) > 0 and len(envelope.stdin_bytes) <= MAX_STDIN_BYTES
    ),
)
def run_in_envelope(
    cmd: Sequence[str],
    envelope: HermeticEnvelope,
    *,
    workspace_source: Path | None = None,
    timeout: float = 30.0,
    use_rust: bool = True,
) -> dict[str, Any]:
    """Execute a command in an isolated workspace under the 7-coordinate envelope."""
    with tempfile.TemporaryDirectory(prefix="hermetic_run_") as tmp:
        workdir = Path(tmp)
        if workspace_source is not None:
            _copy_workspace(workspace_source, workdir)
        env = envelope.to_env_dict(dict(os.environ), workdir)
        full_cmd = [*cmd, *envelope.argv]
        proc = subprocess.run(
            full_cmd,
            cwd=workdir,
            env=env,
            input=envelope.stdin_bytes,
            capture_output=True,
            shell=False,
            timeout=timeout,
            check=False,
        )
        tree = _snapshot_tree(workdir)
        frames = _encode_event_frames(proc.stdout, proc.stderr, proc.returncode, tree)
        hashes, root, engine = build_merkle_tape_bridge(frames, use_rust=use_rust)
        return {
            "frames": frames,
            "hashes": hashes,
            "merkle_root": root,
            "returncode": proc.returncode,
            "event_count": len(frames),
            "engine": engine,
        }


def _bound_witness(result: dict[str, Any]) -> dict[str, Any]:
    """Ensure witness payload stays strictly below the 8,000-char wire ceiling."""
    encoded = json.dumps(result, separators=(",", ":"), ensure_ascii=True)
    if len(encoded) <= MAX_WIRE_CHARS:
        return result
    trimmed = dict(result)
    trimmed["window_a_hex"] = str(trimmed.get("window_a_hex", ""))[:64]
    trimmed["window_b_hex"] = str(trimmed.get("window_b_hex", ""))[:64]
    return trimmed


@invariant_contract(
    "hermetic_replay_binary_verdict",
    predicate=lambda res: res.get("verdict") in ("WHITE", "BLACK"),
)
def verify_replay(
    cmd: Sequence[str],
    *,
    runs: int = 2,
    envelope: HermeticEnvelope | None = None,
    workspace_source: Path | None = None,
    timeout: float = 30.0,
    use_rust: bool = True,
) -> dict[str, Any]:
    """Run a command N times in isolated workspaces and bisect any divergence."""
    if runs < 2:
        raise ValueError("runs must be >= 2")
    env = envelope or HermeticEnvelope()
    tapes = [
        run_in_envelope(
            cmd,
            env,
            workspace_source=workspace_source,
            timeout=timeout,
            use_rust=use_rust,
        )
        for _ in range(runs)
    ]
    base_frames: list[bytes] = tapes[0]["frames"]
    for idx in range(1, runs):
        bisect = bisect_prefix_hashes_bridge(base_frames, tapes[idx]["frames"], use_rust=use_rust)
        if bisect["diverged"]:
            return _bound_witness(
                {
                    "ok": True,
                    "verdict": "BLACK",
                    "runs": runs,
                    "diverging_run": idx,
                    "event_index": bisect["event_index"],
                    "byte_offset": bisect["byte_offset"],
                    "probes": bisect["probes"],
                    "reason": bisect["reason"],
                    "root_a": bisect["root_a"],
                    "root_b": bisect["root_b"],
                    "window_a_hex": bisect["window_a_hex"],
                    "window_b_hex": bisect["window_b_hex"],
                    "frame_a_sha256": bisect["frame_a_sha256"],
                    "frame_b_sha256": bisect["frame_b_sha256"],
                    "engine": bisect["engine"],
                }
            )
    return {
        "ok": True,
        "verdict": "WHITE",
        "runs": runs,
        "event_count": tapes[0]["event_count"],
        "merkle_root": tapes[0]["merkle_root"],
        "engine": tapes[0]["engine"],
    }


def load_tape_jsonl(path: Path) -> list[bytes]:
    """Load canonical event frames from a JSONL tape file under the 4 MiB guard."""
    raw = path.read_bytes()
    if len(raw) > MAX_STDIN_BYTES:
        raise ValueError(f"Tape {path} exceeds {MAX_STDIN_BYTES} byte limit")
    frames: list[bytes] = []
    for line in raw.decode("utf-8").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        obj = json.loads(stripped)
        if isinstance(obj, dict) and "hex" in obj:
            frames.append(bytes.fromhex(str(obj["hex"])))
        elif isinstance(obj, dict) and "text" in obj:
            frames.append(str(obj["text"]).encode("utf-8"))
        else:
            frames.append(stripped.encode("utf-8"))
    return frames


def bisect_tapes(
    frames_a: list[bytes],
    frames_b: list[bytes],
    *,
    use_rust: bool = True,
) -> dict[str, Any]:
    """Bisect two pre-recorded event tapes in O(log N) prefix-Merkle probes."""
    res = bisect_prefix_hashes_bridge(frames_a, frames_b, use_rust=use_rust)
    res["verdict"] = "BLACK" if res["diverged"] else "WHITE"
    return _bound_witness(res)


def _perturbed_envelope(
    base: HermeticEnvelope,
    coord: str,
) -> tuple[HermeticEnvelope, dict[str, str]]:
    """Create a single-coordinate perturbation for Taguchi ambient ablation."""
    extra_env: dict[str, str] = {}
    if coord == "clock":
        return HermeticEnvelope(
            clock_epoch=base.clock_epoch + 1,
            rng_seed=base.rng_seed,
            env_allowlist=base.env_allowlist,
            locale=base.locale,
            fs_order=base.fs_order,
            argv=base.argv,
            stdin_bytes=base.stdin_bytes,
        ), extra_env
    if coord == "rng_seed":
        return HermeticEnvelope(
            clock_epoch=base.clock_epoch,
            rng_seed=base.rng_seed + 1,
            env_allowlist=base.env_allowlist,
            locale=base.locale,
            fs_order=base.fs_order,
            argv=base.argv,
            stdin_bytes=base.stdin_bytes,
        ), extra_env
    if coord == "env":
        extra_env["HERMETIC_AMBIENT_PROBE"] = "1"
        return HermeticEnvelope(
            clock_epoch=base.clock_epoch,
            rng_seed=base.rng_seed,
            env_allowlist=(*base.env_allowlist, "HERMETIC_AMBIENT_PROBE"),
            locale=base.locale,
            fs_order=base.fs_order,
            argv=base.argv,
            stdin_bytes=base.stdin_bytes,
        ), extra_env
    if coord == "locale":
        return HermeticEnvelope(
            clock_epoch=base.clock_epoch,
            rng_seed=base.rng_seed,
            env_allowlist=base.env_allowlist,
            locale="C.UTF-8" if base.locale == "C" else "C",
            fs_order=base.fs_order,
            argv=base.argv,
            stdin_bytes=base.stdin_bytes,
        ), extra_env
    if coord == "fs_order":
        return HermeticEnvelope(
            clock_epoch=base.clock_epoch,
            rng_seed=base.rng_seed,
            env_allowlist=base.env_allowlist,
            locale=base.locale,
            fs_order="reverse" if base.fs_order == "sorted" else "sorted",
            argv=base.argv,
            stdin_bytes=base.stdin_bytes,
        ), extra_env
    if coord == "argv":
        return HermeticEnvelope(
            clock_epoch=base.clock_epoch,
            rng_seed=base.rng_seed,
            env_allowlist=base.env_allowlist,
            locale=base.locale,
            fs_order=base.fs_order,
            argv=(*base.argv, "--hermetic-probe"),
            stdin_bytes=base.stdin_bytes,
        ), extra_env
    return HermeticEnvelope(
        clock_epoch=base.clock_epoch,
        rng_seed=base.rng_seed,
        env_allowlist=base.env_allowlist,
        locale=base.locale,
        fs_order=base.fs_order,
        argv=base.argv,
        stdin_bytes=base.stdin_bytes + b"\n",
    ), extra_env


def _run_with_extra_env(
    cmd: Sequence[str],
    envelope: HermeticEnvelope,
    extra_env: dict[str, str],
    workspace_source: Path | None,
    timeout: float,
    use_rust: bool,
) -> dict[str, Any]:
    """Execute command with optional extra environment variable for ablation."""
    if not extra_env:
        return run_in_envelope(
            cmd,
            envelope,
            workspace_source=workspace_source,
            timeout=timeout,
            use_rust=use_rust,
        )
    old_vals = {k: os.environ.get(k) for k in extra_env}
    try:
        os.environ.update(extra_env)
        return run_in_envelope(
            cmd,
            envelope,
            workspace_source=workspace_source,
            timeout=timeout,
            use_rust=use_rust,
        )
    finally:
        for k, prev in old_vals.items():
            if prev is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = prev


def ablate_ambient(
    cmd: Sequence[str],
    *,
    envelope: HermeticEnvelope | None = None,
    workspace_source: Path | None = None,
    timeout: float = 30.0,
    use_rust: bool = True,
) -> dict[str, Any]:
    """Perform 7-coordinate single-factor Taguchi ablation for causal leak attribution."""
    base_env = envelope or HermeticEnvelope()
    base_run = run_in_envelope(
        cmd,
        base_env,
        workspace_source=workspace_source,
        timeout=timeout,
        use_rust=use_rust,
    )
    sensitive: list[str] = []
    results: list[dict[str, Any]] = []
    for coord in COORDINATES:
        pert_env, extra = _perturbed_envelope(base_env, coord)
        try:
            pert_run = _run_with_extra_env(
                cmd,
                pert_env,
                extra,
                workspace_source,
                timeout,
                use_rust,
            )
            diff = bisect_prefix_hashes_bridge(
                base_run["frames"],
                pert_run["frames"],
                use_rust=use_rust,
            )
            changed = bool(diff["diverged"])
            if changed:
                sensitive.append(coord)
            results.append(
                {
                    "coordinate": coord,
                    "diverged": changed,
                    "event_index": diff["event_index"],
                    "byte_offset": diff["byte_offset"],
                }
            )
        except Exception as exc:  # pragma: no cover - defensive boundary
            results.append({"coordinate": coord, "diverged": True, "error": str(exc)})
            sensitive.append(coord)
    return {
        "ok": True,
        "baseline_merkle_root": base_run["merkle_root"],
        "sensitive_coordinates": sensitive,
        "attributed_coordinate": sensitive[0] if len(sensitive) == 1 else None,
        "ablation_results": results,
    }
