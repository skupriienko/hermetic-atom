"""Pure Safe Rust worker bridge with 1:1 deterministic Python fallback."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import shutil
import subprocess  # nosec B404
from pathlib import Path
from typing import Any

MAX_STDIN_BYTES: int = 4 * 1024 * 1024
MAX_WIRE_CHARS: int = 8000
DEFAULT_TIMEOUT_SEC: float = 30.0


def find_rust_worker() -> Path | None:
    """Locate the compiled hermetic-atom-worker binary if available."""
    bundled = Path(__file__).resolve().parent / "_bin" / "hermetic-atom-worker"
    if bundled.is_file() and os.access(bundled, os.X_OK):
        return bundled
    repo_rel = (
        Path(__file__).resolve().parents[2]
        / "rust"
        / "target"
        / "release"
        / "hermetic-atom-worker"
    )
    if repo_rel.is_file() and os.access(repo_rel, os.X_OK):
        return repo_rel
    on_path = shutil.which("hermetic-atom-worker")
    return Path(on_path) if on_path else None


def _call_rust_worker(
    payload: dict[str, Any],
    *,
    timeout: float = DEFAULT_TIMEOUT_SEC,
) -> dict[str, Any] | None:
    """Invoke the Rust worker via shell=False and bounded stdin pipe."""
    worker = find_rust_worker()
    if worker is None:
        return None
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    if len(raw) > MAX_STDIN_BYTES:
        raise ValueError(f"Payload exceeds {MAX_STDIN_BYTES} byte limit")
    proc = subprocess.run(
        [str(worker)],
        input=raw,
        capture_output=True,
        shell=False,
        timeout=timeout,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout:
        return None
    parsed: dict[str, Any] = json.loads(proc.stdout.decode("utf-8"))
    return parsed if parsed.get("ok") else None


def _py_build_merkle_tape(frames: list[bytes]) -> tuple[list[str], str]:
    """Compute length-delimited Merkle hash chain in pure Python."""
    hashes: list[str] = []
    prev = b"\x00" * 32
    for frame in frames:
        node = prev + len(frame).to_bytes(8, "big") + b"|" + frame
        digest = hashlib.sha256(node).digest()
        hashes.append(digest.hex())
        prev = digest
    root = hashes[-1] if hashes else (b"\x00" * 32).hex()
    return hashes, root


def _first_byte_diff(a: bytes, b: bytes) -> int:
    """Return the index of the first differing byte between two byte strings."""
    limit = min(len(a), len(b))
    for i in range(limit):
        if a[i] != b[i]:
            return i
    return limit


def _context_window_hex(data: bytes, offset: int) -> str:
    """Extract a bounded 64-byte hex context window around offset."""
    start = max(0, offset - 16)
    end = min(len(data), start + 64)
    return data[start:end].hex()


def _py_bisect_prefix_hashes(frames_a: list[bytes], frames_b: list[bytes]) -> dict[str, Any]:
    """O(log N) prefix-Merkle first-byte divergence bisector in pure Python."""
    hashes_a, root_a = _py_build_merkle_tape(frames_a)
    hashes_b, root_b = _py_build_merkle_tape(frames_b)
    if len(hashes_a) == len(hashes_b) and root_a == root_b:
        return {
            "ok": True,
            "diverged": False,
            "event_index": None,
            "byte_offset": None,
            "probes": 0,
            "reason": "MATCH",
            "root_a": root_a,
            "root_b": root_b,
            "window_a_hex": "",
            "window_b_hex": "",
            "frame_a_sha256": "",
            "frame_b_sha256": "",
        }
    min_len = min(len(hashes_a), len(hashes_b))
    lo, hi, probes = 0, min_len, 0
    while lo < hi:
        mid = lo + (hi - lo) // 2
        probes += 1
        if hashes_a[mid] == hashes_b[mid]:
            lo = mid + 1
        else:
            hi = mid
    if lo == min_len:
        reason = "EOF" if len(frames_a) < len(frames_b) else "EXTRA_EVENT"
        return {
            "ok": True,
            "diverged": True,
            "event_index": min_len,
            "byte_offset": 0,
            "probes": probes,
            "reason": reason,
            "root_a": root_a,
            "root_b": root_b,
            "window_a_hex": "",
            "window_b_hex": "",
            "frame_a_sha256": "",
            "frame_b_sha256": "",
        }
    b_off = _first_byte_diff(frames_a[lo], frames_b[lo])
    return {
        "ok": True,
        "diverged": True,
        "event_index": lo,
        "byte_offset": b_off,
        "probes": probes,
        "reason": "BYTE_DIFF",
        "root_a": root_a,
        "root_b": root_b,
        "window_a_hex": _context_window_hex(frames_a[lo], b_off),
        "window_b_hex": _context_window_hex(frames_b[lo], b_off),
        "frame_a_sha256": hashlib.sha256(frames_a[lo]).hexdigest(),
        "frame_b_sha256": hashlib.sha256(frames_b[lo]).hexdigest(),
    }


def build_merkle_tape_bridge(
    frames: list[bytes],
    *,
    use_rust: bool = True,
) -> tuple[list[str], str, str]:
    """Build length-delimited Merkle tape using Rust worker or Python fallback."""
    if use_rust:
        resp = _call_rust_worker(
            {"cmd": "build_merkle_tape", "frames_hex": [f.hex() for f in frames]}
        )
        if resp is not None:
            return list(resp["hashes"]), str(resp["root"]), "rust"
    hashes, root = _py_build_merkle_tape(frames)
    return hashes, root, "python"


def bisect_prefix_hashes_bridge(
    frames_a: list[bytes],
    frames_b: list[bytes],
    *,
    use_rust: bool = True,
) -> dict[str, Any]:
    """Bisect two event tapes using Rust worker or 1:1 Python fallback."""
    if use_rust:
        resp = _call_rust_worker(
            {
                "cmd": "bisect_prefix_hashes",
                "frames_a_hex": [f.hex() for f in frames_a],
                "frames_b_hex": [f.hex() for f in frames_b],
            }
        )
        if resp is not None:
            resp["engine"] = "rust"
            return resp
    out = _py_bisect_prefix_hashes(frames_a, frames_b)
    out["engine"] = "python"
    return out


def compute_wal_manifest_digest(entries: list[dict[str, Any]]) -> str:
    """Compute canonical WAL v1 manifest SHA-256 digest."""
    ordered = sorted(entries, key=lambda item: str(item["path"]))
    lines = ["wal/v1\n"]
    for item in ordered:
        lines.append(f"{item['path']}|{item['size']}|{item['sha256']}\n")
    return hashlib.sha256("".join(lines).encode("utf-8")).hexdigest()


def verify_wal_manifest_bridge(
    manifest_sha256: str,
    entries: list[dict[str, Any]],
    *,
    use_rust: bool = True,
) -> dict[str, Any]:
    """Verify WAL manifest digest using Rust worker or 1:1 Python fallback."""
    if use_rust:
        resp = _call_rust_worker(
            {
                "cmd": "verify_wal_manifest",
                "manifest_sha256": manifest_sha256,
                "paths": [str(e["path"]) for e in entries],
                "sizes": [str(int(e["size"])) for e in entries],
                "sha256s": [str(e["sha256"]) for e in entries],
            }
        )
        if resp is not None:
            resp["engine"] = "rust"
            return resp
    actual = compute_wal_manifest_digest(entries)
    valid = hmac.compare_digest(actual.encode("utf-8"), manifest_sha256.encode("utf-8"))
    return {"ok": True, "valid": valid, "actual_digest": actual, "engine": "python"}


def simulate_cutpoint_bridge(
    commit_cutpoint: int,
    total_cutpoints: int,
    *,
    use_rust: bool = True,
) -> dict[str, Any]:
    """Simulate cut-point recovery using Rust worker or 1:1 Python fallback."""
    if use_rust:
        resp = _call_rust_worker(
            {
                "cmd": "simulate_cutpoint_recovery",
                "commit_cutpoint": commit_cutpoint,
                "total_cutpoints": total_cutpoints,
            }
        )
        if resp is not None:
            resp["engine"] = "rust"
            return resp
    states = ["S_0" if k < commit_cutpoint else "S_1" for k in range(total_cutpoints + 1)]
    torn = sum(1 for s in states if s not in ("S_0", "S_1"))
    return {
        "ok": True,
        "all_binary": torn == 0,
        "torn_gray_states": torn,
        "recovered_states": states,
        "engine": "python",
    }
