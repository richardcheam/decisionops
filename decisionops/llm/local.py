"""Compatibility import for the original Ollama model interface."""

from decisionops.llm.model import ChatModel as LocalModel

__all__ = ["LocalModel"]
