# hermetic-atom

Hermetic First-Byte Divergence Bisector & Crash-Only Atomic Filesystem Transaction Barrier.

`hermetic-atom` is a zero-dependency Python 3.10+ and Pure Safe Rust (`#![forbid(unsafe_code)]`) systems reliability suite uniting:
- **Hermetic Replay & `O(log N)` Merkle Bisection**: Executes commands inside a 7-coordinate hermetic envelope (`clock`, `rng_seed`, `env`, `locale`, `fs_order`, `argv`, `stdin`) in isolated workspaces, records length-delimited Merkle event tapes, bisects any divergence in `O(log N)` probes to the exact `(event_index, byte_offset)` with a 64-byte hex witness, and performs single-coordinate ambient ablation to attribute entropy leaks.
- **Static AST Durable-Write Borrow-Checker & Crash-Only `AtomicTxn` WAL**: Audits Python sources for bare `open(..., "w")` / `open(..., mode="w")` / `write_text()` on durable paths under deterministic `durable_globs` rules, enforces same-mount `st_dev` + pre-rename SHA-256 verification + `fsync` + `os.replace` + directory `fsync`, and verifies `State(recover(k)) in {S_0, S_1}` across all syscall cutpoints `k = 0..K`.
- **Unified `seal-and-verify` Pipeline**: Runs a target command in the hermetic envelope, verifies bit-exact reproducibility, and commits the resulting certificate, event tape, and output bundle atomically through `AtomicTxn`.

## Installation

```bash
pip install -e ".[dev]"
cargo build --manifest-path rust/Cargo.toml --release
```

## CLI Usage

```bash
hermetic-atom doctor --json
hermetic-atom verify-replay --runs 2 --epoch 1700000000 --seed 0 -- python3 my_script.py --json
hermetic-atom bisect tape_a.jsonl tape_b.jsonl --json
hermetic-atom ablate -- python3 my_script.py --json
hermetic-atom lint-durable src/ --json
hermetic-atom fault-inject ./bundle_dir --json
hermetic-atom seal-and-verify --out ./sealed_out -- python3 my_script.py --json
```

Pass `--no-rust` to force the 1:1 pure-Python fallback implementation.

## Contract Decorators

`hermetic_atom.contracts` provides `@invariant_contract` and `@rule_contract` decorators for binding bit-reproducibility and crash-only persistence invariants to functions.

## Stdio MCP Server

```bash
hermetic-atom-mcp --self-test
```

Exposes 7 JSON-RPC 2.0 tools over stdio (`<= 4 MiB` stdin guard, `<= 8000` char wire ceiling):
- `hermetic_atom_verify_replay`
- `hermetic_atom_bisect_tapes`
- `hermetic_atom_ablate_ambient`
- `hermetic_atom_lint_durable_ast`
- `hermetic_atom_fault_inject_txn`
- `hermetic_atom_seal_and_verify`
- `hermetic_atom_doctor`

## License

Apache-2.0
