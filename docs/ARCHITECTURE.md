# Architecture: hermetic-atom

This document specifies the internal architecture, `GREEN`/`BLUE` module boundaries, 7-coordinate hermetic replay envelope, `O(log N)` Merkle first-byte divergence bisection, static AST durable-write borrow-checker, crash-only `AtomicTxn` write-ahead log (WAL) invariants, Rust-vs-Python 1:1 parity contract, stdio wire bounds, and AIAG-VDA Failure Mode and Effects Analysis (FMEA) for `hermetic-atom` (`v0.1.0`).

---

## 1. Dual-Plane System Architecture

`hermetic-atom` separates high-level orchestration, AST analysis, and MCP serving in **zero-dependency Python (`>=3.10`, `dependencies = []`)** from hot-path cryptographic hashing, Merkle bisection, and WAL cutpoint simulation in **Pure Safe Rust (`#![forbid(unsafe_code)]`, zero external crates)**:

```text
  Caller (CLI: hermetic-atom | Stdio MCP: hermetic-atom-mcp | Python @contracts)
                                        |
                                        v
  [Stage 1] Input & Wire Boundary Guards (cli.py / mcp_server.py)
            - <= 4 MiB stdin line ceiling on Stdio JSON-RPC 2.0
            - <= 8,000 char wire ceiling on serialized MCP tool outputs
                                        |
        +-------------------------------+-------------------------------+
        v                                                               v
  [GREEN] hermetic_bisect.py                                [BLUE] crash_atom.py
  - 7-coordinate HermeticEnvelope                           - lint_durable_source() (AST)
    (clock, rng_seed, env, locale,                            flags bare open("w") / write_text()
     fs_order, argv, stdin)                                   against durable_globs rules
  - Length-delimited Merkle event tapes                     - AtomicTxn WAL:
  - bisect_tapes(): O(log N) to                               same-mount st_dev check
    (event_index, byte_offset) + 64B hex witness              pre-rename SHA-256 verification
  - ablate_ambient(): single-coord entropy attribution        file fsync -> os.replace -> dir fsync
                                                            - fault_inject_bundle():
        |                                                     State(recover(k)) in {S_0, S_1}
        +-------------------------------+---------------------+
                                        v
  [Stage 2] pipeline.py — seal_and_verify() (Unified End-to-End Commit)
            - Executes command hermetically, verifies bit-exact replay
            - Commits certificate, event tape, and output bundle via AtomicTxn
                                        |
                                        v
  [Stage 3] rust_bridge.py <-> rust/src/ (#![forbid(unsafe_code)], 0 crates)
            - merkle_bisect.rs : O(log N) Merkle tape bisection
            - wal_cutpoint.rs  : Syscall cutpoint recovery verifier (k = 0..K)
            - sha256.rs        : Pure Safe Rust FIPS 180-4 SHA-256
            - main.rs          : Persistent JSON-over-stdio worker (1:1 Python fallback)
```

---

## 2. Module Inventory (`src/hermetic_atom/` & `rust/src/`)

| Plane / Tier | Module | Key Symbols & Responsibilities |
| :--- | :--- | :--- |
| **GREEN** | `src/hermetic_atom/hermetic_bisect.py` | `HermeticEnvelope` (7 coordinates), length-delimited Merkle event-tape recording, `bisect_tapes()` (`O(log N)` divergence localization), `ablate_ambient()` (single-coordinate entropy leak attribution). |
| **BLUE** | `src/hermetic_atom/crash_atom.py` | `lint_durable_source()` (static AST durable-write borrow-checker under `durable_globs`), `AtomicTxn` WAL (`st_dev`, pre-rename SHA-256, `fsync`, `os.replace`, directory `fsync`), `fault_inject_bundle()` (`k = 0..K` cutpoint verifier). |
| **BLUE** | `src/hermetic_atom/pipeline.py` | `seal_and_verify()` — runs target command inside `HermeticEnvelope`, verifies bit-exact reproducibility, and commits certificate + event tape + output bundle atomically via `AtomicTxn`. |
| **BLUE** | `src/hermetic_atom/contracts.py` | `@invariant_contract` and `@rule_contract` decorators binding reproducibility and crash-only persistence invariants directly to Python callables. |
| **BLUE** | `src/hermetic_atom/mcp_server.py` | 7-tool Stdio JSON-RPC 2.0 MCP server (`hermetic-atom-mcp --self-test`) enforcing `<= 4 MiB` stdin guard and `<= 8000` char output ceiling. |
| **Shared** | `src/hermetic_atom/cli.py` | `hermetic-atom` CLI (`doctor`, `verify-replay`, `bisect`, `ablate`, `lint-durable`, `fault-inject`, `seal-and-verify`, `--no-rust`, `--json`). |
| **Shared** | `src/hermetic_atom/rust_bridge.py` | Subprocess bridge to the compiled Rust worker binary with automatic 1:1 pure-Python fallback (`--no-rust`). |
| **Rust Core** | `rust/src/main.rs` | Entrypoint for the `#![forbid(unsafe_code)]`, zero-dependency stdio worker. |
| **Rust Core** | `rust/src/merkle_bisect.rs` | Safe Rust `O(log N)` Merkle event-tape bisection returning `(event_index, byte_offset)` and 64-byte hex witness. |
| **Rust Core** | `rust/src/wal_cutpoint.rs` | Safe Rust cutpoint recovery verifier asserting `State(recover(k)) in {S_0, S_1}` across `k = 0..K`. |
| **Rust Core** | `rust/src/sha256.rs` | Zero-crate FIPS 180-4 SHA-256 implementation guaranteeing identical digests with Python `hashlib.sha256`. |

