"""Anonymous status for the public demo. No visitor or request data is exposed."""

from html import escape
from time import monotonic

from fastapi import APIRouter
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from decisionops.llm import profiles
from decisionops.llm.public_bedrock import budget, catalog, public_models
from decisionops.llm.spend import NANODOLLARS, charge_nanos

EVALUATION_URL = "https://github.com/richardcheam/decisionops/blob/main/docs/evaluation.md"


def make_status_router():
    router = APIRouter()
    started = monotonic()

    def status():
        try:
            spend = budget().snapshot()
        except (SQLAlchemyError, ValueError, KeyError):
            return {
                "status": "degraded",
                "uptime_seconds": int(monotonic() - started),
                "mode": "fallback",
                "reason": "budget_unavailable",
                "spend": None,
                "evaluation": EVALUATION_URL,
            }
        enabled = public_models()
        prices = catalog()
        profile = profiles.summary()
        small = profile["roles"]["default_small"]
        minimum = sum(
            charge_nanos(prices, small, prices["models"][small]["max_input_tokens"], 24).values()
        )
        can_admit = spend["available"] and all(
            spend[f"{window}_cap_nanos"] - spend[f"{window}_used_nanos"] >= minimum
            for window in ("daily", "monthly")
        )
        reason = (
            "models_disabled"
            if not enabled
            else "spend_limit"
            if not can_admit
            else "provider_unavailable"
            if spend["provider"] == "unavailable"
            else "awaiting_first_provider_result"
            if spend["provider"] == "unverified"
            else None
        )
        return {
            "status": "ready",
            "uptime_seconds": int(monotonic() - started),
            "mode": "live_models" if reason is None else "fallback",
            "reason": reason,
            "spend": spend,
            "profile": {key: profile[key] for key in ("name", "provider", "data_location")},
            "evaluation": EVALUATION_URL,
        }

    @router.get("/status.json")
    def status_json():
        return JSONResponse(status(), headers={"Cache-Control": "no-store"})

    @router.get("/status", response_class=HTMLResponse)
    def status_page():
        current = status()
        spend = current["spend"]
        rows = ""
        if spend:
            for label, key in (("Today (UTC)", "daily"), ("This month (UTC)", "monthly")):
                used = spend[f"{key}_used_nanos"] / NANODOLLARS
                cap = spend[f"{key}_cap_nanos"] / NANODOLLARS
                rows += f"<dt>{label}</dt><dd>${used:.4f} of ${cap:.2f} held or used</dd>"
        reason = {
            "models_disabled": "Models are disabled",
            "spend_limit": "The next model call would exceed the spend cap",
            "provider_unavailable": "The latest Bedrock request was unavailable",
            "awaiting_first_provider_result": "Waiting for the first verified Bedrock response",
            "budget_unavailable": "The budget ledger is unavailable",
        }.get(current["reason"])
        mode = "Live models" if current["mode"] == "live_models" else "Rules and full-text fallback"
        detail = f"<p>{escape(reason)}</p>" if reason else ""
        return HTMLResponse(
            f"""<!doctype html><html lang="en"><meta charset="utf-8">
            <meta name="viewport" content="width=device-width, initial-scale=1">
            <title>DecisionOps status</title><main><h1>DecisionOps status</h1>
            <p>{mode}</p>{detail}<dl><dt>API uptime</dt><dd>{current["uptime_seconds"]} seconds</dd>
            {rows}</dl><p><a href="{EVALUATION_URL}">Latest published evaluation</a></p>
            <p><a href="/">Try the demo</a></p></main></html>""",
            headers={"Cache-Control": "no-store"},
        )

    return router
