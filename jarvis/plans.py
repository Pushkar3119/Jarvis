"""A preview and an operation held until the user approves it."""

from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class Proposal:
    prompt: str
    perform: Callable[[], str]
    declined_message: str
    moves: tuple[tuple[str, str], ...] = ()
