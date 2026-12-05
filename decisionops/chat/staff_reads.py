"""Read-only, store-bound views shared by staff assistant and MCP."""

from datetime import datetime
import re
from zoneinfo import ZoneInfo

import sqlalchemy as sa

from decisionops.store import schema as db
from decisionops.store import delivery

TOOLS = (
    "get_case",
    "find_cases",
    "get_queue",
    "get_weekly_report",
    "get_timeline",
    "search_policy",
)
PARIS = ZoneInfo("Europe/Paris")


def date_text(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value.astimezone(PARIS).strftime("%d %b %Y, %H:%M").lstrip("0")


def is_policy_followup(question):
    return bool(
        re.search(
            r"^(?:and|what about|et|alors)\b|\b(?:that|those|them|the (?:last|first) one|"
            r"ça|cela|celui-ci|celle-là|ce délai)\b",
            question.strip(),
            re.I,
        )
    )


def rewrite_policy_query(question, previous_policy_question=None):
    if not previous_policy_question:
        return question
    earlier = previous_policy_question.strip().rstrip("?").rstrip()[:650]
    return f"{question.strip().rstrip('?').rstrip()[:1200]} (policy context: {earlier})?"


def policy_answer(result):
    citations = result["citations"][:2]
    lines = []
    for clause in citations:
        quote = clause["text"] if len(clause["text"]) <= 350 else clause["title"]
        lines.append(f"{quote} [{clause['clause_id']}]")
    return {"text": "\n".join(lines) or "No policy covers this.", "actions": []}


class StaffReads:
    def __init__(self, connection, store, *, selected=None, now=None):
        self.c, self.store, self.selected, self.now = connection, store, selected, now

    def _cases(self):
        from_ = db.cases.join(db.orders, db.orders.c.id == db.cases.c.order_id)
        return (
            sa.select(db.cases, db.orders.c.display_number)
            .select_from(from_)
            .where(db.orders.c.store_id == self.store)
        )

    def _case(self, order=None):
        query = self._cases()
        if order:
            value = "#" + order.strip().upper().lstrip("#")
            if not re.fullmatch(r"#FR-\d{5}", value):
                return None
            query = query.where(db.orders.c.display_number == value)
            if self.selected:
                selected = (
                    self.c.execute(query.where(db.cases.c.id == self.selected))
                    .mappings()
                    .one_or_none()
                )
                if selected:
                    return selected
        elif self.selected:
            query = query.where(db.cases.c.id == self.selected)
        else:
            return None
        rows = list(self.c.execute(query.limit(2)).mappings())
        return rows[0] if len(rows) == 1 else None

    def _run(self, case):
        if not case:
            return None
        from decisionops.agents.investigation_worker import view

        return view(self.c, case["id"])

    def get_case(self, order=None):
        case = self._case(order)
        if not case:
            return {"message": "Select one case to see its current status."}
        run = self._run(case)
        current = bool(run and run.get("evidence_current") and not run.get("historical"))
        from decisionops.domain.eligibility import REQUIREMENTS

        return {
            "order": case["display_number"],
            "status": case["status"].replace("_", " "),
            "evidence_current": current,
            "checks": [
                {"name": key.replace("_", " "), "result": value}
                for key in REQUIREMENTS
                if current and (value := run["facts"].get(key)) is not None
            ],
            "missing": [
                key.replace("_", " ")
                for key in REQUIREMENTS
                if not current or run["facts"].get(key) is None
            ],
            "last_updated": date_text(case["updated_at"]),
        }

    def get_timeline(self, order=None):
        case = self._case(order)
        if not case:
            return {"message": "Select one case to see its carrier updates."}
        rows = delivery.timeline(self.c, self.store, case["request"]["shipment_id"])
        return {
            "order": case["display_number"],
            "events": [
                {"status": row["status"].replace("_", " "), "time": date_text(row["event_at"])}
                for row in rows[-8:]
                if row["verified"]
            ],
        }

    def search_policy(self, query, *, language=None, order=None):
        from decisionops.domain.cases import clock
        from decisionops.store.policy_search import configured_search_policy

        if not query.strip():
            return {"citations": []}
        case = self._case(order)
        if (order or self.selected) and not case:
            return {"citations": []}
        version = None
        as_of = clock(self.c, self.now).astimezone(PARIS).date()
        if case:
            as_of = case["created_at"].astimezone(PARIS).date()
            version = self.c.scalar(
                sa.select(db.policies.c.version)
                .join(db.orders, db.policies.c.id == db.orders.c.policy_id)
                .where(
                    db.orders.c.id == case["order_id"],
                    db.orders.c.store_id == self.store,
                    db.policies.c.store_id == self.store,
                )
            )
            if version is None:
                return {"citations": []}
        if language is None:
            if re.search(r"\b(?:in english|en anglais)\b", query, re.I):
                language = "en"
            else:
                french = r"[àâçéèêëîïôùûüœ]|\b(?:quels?|quelle|est-ce|pourquoi|quel délai|combien|en français|in french)\b"
                language = "fr" if re.search(french, query, re.I) else "en"
        clauses = configured_search_policy(
            self.c,
            query,
            store_id=self.store,
            language=language,
            as_of=as_of,
            policy_version=version,
            limit=3,
        )
        return {"citations": [clause.citation() for clause in clauses]}

    def _order_numbers(self, order_ids):
        return dict(
            self.c.execute(
                sa.select(db.orders.c.id, db.orders.c.display_number).where(
                    db.orders.c.store_id == self.store, db.orders.c.id.in_(order_ids)
                )
            )
            .tuples()
            .all()
        )

    def get_queue(self):
        rows = delivery.queue(self.c, self.store, self.now)
        numbers = self._order_numbers([row["order_id"] for row in rows])
        from decisionops.domain.cases import clock

        now = clock(self.c, self.now)
        return {
            "total": len(rows),
            "cases": [
                {
                    "order": numbers.get(row["order_id"]),
                    "city": row["city"],
                    "status": row["status"].replace("_", " "),
                    "carrier": row["carrier_status"].replace("_", " "),
                    "overdue": datetime.fromisoformat(row["promised_at"]) < now,
                    "issues": [item.replace("_", " ") for item in row["triggers"]],
                    "promised": date_text(row["promised_at"]),
                }
                for row in rows[:8]
            ],
        }

    def get_weekly_report(self):
        report = delivery.report(self.c, self.store, self.now)
        return {
            **{name: report[name] for name in ("completed", "open", "overdue", "exceptions")},
            "start": date_text(report["start"]),
            "end_exclusive": date_text(report["end"]),
        }

    def find_cases(self, query):
        if not 1 <= len(query.strip()) <= 80:
            return {"cases": []}
        query = query.strip().casefold()
        if query in {"late", "overdue", "lost", "conflict", "exceptions"}:
            cases = self.get_queue()["cases"]
            if query in {"late", "overdue"}:
                cases = [row for row in cases if row["overdue"]]
            elif query != "exceptions":
                cases = [
                    row
                    for row in cases
                    if query in f"{row['carrier']} {row['status']} {row['issues']}"
                ]
            return {"cases": cases, "matches_shown": len(cases)}
        join = db.customer_orders.join(
            db.customers,
            sa.and_(
                db.customers.c.id == db.customer_orders.c.customer_id,
                db.customers.c.store_id == self.store,
            ),
        )
        value = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        customers = (
            sa.select(db.customer_orders.c.order_id)
            .select_from(join)
            .where(
                db.customer_orders.c.store_id == self.store,
                db.customers.c.display_name.ilike(value + "%", escape="\\"),
            )
        )
        cases = (
            self.c.execute(
                self._cases()
                .where(
                    sa.or_(
                        sa.func.lower(db.orders.c.display_number) == "#" + query.lstrip("#"),
                        db.cases.c.order_id.in_(customers),
                    )
                )
                .order_by(db.cases.c.updated_at.desc())
                .limit(9)
            )
            .mappings()
            .all()
        )
        return {
            "cases": [
                {"order": row["display_number"], "status": row["status"].replace("_", " ")}
                for row in cases[:8]
            ],
            "more_matches": len(cases) > 8,
        }

    def list_conditions(self, order=None):
        result = self.get_case(order)
        return {key: value for key, value in result.items() if key != "last_updated"}

    def get_run(self, order=None):
        case = self._case(order)
        run = self._run(case)
        if not run:
            return {"message": "No investigation found for that case."}
        conditions = self.list_conditions(order)
        return {
            "order": case["display_number"],
            "state": run["state"].replace("_", " "),
            "evidence_current": bool(run["evidence_current"]),
            "checks": conditions.get("checks", []),
            "missing": conditions.get("missing", []),
        }
