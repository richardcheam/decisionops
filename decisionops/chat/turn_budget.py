"""A fixed budget for one Copilot turn: specialist calls, estimated model cost and wall-clock time.

The supervisor may call at most `MAX_CALLS` specialists in a turn, whether the first plan or a
follow-up the model asked for. The money limit is an upper bound computed from the price list and the
size of each request (the real charge is never higher), and a deadline stops the loop before the person
waits too long. When something runs out the turn answers with what it found and says what it did not
check; nothing is retried and nothing is started later.
"""

from time import monotonic

MAX_CALLS = 4
MAX_USD = 0.01  # per turn, for the router, the follow-up questions and the reply together
DEADLINE_SECONDS = 20.0
# Time kept back for the reply: a follow-up read is skipped when less than this is left. It is the p95
# latency of the reply call measured in `results/copilot/m19-c-models/` (set from that run, see docs/evaluation.md).
REPLY_RESERVE_SECONDS = 3.0
LOOP_OUTPUT_TOKENS = 60
REPLY_OUTPUT_TOKENS = 300


def _prices(model):
    try:
        from decisionops import runtime_config
        from decisionops.llm.spend import model_catalog

        catalog = model_catalog(runtime_config.CONFIG_DIR / "model_costs.toml")
        price = catalog["models"][model]
        return float(price["input"]) / catalog["tokens_per_unit"], float(price["output"]) / catalog[
            "tokens_per_unit"
        ]
    except Exception:
        return 0.0, 0.0  # an unpriced local model costs nothing


class TurnBudget:
    def __init__(
        self,
        model=None,
        *,
        max_calls=MAX_CALLS,
        max_usd=MAX_USD,
        deadline=DEADLINE_SECONDS,
        reply_reserve=REPLY_RESERVE_SECONDS,
        clock=monotonic,
    ):
        self.max_calls, self.max_usd, self.deadline = max_calls, max_usd, deadline
        self.reply_reserve = reply_reserve
        self.clock, self.started = clock, clock()
        self.calls = 0
        self.spent = 0.0
        self.input_price, self.output_price = _prices(model)
        self.stopped = None  # "calls" | "cost" | "time" once something ran out
        self.not_checked = []

    def estimate(self, payload_chars, output_tokens):
        """An upper bound for one model call (about 3 characters per token on the way in)."""
        return (payload_chars / 3 + 400) * self.input_price + output_tokens * self.output_price

    def time_left(self):
        return self.deadline - (self.clock() - self.started)

    def can_call_specialist(self, follow_up=False):
        """A follow-up must leave the reply its time; the first plan only needs the deadline not to have passed."""
        if self.calls >= self.max_calls:
            self.stopped = self.stopped or "calls"
            return False
        if self.time_left() <= (self.reply_reserve if follow_up else 0):
            self.stopped = self.stopped or "time"
            return False
        return True

    def can_ask_model(self, payload_chars, output_tokens=LOOP_OUTPUT_TOKENS):
        """Whether one more follow-up question fits, leaving room for the reply."""
        cost = self.estimate(payload_chars, output_tokens)
        reserve = self.estimate(2000, REPLY_OUTPUT_TOKENS)
        if self.spent + cost + reserve > self.max_usd:
            self.stopped = self.stopped or "cost"
            return False
        if self.time_left() <= self.reply_reserve:
            self.stopped = self.stopped or "time"
            return False
        return True

    def charge_model(self, payload_chars, output_tokens):
        self.spent += self.estimate(payload_chars, output_tokens)

    def specialist_called(self):
        self.calls += 1

    def skip(self, label):
        """Something the turn wanted to read and did not."""
        if label not in self.not_checked:
            self.not_checked.append(label)

    def summary(self):
        return {
            "specialist_calls": self.calls,
            "max_specialist_calls": self.max_calls,
            "estimated_usd": round(self.spent, 6),
            "max_usd": self.max_usd,
            "stopped_by": self.stopped,
            "not_checked": list(self.not_checked),
        }
