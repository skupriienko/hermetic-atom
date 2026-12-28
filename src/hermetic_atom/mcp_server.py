"""Zero-dependency JSON-RPC 2.0 Stdio MCP server for hermetic-atom."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from hermetic_atom import __version__
from hermetic_atom.crash_atom import DEFAULT_DURABLE_GLOBS, fault_inject_bundle, lint_durable_path
from hermetic_atom.hermetic_bisect import (
    HermeticEnvelope,
    ablate_ambient,
    bisect_tapes,
    verify_replay,
)
from hermetic_atom.pipeline import doctor, seal_and_verify
from hermetic_atom.rust_bridge import MAX_STDIN_BYTES, MAX_WIRE_CHARS

TOOL_DEFS: list[dict[str, Any]] = [
    {
        "name": "hermetic_atom_verify_replay",
        "description": "Verify deterministic replay of a command under the 7-coordinate envelope.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "cmd": {"type": "array", "items": {"type": "string"}},
                "runs": {"type": "integer", "default": 2},
                "epoch": {"type": "integer", "default": 1700000000},
                "seed": {"type": "integer", "default": 0},
                "use_rust": {"type": "boolean", "default": True},
            },
            "required": ["cmd"],
        },
    },
    {
        "name": "hermetic_atom_bisect_tapes",
        "description": "Bisect two hex-encoded event tapes in O(log N) Merkle probes.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "frames_a_hex": {"type": "array", "items": {"type": "string"}},
                "frames_b_hex": {"type": "array", "items": {"type": "string"}},
                "use_rust": {"type": "boolean", "default": True},
            },
            "required": ["frames_a_hex", "frames_b_hex"],
        },
    },
    {
        "name": "hermetic_atom_ablate_ambient",
        "description": "Run 7-coordinate single-factor Taguchi ablation for leak attribution.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "cmd": {"type": "array", "items": {"type": "string"}},
                "use_rust": {"type": "boolean", "default": True},
            },
            "required": ["cmd"],
        },
    },
    {
        "name": "hermetic_atom_lint_durable_ast",
        "description": "Audit Python files for bare non-atomic writes outside AtomicTxn.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "durable_globs": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["path"],
        },
    },
    {
        "name": "hermetic_atom_fault_inject_txn",
        "description": "Verify crash-only recovery across all syscall cutpoints k=0..K.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "bundle_dir": {"type": "string"},
                "use_rust": {"type": "boolean", "default": True},
            },
            "required": ["bundle_dir"],
        },
    },
    {
        "name": "hermetic_atom_seal_and_verify",
        "description": "Run command in hermetic envelope and commit artifacts via AtomicTxn.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "cmd": {"type": "array", "items": {"type": "string"}},
                "out_dir": {"type": "string"},
                "runs": {"type": "integer", "default": 2},
                "use_rust": {"type": "boolean", "default": True},
            },
            "required": ["cmd", "out_dir"],
        },
    },
    {
        "name": "hermetic_atom_doctor",
        "description": "Check Python runtime, Rust worker health, and guardrails.",
        "inputSchema": {
            "type": "object",
            "properties": {"use_rust": {"type": "boolean", "default": True}},
        },
    },
]


def _tool_verify_replay(args: dict[str, Any], use_rust: bool) -> dict[str, Any]:
    env = HermeticEnvelope(
        clock_epoch=int(args.get("epoch", 1700000000)),
        rng_seed=int(args.get("seed", 0)),
    )
    return verify_replay(
        list(args["cmd"]),
        runs=int(args.get("runs", 2)),
        envelope=env,
        use_rust=use_rust,
    )


def _tool_bisect_tapes(args: dict[str, Any], use_rust: bool) -> dict[str, Any]:
    fa = [bytes.fromhex(h) for h in args["frames_a_hex"]]
    fb = [bytes.fromhex(h) for h in args["frames_b_hex"]]
    return bisect_tapes(fa, fb, use_rust=use_rust)


def _call_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Dispatch a single MCP tool call."""
    use_rust = bool(args.get("use_rust", True))
    dispatch_map: dict[str, Callable[[dict[str, Any], bool], dict[str, Any]]] = {
        "hermetic_atom_doctor": lambda a, ur: doctor(use_rust=ur),
        "hermetic_atom_verify_replay": _tool_verify_replay,
        "hermetic_atom_bisect_tapes": _tool_bisect_tapes,
        "hermetic_atom_ablate_ambient": lambda a, ur: ablate_ambient(list(a["cmd"]), use_rust=ur),
        "hermetic_atom_lint_durable_ast": lambda a, _ur: lint_durable_path(
            Path(str(a["path"])),
            durable_globs=tuple(a.get("durable_globs") or DEFAULT_DURABLE_GLOBS),
        ),
        "hermetic_atom_fault_inject_txn": lambda a, ur: fault_inject_bundle(
            Path(str(a["bundle_dir"])),
            use_rust=ur,
        ),
        "hermetic_atom_seal_and_verify": lambda a, ur: seal_and_verify(
            list(a["cmd"]),
            Path(str(a["out_dir"])),
            runs=int(a.get("runs", 2)),
            use_rust=ur,
        ),
    }
    handler = dispatch_map.get(name)
    if handler is None:
        raise ValueError(f"Unknown tool: {name}")
    return handler(args, use_rust)


