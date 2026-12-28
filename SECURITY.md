# Security Policy

## Reporting a Vulnerability

Please do not open public issues for security vulnerabilities.
Report privately via GitHub Security Advisories for this repository.

## Security Guarantees

- Zero third-party Python runtime dependencies (`dependencies = []`).
- Pure Safe Rust (`#![forbid(unsafe_code)]`) with zero external crates.
- Strict input bounds (`<= 4 MiB` stdin/payload guard) across CLI, Rust worker, and Stdio MCP.
- Explicit subprocess boundaries (`shell=False`, `stdin=DEVNULL` or bounded pipe, explicit timeout).
- Same-mount `st_dev` check and pre-rename constant-time SHA-256 verification before `os.replace`.
