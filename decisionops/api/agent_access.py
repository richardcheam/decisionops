"""Manager routes for agent keys, and the approval-link page and decision (M17-A).

Production would put the approval page behind SSO/OIDC. Here the page needs the same HTTP Basic
approver login as the rest of the API. The link token doubles as the CSRF token: the decision
POST must repeat it, on top of the JSON content-type and Origin checks every mutation has.
"""

import html
import logging
from typing import Annotated

from fastapi import Depends, HTTPException
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from decisionops.store import agent_keys, approval_links, integrations
from decisionops.store.approval_links import LinkRefused

STATUS = {
    "malformed": 404,
    "unknown": 404,
    "signature": 404,
    "other_store": 404,
    "expired": 410,
    "used": 409,
    "stale": 409,
    "not_configured": 503,
}
WORDS = {
    "expired": "This approval link has expired. Ask the assistant for a new one.",
    "used": "This approval link was already used.",
    "stale": "This proposal changed or was already decided. Ask for a fresh link.",
}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class NewKey(Strict):
    label: Annotated[str, Field(min_length=1, max_length=80)]
    can_investigate: bool = False
    daily_investigations: Annotated[int, Field(ge=0, le=1000)] = agent_keys.DAILY_DEFAULT
    calls_per_minute: Annotated[int, Field(ge=1, le=6000)] = agent_keys.PER_MINUTE_DEFAULT


class KeyScope(Strict):
    can_investigate: bool
    daily_investigations: Annotated[int, Field(ge=0, le=1000)] | None = None


class NewIntakeKey(Strict):
    label: Annotated[str, Field(min_length=1, max_length=80)]


class IntegrationSettings(Strict):
    webhook_url: Annotated[str, Field(max_length=500)] | None = None
    auto_investigate: bool = False
    auto_daily_cap: Annotated[int, Field(ge=0, le=1000)] = 10


class Decision(Strict):
    token: Annotated[str, Field(min_length=10, max_length=300)]


APPROVE_JS = (
    "document.getElementById('decide').addEventListener('submit', async (e) => {"
    "e.preventDefault();const f=e.target;f.querySelector('button').disabled=true;"
    "const r=await fetch('/api/approval-links/approve',{method:'POST',"
    "headers:{'Content-Type':'application/json'},"
    "body:JSON.stringify({token:f.dataset.token})});"
    "const j=await r.json().catch(()=>({}));"
    "document.getElementById('result').textContent=r.ok?"
    "'Approved. Nothing is created yet: confirm it in the Copilot.':"
    "(j.detail||'Could not approve.');});"
)
PAGE_CSS = (
    "body{font:16px system-ui;max-width:34rem;margin:3rem auto;padding:0 1rem}"
    "button{font:inherit;padding:.6rem 1rem}"
)


