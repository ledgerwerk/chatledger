"""Chatledger: durable local-first LLM conversations."""

try:
    from chatledger._version import __version__
except ModuleNotFoundError as exc:
    if exc.name != "chatledger._version":
        raise
    __version__ = "0.0.0+unknown"

__all__ = ["__version__"]
