# Changelog

All notable changes to this project will be documented in this file.

## [0.1.0] - 2026-12-28

### Added
- 7-coordinate user-space hermetic execution envelope (`clock`, `rng_seed`, `env`, `locale`, `fs_order`, `argv`, `stdin`) with isolated replay workspaces.
- Length-delimited Merkle event-tape chaining and `O(log N)` first-byte divergence bisector with 64-byte hex context window witness (`<= 8000` char wire ceiling).
- 7-coordinate Taguchi single-factor ambient ablation driver for causal entropy-leak attribution.
- Static Python AST durable-write borrow-checker (`lint-durable`) with `durable_globs` rules and keyword `mode="w"` detection.
- Crash-only `AtomicTxn` multi-file SHA-256 WAL barrier with same-mount `st_dev` guard, pre-rename digest check, and deterministic cut-point fault injector (`k = 0..K`).
- Unified `seal-and-verify` pipeline, Pure Safe Rust worker (`#![forbid(unsafe_code)]`) with `--no-rust` 1:1 Python fallback, CLI (`hermetic-atom`), and 7-tool Stdio MCP server (`hermetic-atom-mcp`).
