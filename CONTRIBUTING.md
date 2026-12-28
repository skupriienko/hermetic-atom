# Contributing

Thank you for contributing to `hermetic-atom`!

## Development Setup

```bash
pip install -e ".[dev]"
cargo build --manifest-path rust/Cargo.toml --release
```

## Standards

- Zero third-party runtime dependencies in `[project].dependencies`.
- Pure Safe Rust (`#![forbid(unsafe_code)]`) with zero external crates.
- All 5 test tiers (`unit`, `integration`, `property`, `fuzz`, FMEA Poka-Yoke) must pass under `pytest -W error`.
- `ruff check src tests` and `mypy --strict src/hermetic_atom` must pass with zero issues.
- `cargo test` and `cargo clippy -- -D warnings` must pass with zero warnings.
- Never commit build artifacts, caches, or local filesystem paths.