def page(title, body, status=200, token=None):
    # The script and the style are separate same-origin files, so the page works under a strict
    # Content-Security-Policy (script-src 'self'; style-src 'self') without any inline code.
    form = (
        f'<form id="decide" data-token="{html.escape(token)}">'
        '<button type="submit">Approve this proposal</button></form>'
        '<p id="result" role="status"></p>'
        '<script src="/api/approval-links/page.js"></script>'
        if token
        else ""
    )
    return HTMLResponse(
        "<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
        "<meta name=robots content=noindex>"
        f"<title>{html.escape(title)}</title>"
        '<link rel="stylesheet" href="/api/approval-links/page.css">'
        f"<h1>{html.escape(title)}</h1>{body}{form}",
        status_code=status,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


def install(router, *, store_id, transaction, authorize_case, approver, mutation, engine):
    @router.post("/agent-keys", status_code=201, dependencies=[Depends(mutation)])
    def create_key(body: NewKey, actor: str = Depends(approver)):
        with transaction() as c:
            return agent_keys.issue(
                c,
                store_id,
                body.label,
                actor,
                can_investigate=body.can_investigate,
                daily_investigations=body.daily_investigations,
                calls_per_minute=body.calls_per_minute,
            )

    @router.get("/agent-keys")
    def list_keys(actor: str = Depends(approver)):
        with transaction(readonly=True) as c:
            return {"keys": agent_keys.listing(c, store_id)}

    @router.post("/agent-keys/{key_id}/revoke", dependencies=[Depends(mutation)])
    def revoke_key(key_id: str, actor: str = Depends(approver)):
        with transaction() as c:
            try:
                agent_keys.revoke(c, store_id, key_id, actor)
            except agent_keys.KeyRefused as problem:
                raise HTTPException(404, str(problem)) from None
        return {"id": key_id, "revoked": True}

    @router.post("/agent-keys/{key_id}/scope", dependencies=[Depends(mutation)])
    def key_scope(key_id: str, body: KeyScope, actor: str = Depends(approver)):
        with transaction() as c:
            try:
                agent_keys.set_scope(
                    c,
                    store_id,
                    key_id,
                    can_investigate=body.can_investigate,
                    daily_investigations=body.daily_investigations,
                )
            except agent_keys.KeyRefused as problem:
                raise HTTPException(404, str(problem)) from None
        return {"id": key_id, "can_investigate": body.can_investigate}

    @router.post("/integrations/keys", status_code=201, dependencies=[Depends(mutation)])
    def create_intake_key(body: NewIntakeKey, actor: str = Depends(approver)):
        """A signing key for a helpdesk or carrier. The signing secret is returned here."""
        try:
            with transaction() as c:
                return integrations.issue_intake_key(c, store_id, body.label, actor)
        except integrations.SignatureRefused:
            raise HTTPException(503, "Integration signing is not configured") from None

    @router.get("/integrations/keys")
    def list_intake_keys(actor: str = Depends(approver)):
        with transaction(readonly=True) as c:
            return {"keys": integrations.list_intake_keys(c, store_id)}

    @router.post("/integrations/keys/{key_id}/revoke", dependencies=[Depends(mutation)])
    def revoke_intake_key(key_id: str, actor: str = Depends(approver)):
        with transaction() as c:
            try:
                integrations.revoke_intake_key(c, store_id, key_id, actor)
            except LookupError as problem:
                raise HTTPException(404, str(problem)) from None
        return {"id": key_id, "revoked": True}

    @router.get("/integrations/settings")
    def get_integration_settings(actor: str = Depends(approver)):
        with transaction(readonly=True) as c:
            return integrations.public_settings(c, store_id)

    @router.put("/integrations/settings", dependencies=[Depends(mutation)])
    def put_integration_settings(body: IntegrationSettings, actor: str = Depends(approver)):
        """Only a manager sets the webhook URL and switches webhook auto-investigation on."""
        from decisionops.net import safe_http

        try:
            with transaction() as c:
                return integrations.save_settings(
                    c,
                    store_id,
                    actor,
                    webhook_url=body.webhook_url,
                    auto_investigate=body.auto_investigate,
                    auto_daily_cap=body.auto_daily_cap,
                )
        except safe_http.UnsafeUrl as problem:
            raise HTTPException(422, str(problem)) from None
        except integrations.SignatureRefused:
            raise HTTPException(503, "Integration signing is not configured") from None

    @router.get("/integrations/deliveries")
    def recent_deliveries(actor: str = Depends(approver)):
        """What was sent to the webhook lately and whether it arrived. Never the payload."""
        with transaction(readonly=True) as c:
            return {"deliveries": integrations.recent_deliveries(c, store_id)}

    @router.get("/approval-links/page.js", include_in_schema=False)
    def approval_script():
        return Response(
            APPROVE_JS,
            media_type="text/javascript",
            headers={"Cache-Control": "public, max-age=300", "X-Content-Type-Options": "nosniff"},
        )

    @router.get("/approval-links/page.css", include_in_schema=False)
    def approval_style():
        return Response(
            PAGE_CSS,
            media_type="text/css",
            headers={"Cache-Control": "public, max-age=300", "X-Content-Type-Options": "nosniff"},
        )

    @router.get("/approval-links/{token}", response_class=HTMLResponse)
    def open_link(token: str, actor: str = Depends(approver)):
        """Show the proposal. Opening a link never approves anything."""
        from decisionops.chat import copilot

        with transaction(readonly=True) as c:
            try:
                row = approval_links.resolve(c, token, store_id)
                if row["kind"] == "draft":
                    cards = copilot.reply_drafts(
                        c, store_id, [row["case_id"]]
                    ) + copilot.claim_drafts(c, store_id, [row["case_id"]])
                    draft = next(
                        (card for card in cards if _draft_hash(card) == row["content_hash"]),
                        None,
                    )
                    if draft is None:
                        raise LinkRefused("stale")
                    return page(
                        "Draft for " + draft["order"],
                        f"<p>{html.escape(draft['text'])}</p>"
                        "<p>Nothing is sent or filed from this page. "
                        "A person sends or files it from the case in the Copilot.</p>",
                    )
                approval_links.check_current(c, row)
                card = copilot.proposal_card(c, row["case_id"], "approver")
            except LinkRefused as problem:
                return page(
                    "Approval link",
                    f"<p>{html.escape(WORDS.get(problem.reason, 'This link is not valid.'))}</p>",
                    STATUS[problem.reason],
                )
        items = ", ".join(
            f"{qty} × {html.escape(str(name))}" for name, qty in card["items"].items()
        )
        return page(
            f"Approve {card['action']} for {card['order']}",
            f"<p>Items: {items}</p>"
            + (
                f"<p><strong>{html.escape(card['notice'])}</strong></p>"
                if card.get("notice")
                else ""
            )
            + "<p>Approving does not create anything. Creation is a separate confirmation.</p>",
            token=token,
        )

    @router.post("/approval-links/approve", dependencies=[Depends(mutation)])
    def approve_link(body: Decision, actor: str = Depends(approver)):
        from decisionops.agents.checkpoints import CheckpointFailure
        from decisionops.agents.graph import resume_review
        from decisionops.domain.cases import review_case

        with transaction() as c:
            try:
                row = approval_links.resolve(c, body.token, store_id)
                approval_links.check_current(c, row)
            except LinkRefused as problem:
                raise HTTPException(
                    STATUS[problem.reason], WORDS.get(problem.reason, "This link is not valid.")
                ) from None
            authorize_case(c, row["case_id"], True)
            approval_links.consume(c, row, actor)
            result = review_case(
                c,
                row["case_id"],
                row["generation"],
                row["proposal_id"],
                row["content_hash"],
                "approve",
                actor=actor,
                reason=None,
                override_code=None,
            )
        try:
            resume_review(engine, result)
        except CheckpointFailure:
            logging.getLogger(__name__).warning("Could not resume reviewed case checkpoint")
        return {"status": "approved", "case_id": row["case_id"], "next": "confirm in the Copilot"}


def _draft_hash(card):
    from decisionops.mcp.agent import approval_links_draft_hash

    return approval_links_draft_hash(card)
