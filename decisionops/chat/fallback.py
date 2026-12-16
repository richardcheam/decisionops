"""The Copilot's model chain: Devstral, then Nova Micro, then the fixed wording.

The Copilot asks its first model; if that call fails for any reason (unavailable, throttled, refused by the spend ledger or the turn budget,
a reply that does not parse), the same request goes to the next model; if every model fails, the call raises and the Copilot answers with
its fixed wording and rules router, as it always did without a model. Every answer, from any model, still goes through the same fact check
(`chat/grounding.verify`): a fallback model is never trusted more than the first. Nothing here chooses an action.

`answered_by()` tells which model wrote the last answer in the current request, for the activity panel and the trace.
"""

from contextvars import ContextVar

_answered = ContextVar("copilot_answered_by", default=None)
_failed = ContextVar("copilot_failed_models", default=())


def answered_by():
    """(model that answered the last call in this request or None, models tried before it that failed)."""
    return _answered.get(), _failed.get()


def reset():
    _answered.set(None)
    _failed.set(())


class FallbackModel:
    """Behaves like one chat model for the Copilot; tries `models` in order."""

    def __init__(self, models):
        if not models:
            raise ValueError("A model chain needs at least one model")
        self.models = list(models)
        self.model = self.models[0].model  # the name the Copilot prices and picks its loop mode by

    def extract_json(self, *args, **kwargs):
        failed = []
        error = None
        for candidate in self.models:
            try:
                result = candidate.extract_json(*args, **kwargs)
            except Exception as problem:  # any failure moves on to the next model
                error = problem
                failed.append(candidate.model)
                continue
            _answered.set(candidate.model)
            _failed.set(tuple(failed))
            return result
        _answered.set(None)
        _failed.set(tuple(failed))
        raise error
