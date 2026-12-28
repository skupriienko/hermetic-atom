"""Command-line interface for hermetic-atom."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from hermetic_atom import __version__
from hermetic_atom.crash_atom import DEFAULT_DURABLE_GLOBS, fault_inject_bundle, lint_durable_path
from hermetic_atom.hermetic_bisect import (
    HermeticEnvelope,
    ablate_ambient,
    bisect_tapes,
    load_tape_jsonl,
    verify_replay,
)
from hermetic_atom.pipeline import doctor, seal_and_verify


def _strip_dash_dash(cmd: Sequence[str]) -> list[str]:
    """Strip optional leading '--' from remainder command arguments."""
    items = list(cmd)
    if items and items[0] == "--":
        return items[1:]
    return items


def _add_common_flags(parser: argparse.ArgumentParser) -> None:
    """Attach --json and --no-rust flags to a subparser."""
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    parser.add_argument("--no-rust", action="store_true", help="Force pure-Python fallback.")


def build_parser() -> argparse.ArgumentParser:
    """Construct the hermetic-atom CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="hermetic-atom",
        description="Hermetic divergence bisector & crash-only atomic transaction barrier.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_verify = sub.add_parser("verify-replay", help="Verify deterministic replay across runs.")
    p_verify.add_argument("--runs", type=int, default=2)
    p_verify.add_argument("--epoch", type=int, default=1700000000)
    p_verify.add_argument("--seed", type=int, default=0)
    _add_common_flags(p_verify)
    p_verify.add_argument("cmd", nargs=argparse.REMAINDER)

    p_bisect = sub.add_parser("bisect", help="Bisect two JSONL event tapes.")
    p_bisect.add_argument("tape_a", type=Path)
    p_bisect.add_argument("tape_b", type=Path)
    _add_common_flags(p_bisect)

    p_ablate = sub.add_parser("ablate", help="Run 7-coordinate ambient leak ablation.")
    _add_common_flags(p_ablate)
    p_ablate.add_argument("cmd", nargs=argparse.REMAINDER)

    p_lint = sub.add_parser("lint-durable", help="Audit Python AST for bare durable writes.")
    p_lint.add_argument("path", type=Path)
    p_lint.add_argument("--durable-globs", default="")
    _add_common_flags(p_lint)

    p_fault = sub.add_parser("fault-inject", help="Verify crash-only cutpoints on a bundle dir.")
    p_fault.add_argument("bundle_dir", type=Path)
    _add_common_flags(p_fault)

    p_seal = sub.add_parser("seal-and-verify", help="Verify replay and commit atomically via WAL.")
    p_seal.add_argument("--out", type=Path, required=True)
    p_seal.add_argument("--runs", type=int, default=2)
    p_seal.add_argument("--epoch", type=int, default=1700000000)
    p_seal.add_argument("--seed", type=int, default=0)
    _add_common_flags(p_seal)
    p_seal.add_argument("cmd", nargs=argparse.REMAINDER)

    p_doc = sub.add_parser("doctor", help="Inspect runtime and Rust worker health.")
    _add_common_flags(p_doc)

    return parser


def _handle_verify(args: argparse.Namespace, use_rust: bool) -> dict[str, Any]:
    cmd = _strip_dash_dash(args.cmd)
    if not cmd:
        raise ValueError("verify-replay requires a command after --")
    env = HermeticEnvelope(clock_epoch=args.epoch, rng_seed=args.seed)
    return verify_replay(cmd, runs=args.runs, envelope=env, use_rust=use_rust)


def _handle_bisect(args: argparse.Namespace, use_rust: bool) -> dict[str, Any]:
    return bisect_tapes(
        load_tape_jsonl(args.tape_a),
        load_tape_jsonl(args.tape_b),
        use_rust=use_rust,
    )


def _handle_ablate(args: argparse.Namespace, use_rust: bool) -> dict[str, Any]:
    cmd = _strip_dash_dash(args.cmd)
    if not cmd:
        raise ValueError("ablate requires a command after --")
    return ablate_ambient(cmd, use_rust=use_rust)


def _handle_lint(args: argparse.Namespace, _use_rust: bool) -> dict[str, Any]:
    globs = (
        tuple(g.strip() for g in str(args.durable_globs).split(",") if g.strip())
        if args.durable_globs
        else DEFAULT_DURABLE_GLOBS
    )
    return lint_durable_path(args.path, durable_globs=globs)


def _handle_seal(args: argparse.Namespace, use_rust: bool) -> dict[str, Any]:
    cmd = _strip_dash_dash(args.cmd)
    if not cmd:
        raise ValueError("seal-and-verify requires a command after --")
    env = HermeticEnvelope(clock_epoch=args.epoch, rng_seed=args.seed)
    return seal_and_verify(cmd, args.out, runs=args.runs, envelope=env, use_rust=use_rust)


def _dispatch(args: argparse.Namespace) -> dict[str, Any]:
    """Dispatch parsed CLI subcommand to library implementation."""
    use_rust = not bool(getattr(args, "no_rust", False))
    handlers = {
        "doctor": lambda _a, ur: doctor(use_rust=ur),
        "verify-replay": _handle_verify,
        "bisect": _handle_bisect,
        "ablate": _handle_ablate,
        "lint-durable": _handle_lint,
        "fault-inject": lambda a, ur: fault_inject_bundle(a.bundle_dir, use_rust=ur),
        "seal-and-verify": _handle_seal,
    }
    handler = handlers.get(str(args.subcommand))
    if handler is None:
        raise ValueError(f"Unknown subcommand: {args.subcommand}")
    return handler(args, use_rust)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        result = _dispatch(args)
    except Exception as exc:
        err = {"ok": False, "error": str(exc)}
        print(json.dumps(err, sort_keys=True), file=sys.stderr)
        return 1
    if getattr(args, "json", False):
        print(json.dumps(result, sort_keys=True))
    else:
        print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result.get("verdict", "WHITE") == "WHITE" else 2


if __name__ == "__main__":
    raise SystemExit(main())