def _cap_wire_text(payload: dict[str, Any]) -> str:
    """Serialize tool output under the 8,000-character wire ceiling."""
    text = json.dumps(payload, separators=(",", ":"), ensure_ascii=True)
    if len(text) <= MAX_WIRE_CHARS:
        return text
    compact = {
        "ok": payload.get("ok", True),
        "verdict": payload.get("verdict"),
        "truncated": True,
        "summary": text[: MAX_WIRE_CHARS - 128],
    }
    return json.dumps(compact, separators=(",", ":"), ensure_ascii=True)[:MAX_WIRE_CHARS]


def handle_request(req: dict[str, Any]) -> dict[str, Any]:
    """Handle one JSON-RPC 2.0 MCP request."""
    req_id = req.get("id")
    method = str(req.get("method", ""))
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "serverInfo": {"name": "hermetic-atom", "version": __version__},
                "capabilities": {"tools": {}},
            },
        }
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOL_DEFS}}
    if method == "tools/call":
        params = req.get("params") or {}
        name = str(params.get("name", ""))
        args = dict(params.get("arguments") or {})
        try:
            out = _call_tool(name, args)
            text = _cap_wire_text(out)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": text}]},
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32000, "message": str(exc)},
            }
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def _self_test_protocol() -> int:
    """Verify initialize, tools/list, and doctor."""
    init = handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    if init["result"]["serverInfo"]["name"] != "hermetic-atom":
        raise AssertionError("unexpected serverInfo")
    listed = handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    tools = listed["result"]["tools"]
    if len(tools) != 7:
        raise AssertionError("expected 7 MCP tools")
    doc = handle_request(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "hermetic_atom_doctor", "arguments": {}},
        }
    )
    doc_text = doc["result"]["content"][0]["text"]
    if len(doc_text) > MAX_WIRE_CHARS or not json.loads(doc_text)["ok"]:
        raise AssertionError("doctor check failed")
    return len(tools)


def _self_test_tools() -> None:
    """Verify bisect and fault-inject MCP tool calls."""
    bis = handle_request(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "hermetic_atom_bisect_tapes",
                "arguments": {
                    "frames_a_hex": [b"ok".hex(), b"abc".hex()],
                    "frames_b_hex": [b"ok".hex(), b"abd".hex()],
                },
            },
        }
    )
    bis_data = json.loads(bis["result"]["content"][0]["text"])
    if not (bis_data["diverged"] and bis_data["event_index"] == 1 and bis_data["byte_offset"] == 2):
        raise AssertionError("bisect tool mismatch")

    with tempfile.TemporaryDirectory(prefix="hatom_mcp_selftest_") as tmp:
        fi = handle_request(
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {
                    "name": "hermetic_atom_fault_inject_txn",
                    "arguments": {"bundle_dir": tmp},
                },
            }
        )
        fi_data = json.loads(fi["result"]["content"][0]["text"])
        if fi_data["verdict"] != "WHITE" or fi_data["torn_gray_states"] != 0:
            raise AssertionError("fault-inject tool mismatch")


def run_self_test() -> int:
    """Run deterministic in-process MCP self-test across protocol and tool calls."""
    tool_count = _self_test_protocol()
    _self_test_tools()
    print(json.dumps({"ok": True, "self_test": "PASS", "tools": tool_count}))
    return 0


def serve_stdio() -> int:
    """Serve newline-delimited JSON-RPC 2.0 requests over stdio with 4 MiB guard."""
    for raw_line in sys.stdin.buffer:
        if len(raw_line) > MAX_STDIN_BYTES:
            err = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32600, "message": "Request exceeds 4 MiB guard"},
            }
            print(json.dumps(err), flush=True)
            continue
        stripped = raw_line.decode("utf-8", errors="replace").strip()
        if not stripped:
            continue
        req = json.loads(stripped)
        resp = handle_request(req)
        print(json.dumps(resp, separators=(",", ":"), ensure_ascii=True), flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    """MCP server entrypoint."""
    parser = argparse.ArgumentParser(prog="hermetic-atom-mcp")
    parser.add_argument("--self-test", action="store_true", help="Run MCP self-test and exit.")
    args = parser.parse_args(argv)
    if args.self_test:
        return run_self_test()
    return serve_stdio()


if __name__ == "__main__":
    raise SystemExit(main())
