"""Shared, fail-closed PostgreSQL model budget for the public demo."""

from decimal import Decimal
from uuid import uuid4

from sqlalchemy import case, func, or_, select, text

from decisionops.llm.spend import NANODOLLARS, SpendLimit
from decisionops.store.schema import public_model_budget


def _cap(value, maximum):
    nanos = Decimal(str(value)) * NANODOLLARS
    if not nanos.is_finite() or not 0 <= nanos <= maximum * NANODOLLARS or nanos % 1:
        raise ValueError("Public cap must be between zero and its maximum in whole nanodollars")
    return int(nanos)


class PublicModelBudget:
    """Reserve a price upper bound before dispatch and reconcile confirmed usage."""

    def __init__(
        self, engine, daily_usd="0.50", monthly_usd="5", *, control_schema="public", monthly_max=10
    ):
        self.engine = engine.execution_options(
            isolation_level="READ COMMITTED", schema_translate_map={None: control_schema}
        )
        self.daily = _cap(daily_usd, 10)
        self.monthly = _cap(monthly_usd, monthly_max)
        self.calls = public_model_budget

    def _lock(self, connection):
        connection.execute(text("SELECT pg_advisory_xact_lock(1280194370, 25)"))

    def _usage(self, connection):
        columns = self.calls.c
        amount = func.coalesce(columns.charged_nanos, columns.reserved_nanos)
        day_start = text("date_trunc('day', clock_timestamp(), 'UTC')")
        month_start = text("date_trunc('month', clock_timestamp(), 'UTC')")
        # Unsettled requests still reserve capacity across UTC boundaries.
        return connection.execute(
            select(
                func.coalesce(
                    func.sum(
                        case(
                            (
                                or_(columns.settled_at.is_(None), columns.settled_at >= day_start),
                                amount,
                            ),
                            else_=0,
                        )
                    ),
                    0,
                ),
                func.coalesce(
                    func.sum(
                        case(
                            (
                                or_(
                                    columns.settled_at.is_(None), columns.settled_at >= month_start
                                ),
                                amount,
                            ),
                            else_=0,
                        )
                    ),
                    0,
                ),
                func.coalesce(func.bool_or(columns.charged_nanos > columns.reserved_nanos), False),
            ).where(
                or_(
                    columns.settled_at.is_(None),
                    columns.settled_at >= month_start,
                    columns.charged_nanos > columns.reserved_nanos,
                )
            )
        ).one()

    def reserve(self, maximum, *, attribution=None):
        attribution = {k: v for k, v in (attribution or {}).items() if v is not None}
        if set(attribution) - {"run_id", "step", "model"} or any(
            not isinstance(v, str) or len(v) > 128 for v in attribution.values()
        ):
            raise ValueError("Attribution names only a run, a step and a model")
        if type(maximum) is not int or maximum <= 0:
            raise ValueError("A positive integer reservation is required")
        call_id = uuid4()
        with self.engine.begin() as connection:
            self._lock(connection)
            daily, monthly, exceeded = self._usage(connection)
            if exceeded or daily + maximum > self.daily or monthly + maximum > self.monthly:
                raise SpendLimit("Public model budget unavailable")
            connection.execute(
                self.calls.insert().values(call_id=call_id, reserved_nanos=maximum, **attribution)
            )
        return call_id

    def settle(self, call_id, actual, *, available=True):
        if type(actual) is not int or actual < 0:
            raise ValueError("Confirmed usage must be a nonnegative integer")
        columns = self.calls.c
        with self.engine.begin() as connection:
            self._lock(connection)
            held, charged = connection.execute(
                select(columns.reserved_nanos, columns.charged_nanos).where(
                    columns.call_id == call_id
                )
            ).one()
            if charged is not None and charged != actual:
                raise ValueError("The reservation already has different confirmed usage")
            if charged is None:
                connection.execute(
                    self.calls.update()
                    .where(columns.call_id == call_id)
                    .values(
                        charged_nanos=actual,
                        settled_at=func.clock_timestamp(),
                        checked_at=func.clock_timestamp(),
                        provider_status="available"
                        if available and actual <= held
                        else "unavailable",
                    )
                )
        if actual > held:
            raise SpendLimit("Reported usage exceeded the reserved upper bound")

    def unavailable(self, call_id):
        with self.engine.begin() as connection:
            connection.execute(
                self.calls.update()
                .where(self.calls.c.call_id == call_id, self.calls.c.charged_nanos.is_(None))
                .values(provider_status="unavailable", checked_at=func.clock_timestamp())
            )

    def snapshot(self):
        with self.engine.connect() as connection:
            daily, monthly, exceeded = self._usage(connection)
            provider = connection.scalar(
                select(self.calls.c.provider_status)
                .where(self.calls.c.checked_at.is_not(None))
                .order_by(self.calls.c.checked_at.desc())
                .limit(1)
            )
        return {
            "provider": provider or "unverified",
            "daily_used_nanos": int(daily),
            "daily_cap_nanos": self.daily,
            "monthly_used_nanos": int(monthly),
            "monthly_cap_nanos": self.monthly,
            "available": not exceeded and daily < self.daily and monthly < self.monthly,
        }