---

## 3. Formal Invariants

### 3.1 7-Coordinate Hermetic Replay (`HermeticEnvelope`)

Every replayed process is pinned along seven explicit ambient coordinates:

```text
  E = (clock, rng_seed, env, locale, fs_order, argv, stdin)
```

For any deterministic target command `P`, two executions under identical `E` must emit identical length-delimited Merkle event tapes `T_1, T_2` (`root(T_1) == root(T_2)`). When `root(T_1) != root(T_2)`:

1. **`bisect_tapes(T_1, T_2)`** executes in `O(log N)` comparisons to locate the exact first divergent `(event_index, byte_offset)` together with a 64-byte hex witness.
2. **`ablate_ambient()`** flips one coordinate at a time while holding the other six fixed to isolate which ambient source leaked entropy into the run.

### 3.2 Crash-Only `AtomicTxn` WAL Invariant

Every committed bundle must satisfy the Candea–Fox crash-only invariant (`Stop = Crash`, `Start = Recover`):

```text
  forall k in {0, 1, ..., K}:   State(recover(k)) in {S_0, S_1}
```

where `S_0` is the complete pre-transaction state, `S_1` is the complete post-transaction state, and `k` enumerates every syscall cutpoint during staging, file `fsync()`, pre-rename SHA-256 verification, atomic `os.replace()`, and parent-directory `fsync()`. Cross-device renames are rejected up front via explicit `st_dev` equality checks.

---

## 4. Rust-vs-Python Parity & Wire Bounds

- **1:1 Parity Contract:** Passing `--no-rust` to the CLI (or running when the compiled binary in `src/hermetic_atom/_bin/` is absent) routes execution to pure-Python implementations in `hermetic_bisect.py` and `crash_atom.py`. Test suites assert bit-identical SHA-256 digests, `(event_index, byte_offset)` witnesses, and cutpoint verdicts across both planes.
- **Stdin Guard (`<= 4 MiB`):** `mcp_server.py` rejects oversized JSON-RPC request frames above 4 MiB before deserialization.
- **Wire Output Ceiling (`<= 8,000` chars):** Serialized MCP tool responses are bounded to `8,000` characters so host coding-agent harnesses never silently truncate tool receipts.

---

## 5. Verification Pyramid (`tests/`)

| Directory | Purpose |
| :--- | :--- |
| `tests/unit/` | Unit coverage for `HermeticEnvelope`, `bisect_tapes`, `ablate_ambient`, `lint_durable_source`, `AtomicTxn`, and `sha256.rs` parity |
| `tests/integration/` | End-to-end `seal-and-verify`, CLI JSON modes, and `hermetic-atom-mcp --self-test` |
| `tests/property/` | Hypothesis property tests checking Merkle bisection minimality and cutpoint recovery invariants |
| `tests/fuzz/` | Robustness testing against malformed event tapes and oversized/hostile inputs |
| `tests/fmea/` | Targeted verification of each failure mode documented in the FMEA table below |

---

## 6. AIAG-VDA Failure Mode & Effects Analysis (FMEA)

| Failure Mode | Potential Effect | Root Cause | Severity | Mitigation | Verification |
| :--- | :--- | :--- | :--- | :--- | :--- |
| Cross-device `EXDEV` rename | Torn or failed atomic commit | Temp dir on different mount than target | High | Pre-rename `st_dev` equality check in `AtomicTxn` | `tests/fmea/` + unit tests |
| Missing parent-dir `fsync()` | Lost rename or 0-byte file after crash | Directory metadata left in RAM cache | Critical | Explicit file `fsync` -> `os.replace` -> dir `fsync` | `fault_inject_bundle()` (`k = 0..K`) |
| Bare durable write in app code | In-place truncation on crash | Direct `open(..., "w")` / `write_text()` | High | Static AST borrow-checker (`lint_durable_source`) | `tests/unit/` AST rules |
| Corrupted staging payload | Commits bad bytes over `S_0` | Bit flip or truncated write before rename | Critical | Pre-rename SHA-256 verification before `os.replace` | `tests/fmea/` tamper tests |
| Unattributed entropy leak | Flaky CI / non-reproducible build | Hidden `clock`/`env`/`rng_seed`/`fs_order` | High | 7-coord `HermeticEnvelope` + `ablate_ambient()` | `verify-replay` + `ablate` tests |
| Rust/Python digest mismatch | Divergent bisection or receipt | Hashing bug in `sha256.rs` or bridge | Critical | Shared FIPS 180-4 vectors across both planes | `tests/unit/` parity suite |
| Oversized MCP payload | Memory spike or silent truncation | Unbounded stdin or output | High | `<= 4 MiB` stdin guard & `<= 8000` char cap | `mcp_server.py` self-test |

---

## 7. Related Documentation

- [README](../README.md) — overview, quickstart, CLI/MCP reference, and competitive matrix
- [Competitive Research](COMPETITIVE_RESEARCH.md) — primary systems literature (`ALICE`, Crash-Only Software), competitor profiles, and trade-offs
