"""Durable per-run reservation ledger for metered model requests."""

from decimal import Decimal
from pathlib import Path
import sqlite3
import tomllib

NANODOLLARS = 1_000_000_000


def model_catalog(path):
    with Path(path).open("rb") as stream:
        return tomllib.load(stream)


def charge_nanos(catalog, model, input_tokens, output_tokens):
    if any(type(value) is not int or value < 0 for value in (input_tokens, output_tokens)):
        raise ValueError("Provide nonnegative integer token counts")
    price = catalog["models"][model]
    unit = Decimal(NANODOLLARS) / catalog["tokens_per_unit"]
    charges = {
        "input": Decimal(price["input"]) * input_tokens * unit,
        "output": Decimal(price["output"]) * output_tokens * unit,
    }
    if any(not amount.is_finite() or amount < 0 or amount % 1 for amount in charges.values()):
        raise ValueError("Price must be representable in integer nanodollars")
    return {key: int(amount) for key, amount in charges.items()}


class SpendLimit(ValueError):
    """The request could exceed the remaining run budget."""


class RunSpend:
    """Reserve before dispatch. Failed or uncertain requests retain their reservation."""

    def __init__(self, path, cap_usd):
        cap = Decimal(str(cap_usd)) * NANODOLLARS
        if not cap.is_finite() or not 0 < cap <= 10 * NANODOLLARS or cap % 1:
            raise ValueError("Run cap must be a positive USD amount up to $10")
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.cap = int(cap)
        with sqlite3.connect(self.path) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS budget (id INTEGER PRIMARY KEY CHECK(id=1), cap INTEGER NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS calls (id TEXT PRIMARY KEY, held INTEGER NOT NULL, actual INTEGER)"
            )
            db.execute("INSERT OR IGNORE INTO budget VALUES (1, ?)", (self.cap,))
            if db.execute("SELECT cap FROM budget").fetchone()[0] != self.cap:
                raise ValueError("The saved run uses a different budget")

    def reserve(self, call_id, costs):
        maximum = sum(costs.values())
        if not call_id or type(maximum) is not int or maximum <= 0:
            raise ValueError("A call ID and positive maximum charge are required")
        with sqlite3.connect(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM calls WHERE id=?", (call_id,)).fetchone():
                raise SpendLimit("This call already has a reservation. Skipping redispatch.")
            if db.execute("SELECT 1 FROM calls WHERE actual > held LIMIT 1").fetchone():
                raise SpendLimit("A prior call exceeded its reserved charge. Run stopped.")
            used = db.execute(
                "SELECT COALESCE(SUM(COALESCE(actual, held)), 0) FROM calls"
            ).fetchone()[0]
            if used + maximum > self.cap:
                raise SpendLimit("The next call would exceed the run cap")
            db.execute("INSERT INTO calls (id, held) VALUES (?, ?)", (call_id, maximum))

    def settle(self, call_id, costs):
        actual = sum(costs.values())
        if type(actual) is not int or actual < 0:
            raise ValueError("Usage must have a nonnegative charge")
        with sqlite3.connect(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT held, actual FROM calls WHERE id=?", (call_id,)).fetchone()
            if row is None:
                raise ValueError("No reservation for this call")
            if row[1] is not None:
                if row[1] != actual:
                    raise ValueError("Call already settled with different usage")
                return
            db.execute("UPDATE calls SET actual=? WHERE id=?", (actual, call_id))
            # Persist excess usage too, so no additional spend can be dispatched after drift.
        if actual > row[0]:
            raise SpendLimit("Reported usage exceeded the reserved upper bound")
