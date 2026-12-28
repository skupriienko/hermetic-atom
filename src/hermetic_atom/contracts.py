"""Generic invariant and rule contract decorators for hermetic-atom."""

from __future__ import annotations

import functools
from collections.abc import Callable
from typing import Any, ParamSpec, TypeVar

P = ParamSpec("P")
R = TypeVar("R")


class ContractError(RuntimeError):
    """Raised when a bound invariant or rule contract fails."""


def invariant_contract(
    name: str,
    *,
    predicate: Callable[[Any], bool] | None = None,
) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """Bind a runtime post-condition invariant to a function or method."""

    def decorator(fn: Callable[P, R]) -> Callable[P, R]:
        @functools.wraps(fn)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            result = fn(*args, **kwargs)
            if predicate is not None and not predicate(result):
                raise ContractError(f"Invariant contract violated: {name}")
            return result

        wrapper.__contract_kind__ = "invariant"  # type: ignore[attr-defined]
        wrapper.__contract_name__ = name  # type: ignore[attr-defined]
        return wrapper

    return decorator


def rule_contract(
    name: str,
    *,
    precondition: Callable[..., bool] | None = None,
) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """Bind a normative pre-condition rule contract to a function or method."""

    def decorator(fn: Callable[P, R]) -> Callable[P, R]:
        @functools.wraps(fn)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            if precondition is not None and not precondition(*args, **kwargs):
                raise ContractError(f"Rule contract violated: {name}")
            return fn(*args, **kwargs)

        wrapper.__contract_kind__ = "rule"  # type: ignore[attr-defined]
        wrapper.__contract_name__ = name  # type: ignore[attr-defined]
        return wrapper

    return decorator
