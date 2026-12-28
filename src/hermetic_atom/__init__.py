"""Hermetic first-byte divergence bisector and crash-only atomic transaction barrier."""

from __future__ import annotations

from hermetic_atom.contracts import ContractError, invariant_contract, rule_contract
from hermetic_atom.crash_atom import (
    AtomicTxn,
    DurableViolation,
    PreRenameIntegrityError,
    SimulatedCrashError,
    fault_inject_bundle,
    lint_durable_path,
    lint_durable_source,
    recover_bundle,
)
from hermetic_atom.hermetic_bisect import (
    COORDINATES,
    HermeticEnvelope,
    ablate_ambient,
    bisect_tapes,
    load_tape_jsonl,
    run_in_envelope,
    verify_replay,
)
from hermetic_atom.pipeline import doctor, seal_and_verify

__version__ = "0.1.0"

__all__ = [
    "COORDINATES",
    "AtomicTxn",
    "ContractError",
    "DurableViolation",
    "HermeticEnvelope",
    "PreRenameIntegrityError",
    "SimulatedCrashError",
    "__version__",
    "ablate_ambient",
    "bisect_tapes",
    "doctor",
    "fault_inject_bundle",
    "invariant_contract",
    "lint_durable_path",
    "lint_durable_source",
    "load_tape_jsonl",
    "recover_bundle",
    "rule_contract",
    "run_in_envelope",
    "seal_and_verify",
    "verify_replay",
]
