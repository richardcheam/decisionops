"""The photo reader's model chain: Pixtral, then a second Bedrock vision model, then the "retrying" state.

Same pattern as the Copilot's chain (`chat/fallback.py`). If a vision model cannot answer (unavailable, throttled, refused by the spend ledger,
a reply that does not parse or has the wrong shape), the same image goes to the next model. If every model fails the call raises, and the
photo stays in its retry wait ("Reading the photo, retrying (model busy)"), as it did with one model. A fallback reading is never trusted
more than the first: it goes through the same validation, the same confidence threshold, and it stays a labelled "model-read" finding.

After a call, `model` is the model that read the photo, `failed` the models that did not, so the finding records, the evidence card and the
trace say who read it. Nothing here chooses an action.
"""


class VisionChain:
    def __init__(self, models):
        if not models:
            raise ValueError("A model chain needs at least one model")
        self.models = list(models)
        self.answered = None
        self.failed = ()
        self.last_failure = None

    @property
    def model(self):
        """The model that read the photo, or the first one before any call (and after a failed one)."""
        return self.answered or self.models[0].model

    def extract_image_json(self, *args, **kwargs):
        failed, error = [], None
        self.answered, self.last_failure = None, None
        for candidate in self.models:
            try:
                result = candidate.extract_image_json(*args, **kwargs)
                if not (
                    isinstance(result, dict)
                    and set(result) == {"findings"}
                    and isinstance(result["findings"], list)
                ):
                    raise ValueError("Unexpected visual reading")
            except Exception as problem:  # any failure moves on to the next model
                error = problem
                failed.append(candidate.model)
                self.last_failure = getattr(candidate, "last_failure", None) or self.last_failure
                continue
            self.answered, self.failed = candidate.model, tuple(failed)
            return result
        self.failed = tuple(failed)
        raise error
