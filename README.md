# hermetic-atom

[![Version: 0.1.0](https://img.shields.io/badge/version-0.1.0-blue.svg)](pyproject.toml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)
[![Dependencies: Zero](https://img.shields.io/badge/dependencies-0%20(pure%20stdlib)-10b981.svg)](#installation)
[![Rust: Safe Core](https://img.shields.io/badge/rust-%23!%5Bforbid(unsafe__code)%5D-orange.svg)](docs/ARCHITECTURE.md)
[![Types: Mypy Strict](https://img.shields.io/badge/types-mypy%20strict-blue.svg)](https://mypy-lang.org/)
[![MCP: Stdio](https://img.shields.io/badge/MCP-stdio%20JSON--RPC%202.0-6366f1.svg)](#cli--stdio-mcp-reference)

## About

`hermetic-atom` is a zero-dependency Python 3.10+ and Pure Safe Rust (`#![forbid(unsafe_code)]`) systems reliability suite for deterministic execution, entropy leak attribution, and crash-safe persistence.

- **Mathematical Invariant**: Guarantees bit-exact 7-coordinate hermetic replay (`clock`, `rng_seed`, `env`, `locale`, `fs_order`, `argv`, `stdin`) with `O(log N)` Merkle bisection to `(event_index, byte_offset)`, plus crash-only atomic WAL persistence proving `State(recover(k)) in {S_0, S_1}` across all syscall cutpoints `k = 0..K`.
- **GREEN & BLUE Modules**:
  - **GREEN** (`hermetic_atom.hermetic_bisect`): 7-coordinate `HermeticEnvelope`, length-delimited Merkle event tapes, `O(log N)` `bisect_tapes`, and single-coordinate `ablate_ambient`.
  - **BLUE** (`hermetic_atom.crash_atom`, `hermetic_atom.pipeline`, `hermetic_atom.contracts`, `hermetic_atom.mcp_server`): Static AST durable-write borrow-checker (`lint_durable_source`), `AtomicTxn` WAL (`st_dev` + pre-rename SHA-256 + `fsync` + `os.replace`), `fault_inject_bundle`, unified `seal_and_verify` pipeline, and Stdio MCP server.
- **Topics**: `atomic-transactions`, `crash-only`, `deterministic`, `deterministic-replay`, `formal-verification`, `fsync`, `hermetic-builds`, `mcp`, `merkle-bisect`, `model-context-protocol`, `python`, `reproducibility`, `rust`, `static-analysis`, `zero-dependency`.

**`hermetic-atom`** is a zero-dependency Python `3.10+` and Pure Safe Rust (`#![forbid(unsafe_code)]`) systems-reliability suite combining a **7-coordinate hermetic replay & `O(log N)` Merkle first-byte divergence bisector** with a **static AST durable-write borrow-checker and crash-only `AtomicTxn` WAL filesystem transaction barrier**, exposed via CLI, `@invariant_contract` / `@rule_contract` decorators, and a 7-tool Stdio JSON-RPC 2.0 MCP server.

---

## The Problem: Silent Entropy Leaks and Torn Filesystem Writes

Production build pipelines, AI agent harnesses, and local persistence engines fail in two recurring ways that surface only in CI or after a hard crash:

1. **Ambient non-determinism:** Uncontrolled `clock`, `rng_seed`, `env`, `locale`, `fs_order`, `argv`, or `stdin` inputs cause runs to diverge silently. Without a length-delimited Merkle event tape, engineers bisect gigabytes of logs manually to find the first divergent byte.
2. **Partial / torn durable writes:** Bare `open(..., "w")` or `Path.write_text()` calls truncate target files in place. Missing same-mount `st_dev` verification, `fsync()` on the temporary file, atomic `os.replace()`, or parent-directory `fsync()` leaves corrupted or 0-byte state after a `kill -9` or power loss.

```text
  Command + 7-Coord HermeticEnvelope (clock, rng_seed, env, locale, fs_order, argv, stdin)
                                     |
                                     v
  [GREEN: hermetic_bisect] Isolated Run x N -> Length-Delimited Merkle Event Tapes
                                     |
           +-------------------------+-------------------------+
           v (bit-exact)                                       v (diverged)
  Reproducibility Cert                            O(log N) bisect_tapes() + ablate_ambient()
           |                                      -> (event_index, byte_offset, 64B hex witness)
           v
  [BLUE: crash_atom + pipeline] lint_durable_source() (AST) -> AtomicTxn WAL
           |  (same-mount st_dev + pre-rename SHA-256 + file fsync + os.replace + dir fsync)
           v
  fault_inject_bundle(): State(recover(k)) in {S_0, S_1} for all syscall cutpoints k = 0..K
```

---

## Quickstart

### CLI (`seal-and-verify`, `verify-replay`, `bisect`, `lint-durable`)

```bash
# Check Python runtime and Pure Safe Rust worker health
hermetic-atom doctor --json

# Verify bit-exact 7-coordinate replay
hermetic-atom verify-replay --runs 2 --epoch 1700000000 --seed 0 -- python3 my_script.py --json

# Bisect two divergent Merkle event tapes in O(log N) probes
hermetic-atom bisect tape_a.jsonl tape_b.jsonl --json

# Attribute entropy leaks via single-coordinate ambient ablation
hermetic-atom ablate -- python3 my_script.py --json

# Statically audit Python sources for bare durable writes
hermetic-atom lint-durable src/ --json

# Verify crash-only recovery across all syscall cutpoints
hermetic-atom fault-inject ./bundle_dir --json

# Run the unified hermetic replay + atomic commit pipeline
hermetic-atom seal-and-verify --out ./sealed_out -- python3 my_script.py --json
```

Pass `--no-rust` to force the 1:1 pure-Python fallback implementation.

### Python Contract Decorators (`hermetic_atom.contracts`)

```python
from hermetic_atom.contracts import invariant_contract, rule_contract

@invariant_contract(name="deterministic_transform")
def transform(payload: dict[str, int]) -> dict[str, int]:
    return {k: payload[k] * 2 for k in sorted(payload)}

@rule_contract(name="atomic_durable_commit")
def commit_state(target_dir: str, data: bytes) -> str:
    # Persist exclusively through AtomicTxn WAL (same-mount st_dev + fsync + os.replace)
    ...
```

---

## Installation

`hermetic-atom` requires Python `>= 3.10` with **zero third-party runtime dependencies** (`dependencies = []`).

```bash
# Editable install with dev & verification dependencies
pip install -e ".[dev]"

# Optional: build the Pure Safe Rust worker (#![forbid(unsafe_code)])
cargo build --manifest-path rust/Cargo.toml --release
```

---

## CLI & Stdio MCP Reference

| CLI Subcommand | Purpose |
| :--- | :--- |
| `hermetic-atom doctor --json` | Inspect runtime environment, Rust worker availability, and fallback parity |
| `hermetic-atom verify-replay` | Execute target command under a 7-coordinate `HermeticEnvelope` and verify bit-exact output |
| `hermetic-atom bisect <a.jsonl> <b.jsonl>` | `O(log N)` Merkle bisection to `(event_index, byte_offset)` with 64-byte hex witness |
| `hermetic-atom ablate` | Single-coordinate ambient ablation to pinpoint entropy leak source |
| `hermetic-atom lint-durable <path>` | Static AST durable-write borrow-checker under deterministic `durable_globs` rules |
| `hermetic-atom fault-inject <bundle>` | Verify `State(recover(k)) in {S_0, S_1}` across syscall cutpoints `k = 0..K` |
| `hermetic-atom seal-and-verify --out <dir>` | Unified replay verification + atomic `AtomicTxn` WAL bundle commit |

### Stdio MCP Server (`hermetic-atom-mcp`)

```bash
hermetic-atom-mcp --self-test
```

Exposes 7 JSON-RPC 2.0 tools over stdio (`<= 4 MiB` stdin line guard, `<= 8000` char wire ceiling):

1. `hermetic_atom_verify_replay`
2. `hermetic_atom_bisect_tapes`
3. `hermetic_atom_ablate_ambient`
4. `hermetic_atom_lint_durable_ast`
5. `hermetic_atom_fault_inject_txn`
6. `hermetic_atom_seal_and_verify`
7. `hermetic_atom_doctor`

---

## Competitive Comparison Matrix

| Capability | `hermetic-atom` | Mozilla `rr` | `dettrace` / `Hermit` | `Bazel` Sandbox | `ALICE` (OSDI '14) | `google/renameio` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| 7-coordinate hermetic envelope | Yes | Record-only | Syscall intercept | Build sandbox | No | No |
| `O(log N)` Merkle tape bisection | Yes (Safe Rust) | Reverse GDB | No | No | No | No |
| Single-coordinate ambient ablation | Yes | No | No | No | No | No |
| Static AST durable-write linter | Yes (`lint_durable_source`) | No | No | No | No | No |
| Crash-only `AtomicTxn` WAL + cutpoints | Yes (`k = 0..K`) | No | No | No | Trace checker | Atomicity only |
| Runtime dependencies | `0` (Python stdlib) | Linux x86/arm + GDB | Linux `ptrace`/Reverie | JVM + build graph | Research tracer | Go package |
| Stdio MCP server (7 tools) | Built-in | No | No | No | No | No |

---

## When NOT to Use `hermetic-atom`

- **Native C/C++/Rust instruction-level reverse debugging:** Use **Mozilla `rr`** when you need GDB-level reverse execution of multithreaded Linux binaries.
- **Full kernel `ptrace` syscall determinization of arbitrary ELF executables:** Use **`dettrace`** or **Meta `Hermit`** (Reverie) for low-level `cpuid`, futex, and thread-interleaving control.
- **Multi-language remote-cached monorepo builds:** Use **`Bazel`** for distributed build graphs, remote caching, and cross-language sandboxing.
- **Exhaustive OS filesystem-model exploration across ext3/ext4/btrfs/XFS:** Use **`ALICE`** (Pillai et al., OSDI 2014) to analyze arbitrary application persistence protocols across multiple abstract persistence models.
- **Simple non-durable Go temp-file replacement:** Use **`google/renameio`** when Go atomicity without strict `fsync` durability suffices.

---

## Architecture & Verification

- [Architecture Specification](docs/ARCHITECTURE.md) — `GREEN`/`BLUE` module responsibilities, 7-coordinate hermetic envelope, `O(log N)` Merkle bisection, `AtomicTxn` WAL invariants, Rust-vs-Python parity, wire bounds (`4 MiB` stdin, `8000`-char MCP cap), and AIAG-VDA FMEA table
- [Competitive Research](docs/COMPETITIVE_RESEARCH.md) — primary literature (OSDI 2014 `ALICE`, HotOS 2003 Crash-Only Software), competitor profiles, multi-dimensional matrix, and honest scope boundaries

Verify locally:

```bash
pytest -q
cargo test --manifest-path rust/Cargo.toml
```

---

## License

Licensed under **Apache-2.0**. See [LICENSE](LICENSE).
