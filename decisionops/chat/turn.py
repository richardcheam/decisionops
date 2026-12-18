"""One Copilot turn: run the planned tools, grade and word the reply, record it. The supervisor of the specialists."""

from contextlib import nullcontext
import logging
import re
from time import monotonic

import sqlalchemy as sa

from decisionops.chat.actions import resolve_order_references
from decisionops.chat import guide, handback, memory, specialists
from decisionops.chat.turn_budget import TurnBudget
from decisionops.chat.intent import (
    REFUSAL,
    asks_to_act,
    classify,
    fold,
    french_policy_question,
    names_specific_policy,
    policy_part,
)
from decisionops.chat.staff import _save, authorized_case, select
from decisionops.store import schema as db
from decisionops.chat.planner import CASE_TOOLS, LABELS, MAX_TARGETS, _follow_up, plan_turn
from decisionops.chat.cards import (
    INVESTIGABLE,
    _order,
    _policy_topic,
    _short,
    _simple_lost,
    attention_summary,
    batch_card,
    case_cards,
    claim_drafts,
    conflict_card,
    evidence_card,
    investigation_card,
    proposal_card,
    reply_drafts,
)


class Context:
    def __init__(
        self,
        c,
        engine,
        conversation,
        text,
        request_id,
        *,
        role,
        mode,
        model_name,
        now=None,
        reply_model=None,
    ):
        self.c, self.engine, self.conversation = c, engine, conversation
        self.store, self.actor = conversation["store_id"], conversation["actor"]
        self.text, self.request_id, self.role = text, request_id, role
        self.mode, self.model_name, self.now = mode, model_name, now
        # `model_name` names the model that runs investigations; `reply_model` the one that plans and
        # words this turn's reply (the chain's first model). They differ with the Devstral chain.
        self.reply_model = reply_model or model_name
        self.references, self.unknown = resolve_order_references(c, self.store, text)
        self.from_memory = None
        if not self.references and not self.unknown:
            # "it", "that order", "the second one": an order this conversation itself showed.
            # Only its number is remembered; every tool reads it again.
            number = memory.resolve(text, memory.recent(c, conversation["id"]))
            if number:
                self.references, _ = resolve_order_references(c, self.store, number)
                self.from_memory = number if self.references else None
        # Only the person's own words start work, and only with a named target.
        self.explicit = classify(
            text, has_target=bool(self.references), selected=bool(conversation["selected_case_id"])
        ).start

    def cases_for(self, order_id):
        return (
            self.c.execute(
                sa.select(db.cases.c.id)
                .join(db.orders, db.orders.c.id == db.cases.c.order_id)
                .where(db.orders.c.store_id == self.store, db.orders.c.id == order_id)
                .order_by(db.cases.c.created_at)
            )
            .scalars()
            .all()
        )

    def case(self):
        """The case named in the person's words, else the conversation's selection."""
        if self.references:
            if len(self.references) > 1:
                return None
            found = self.cases_for(self.references[0])
            if len(found) != 1:
                return None
            select(self.c, self.conversation, found[0])
            self.conversation = {**self.conversation, "selected_case_id": found[0]}
            return found[0]
        return self.conversation["selected_case_id"]

    def ordinal_from_queue(self):
        """ "show the queue and investigate the second one" in one message: the ordinal means the second case of the queue
        this same turn shows. Code reads the queue itself, in the order its card lists it; no model picks the order."""
        if self.references or "get_attention_summary" not in getattr(self, "planned_tools", ()):
            return
        found = memory.ORDINAL.search(fold(self.text))
        if not found:
            return
        listed = [
            case["order"] for case in attention_summary(self.c, self.store, self.now)["cases"]
        ]
        index = memory.ORDINALS[found.group(1)]
        if not listed or index >= len(listed):
            return
        references, _ = resolve_order_references(self.c, self.store, listed[index])
        if len(references) == 1:
            self.references = references
            # the words are an imperative with a target now ("investigate the second one"): the person's own start
            self.explicit = classify(self.text, has_target=True).start

    def named_order(self):
        """The one order the person's own words named this turn, as FR-nnnnn (so a later question can be about it)."""
        if len(self.references) != 1:
            return None
        shown = self.c.execute(
            sa.select(db.orders.c.display_number).where(db.orders.c.id == self.references[0])
        ).scalar()
        return shown.lstrip("#") if shown else None

    def case_in_focus(self):
        """A read-only question with no order in it ("what do you mean by evidence conflict?") is about the case this
        conversation was last looking at. Only for reads, never for starting anything; the card names the order."""
        if self.references:
            return None
        turns = memory.recent(self.c, self.conversation["id"])
        focus = next((turn["focus"] for turn in turns if turn["focus"]), None)
        orders = resolve_order_references(self.c, self.store, focus)[0] if focus else ()
        found = self.cases_for(orders[0]) if len(orders) == 1 else []
        if len(found) != 1:
            return None
        select(self.c, self.conversation, found[0])
        self.conversation = {**self.conversation, "selected_case_id": found[0]}
        self.from_memory = focus
        return found[0]

    def working_set(self):
        """Cases referenced now, else every case this conversation has worked on."""
        if self.references:
            return [case for order in self.references for case in self.cases_for(order)]
        rows = self.c.execute(
            sa.select(db.conversation_messages.c.response)
            .where(db.conversation_messages.c.conversation_id == self.conversation["id"])
            .order_by(db.conversation_messages.c.created_at)
        ).scalars()
        seen = []
        for response in rows:
            for case_id in (response or {}).get("case_ids", []):
                if case_id not in seen:
                    seen.append(case_id)
        selected = self.conversation["selected_case_id"]
        if selected and selected not in seen:
            seen.append(selected)
        return seen[-12:]


def _investigate(ctx, case_id):
    from decisionops.agents.investigation_worker import enqueue

    c = ctx.c
    case = authorized_case(c, case_id, ctx.store)
    has_run = c.execute(
        sa.select(db.adaptive_runs.c.id).where(db.adaptive_runs.c.case_id == case_id)
    ).first()
    if not ctx.explicit and not has_run:
        return [
            {
                "type": "investigation",
                "case_id": case_id,
                "order": _short(_order(c, case_id)),
                "state": "not_started",
                "met": 0,
                "conditions": 7,
                "steps": [],
            }
        ], "Say “Investigate” or press Start to check this case."
    if not has_run and case["status"] in INVESTIGABLE:
        enqueue(
            c,
            ctx.engine,
            case_id,
            ctx.text,
            "COPILOT-" + ctx.conversation["id"] + "-" + ctx.request_id,
            case["generation"],
            ctx.mode,
            model=ctx.model_name,
            actor=ctx.actor,
        )
        return case_cards(c, ctx.store, case_id, ctx.role, now=ctx.now), (
            "Investigation started. The order and shipment specialists read the records in parallel."
        )
    return case_cards(c, ctx.store, case_id, ctx.role, now=ctx.now), None


def _case_tool(ctx, name, case_id):
    c = ctx.c
    if name == "investigate_case":
        return _investigate(ctx, case_id)
    if name == "get_case_evidence":
        return [evidence_card(c, ctx.store, case_id)], None
    card = conflict_card(c, case_id, ctx.now)
    if card is None:
        return [], f"The delivery records for {_short(_order(c, case_id))} agree."
    return [card], f"The records for {card['order']} disagree, so this case needs you."


def _each_case(ctx, name):
    """One case tool for each order the person named, in the order they wrote them, at most MAX_TARGETS.

    Each order is read (or started, when the words say start) on its own; an order with no single case is
    named in the answer, and nothing about one order is carried into another.
    """
    cards, texts, skipped = [], [], []
    for order in ctx.references[:MAX_TARGETS]:
        found = ctx.cases_for(order)
        if len(found) != 1:
            skipped.append(order)
            continue
        new, said = _case_tool(ctx, name, found[0])
        cards.extend(new)
        if said:
            texts.append(said)
    if len(ctx.references) > MAX_TARGETS:
        texts.append(f"I took the first {MAX_TARGETS} orders; ask again for the rest.")
    if skipped:
        texts.append("I could not pick one case for the other order; name it on its own.")
    return cards, " ".join(dict.fromkeys(texts)) or None


def _run_tool(ctx, name):
    c = ctx.c
    if name == "get_attention_summary":
        card = attention_summary(c, ctx.store, ctx.now)
        early = card["detected_before_contact"]
        text = f"{card['total']} delivery exceptions are open."
        if early:
            text += f" {early} {'was' if early == 1 else 'were'} detected before the customer contacted us."
        return [card], text
    if name in CASE_TOOLS:
        ctx.ordinal_from_queue()
    if name in CASE_TOOLS and len(ctx.references) > 1:
        return _each_case(ctx, name)
    if name in CASE_TOOLS:
        case_id = ctx.case()
        if case_id is None and name != "investigate_case":
            case_id = ctx.case_in_focus()
        if case_id is None:
            return [], "Which order? Name one order number, for example FR-10501."
        return _case_tool(ctx, name, case_id)
    if name == "search_policy":
        from decisionops.chat.staff_reads import StaffReads

        order = None
        case_id = ctx.case() if ctx.references else None
        if case_id:
            order = _order(c, case_id)
        # Only this specialist's own sub-request, in the language of the whole message.
        french = french_policy_question(ctx.text)
        question = policy_part(ctx.text)
        if case_id and len(re.findall(r"\w{4,}", fold(question))) < 4:
            # A thin sub-request ("la politique de remplacement") is too short for the lexical stage, which
            # needs two matching terms. With an order in focus, code adds words from its own record: the
            # case's topic, or only a neutral subject word when the question names a specific policy
            # (returns, refunds, carriers), so the case topic cannot crowd that policy out.
            if names_specific_policy(question):
                question += " colis" if french else " parcel"
            else:
                question += " " + _policy_topic(c, case_id, french)
        result = StaffReads(c, ctx.store, now=ctx.now).search_policy(
            question, order=order, language="fr" if french else None
        )
        if not result["citations"]:
            return [], "I found no store policy clause for that."
        return [{"type": "policy", "citations": result["citations"]}], None
    if name == "prepare_batch":
        from decisionops.agents import batches
        from decisionops.store.delivery import queue

        rows = [row for row in queue(c, ctx.store, ctx.now) if _simple_lost(row)]
        orders = attention_summary(c, ctx.store, ctx.now)["cases"]
        numbers = {case["case_id"]: case["order"] for case in orders}
        candidates = [
            {
                "case_id": row["case_id"],
                "order": numbers.get(row["case_id"]),
                "status": row["status"],
            }
            for row in rows
        ][: batches.MAX_CASES]
        if not candidates:
            return [], "There are no simple lost-parcel cases open."
        if not ctx.explicit:
            return [batch_card(c, ctx.store, candidates=candidates, now=ctx.now)], (
                f"{len(candidates)} lost parcels look simple. Press Check to investigate them together."
            )
        started = batches.start(
            c,
            ctx.engine,
            ctx.store,
            ctx.actor,
            [row["case_id"] for row in candidates],
            ctx.mode,
            ctx.model_name,
            request_id="COPILOT-" + ctx.request_id,
        )
        card = batch_card(
            c, ctx.store, batch_id=started["batch_id"], candidates=candidates, now=ctx.now
        )
        mode = card["policy"]["mode"]
        text = {
            "off": "The approval policy is Manual: staff decide every case, so every proposal needs you.",
            "shadow": "The approval policy is a test run, so it takes no action. Here is what it would do, next to what needs you. "
            + card["agreement"]["text"],
            "on": "The approval policy is Automatic. It approves what is within its limits and waits for the undo window.",
        }[mode]
        return [card], f"Checking {len(candidates)} lost parcels. " + text
    case_ids = ctx.working_set()
    if not case_ids:
        return [], "Name the orders first, or ask what needs attention."
    if name == "draft_customer_reply":
        cards = reply_drafts(c, ctx.store, case_ids)
        return cards, (
            f"{len(cards)} replies drafted from fixed templates. Nothing is sent until you press Send."
            if cards
            else "There is nothing to tell these customers yet."
        )
    cards = claim_drafts(c, ctx.store, case_ids)
    return cards, (
        "Claim drafted from the verified carrier records. Nothing is filed until you press File."
        if cards
        else "No claim yet. A claim is drafted once a replacement has been created for a verified loss."
    )


def _variant(c, conversation_id, kind):
    """How many times this kind of fixed answer was already given: the next wording is the next one."""
    return c.execute(
        sa.select(sa.func.count())
        .select_from(db.conversation_messages)
        .where(
            db.conversation_messages.c.conversation_id == conversation_id,
            db.conversation_messages.c.response["guide"].astext == kind,
        )
    ).scalar_one()


def _guide_turn(ctx, found, request_id, text):
    """A greeting, the capabilities card or a fixed help answer. No model and no tool is used."""
    kind = found.topic if found.kind == "topic" else found.kind
    attention = attention_summary(ctx.c, ctx.store, now=ctx.now)
    answer, cards, chips = guide.reply(
        found,
        attention=attention,
        manager=ctx.role == "approver",
        variant=_variant(ctx.c, ctx.conversation["id"], kind),
    )
    step = {
        "who": "Copilot",
        "what": "answered from the built-in guide",
        "meta": "rules",
        "state": "done",
    }
    result = {
        "intent": "copilot",
        "text": answer,
        "tools": [],
        "chooser": "rules",
        "cards": cards,
        "case_ids": [],
        "activity": [step],
        "suggestions": chips,
        "guide": kind,
        "selected_case_id": ctx.conversation["selected_case_id"],
    }
    return _save(ctx.c, ctx.conversation, request_id, text, result)


WHICH_ORDERS = {
    False: "Which orders do you mean? Nothing on screen names them. Say the order numbers, or ask what needs attention and I will list the queue.",
    True: "De quelles commandes parlez-vous ? Rien à l'écran ne les désigne. Donnez les numéros de commande, ou demandez ce qui demande de l'attention et je liste la file.",
}


def _ask_which(ctx, text, request_id):
    """The words point at orders no turn showed: ask, in fixed wording, and offer the queue. No model, no tool."""
    french = classify(text).french
    attention = attention_summary(ctx.c, ctx.store, now=ctx.now)
    _, chips = guide.fallback(attention, ctx.role == "approver", 0, french)
    step = {
        "who": "Copilot",
        "what": "asks which orders you mean (nothing on screen names them)",
        "meta": "rules",
        "state": "done",
    }
    result = {
        "intent": "copilot",
        "text": WHICH_ORDERS[french],
        "tools": [],
        "chooser": "rules",
        "cards": [],
        "case_ids": [],
        "activity": [step],
        "suggestions": chips,
        "guide": "which_orders",
        "selected_case_id": ctx.conversation["selected_case_id"],
    }
    return _save(ctx.c, ctx.conversation, request_id, text, result)


def _hand_back(ctx, text, request_id, wanted, shown):
    """The person asked the agent to send or approve what it just showed: say it cannot, show the same cards again.

    Fixed wording, no model, no tool. The cards come back as they are now, so a changed draft or case shows
    its current state. Nothing is sent, approved or created here.
    """
    french = classify(text).french
    step = {
        "who": "Copilot",
        "what": "hands the request back to you (it cannot "
        + ("send" if wanted == "send" else "approve")
        + " anything itself)",
        "meta": "rules",
        "state": "done",
    }
    shown_orders = [card["order"] for card in shown if card.get("order")]
    result = {
        "intent": "copilot",
        "text": handback.wording(wanted, french, shown),
        "tools": [],
        "chooser": "refused",
        "cards": shown,
        "case_ids": [card["case_id"] for card in shown if card.get("case_id")],
        "activity": [step],
        "suggestions": [],
        "guide": "hand_back",
        "listed_orders": shown_orders,
        "selected_case_id": ctx.conversation["selected_case_id"],
    }
    return _save(ctx.c, ctx.conversation, request_id, text, result)


def _turn_facts(ctx, case_ids, cards, with_attention):
    """Facts for the reply that no single card carries: where each case stands, and the queue."""
    facts = {}
    cases = []
    for case_id in case_ids[:4]:
        proposal = proposal_card(ctx.c, case_id, ctx.role)
        investigation = investigation_card(ctx.c, case_id)
        status = ctx.c.scalar(sa.select(db.cases.c.status).where(db.cases.c.id == case_id))
        entry = {"case_status": str(status).replace("_", " ")}
        if proposal:
            entry["proposal"] = {
                "order": proposal["order"],
                "status": str(proposal["status"]).replace("_", " "),
                "created": bool(proposal["created"]),
                "action": proposal["action"],
            }
        if investigation:
            entry["order"] = investigation["order"]
            entry["conditions_met"] = investigation["met"]
            entry["conditions_total"] = investigation["conditions"]
            entry["not_checked_yet"] = investigation["unverified"]
        cases.append(entry)
    if cases:
        facts["cases"] = cases
    if with_attention:
        attention = attention_summary(ctx.c, ctx.store, now=ctx.now)
        waiting = [
            case
            for case in attention["cases"]
            if case["status"] in ("awaiting review", "needs review")
        ]
        facts["queue"] = {
            "open_cases": attention["total"],
            "waiting_for_a_person": len(waiting),
            "groups": attention["groups"],
            "orders_waiting_for_a_person": [case["order"] for case in waiting],
            "found_before_the_customer_wrote": attention["detected_before_contact"],
        }
    return facts


def _not_checked_text(budget, french):
    """Fixed wording for what the turn did not read because its budget ran out."""
    items = ", ".join(budget.not_checked)
    if french:
        return (
            f"Je me suis arrêté après {budget.calls} vérifications et n'ai pas vérifié : {items}."
        )
    return f"I stopped after {budget.calls} checks and did not check: {items}."


def _grounded_reply(
    ctx,
    text,
    cards,
    template,
    case_ids,
    chooser,
    fallback_kind,
    model_name,
    extract,
    guidance=(),
):
    """The verified model wording for this turn's results, else the template. (reply, record)."""
    if extract is None or chooser == "refused" or ctx.unknown:
        return template, None
    if not cards and not fallback_kind:
        return template, None
    from decisionops.agents.observability import current_turn, model_trace_config, traced_node
    from decisionops.chat import grounding

    facts = _turn_facts(ctx, case_ids, cards, with_attention=bool(fallback_kind))
    turn = current_turn()
    attached = {
        "instructions": [item["id"] for item in guidance],
        "prompt": grounding.PROMPT_VERSION,
    }
    with traced_node(*turn, 1, "copilot_reply", input=attached) if turn else nullcontext():
        reply, record = grounding.grounded(
            extract,
            text,
            cards,
            template,
            french=classify(text).french,
            config=model_trace_config(node="copilot_reply", model=model_name),
            extra=facts,
            guidance=[
                line for item in guidance for line in item["instructions"]
            ],  # the specialists' own short instructions; instructions, never facts
        )
    if record["reason"] == "rejected":
        LOGGER.warning("Reply rejected by the fact check: %s", record["problems"])
    return reply, {**record, **model_chain()}


def _short_model(name):
    """A model id as people say it: eu.amazon.nova-micro-v1:0 is Nova Micro, mistral.devstral-2-123b is Devstral."""
    text = (name or "a model").lower()
    for key, label in (
        ("devstral", "Devstral"),
        ("nova-micro", "Nova Micro"),
        ("nova-2-lite", "Nova 2 Lite"),
    ):
        if key in text:
            return label
    return name or "a model"


def _grounding_step(record):
    done = record["used"] == "model"
    failed = record.get("fell_back_from")
    note = (
        f" ({_short_model(record.get('model'))} answered after {', '.join(_short_model(m) for m in failed)} failed)"
        if done and failed
        else ""
    )
    return {
        "who": "Reply check",
        "what": ("every fact in the reply matches the records" + note)
        if done
        else "used the standard wording"
        + (": " + "; ".join(record["problems"][:3]) if record.get("problems") else ""),
        "meta": "rules",
        "state": "done",
    }


def offers(ctx, numbers, cards):
    """One-tap "Investigate FR-xxxxx" chips for orders the person may want checked next.

    Code builds the text and decides which orders qualify: the order exists in this store, its case can be
    investigated, nothing runs for it yet, and this turn did not already show it. The person's tap sends the
    words "Investigate FR-xxxxx", which start the work like any other request of theirs.
    """
    shown = {card.get("order") for card in cards if card.get("case_id")}
    chips = []
    for number in numbers:
        if number in shown:
            continue
        references, _ = resolve_order_references(ctx.c, ctx.store, number)
        for order in references[:1]:
            found = ctx.cases_for(order)
            if len(found) != 1:
                continue
            case = authorized_case(ctx.c, found[0], ctx.store)
            ran = ctx.c.execute(
                sa.select(db.adaptive_runs.c.id).where(db.adaptive_runs.c.case_id == found[0])
            ).first()
            if case["status"] in INVESTIGABLE and not ran:
                chips.append(f"Investigate {number}")
    return chips[:MAX_TARGETS]


def suggestions(cards):
    chips = []
    for card in cards:
        if card["type"] == "attention":
            if card["oldest"]:
                chips.append(f"Investigate {card['oldest']['order']}")
            if any(case["kind"] == "Lost" for case in card["cases"]):
                chips.append("Handle the simple lost-parcel cases")
            conflict = next(
                (case for case in card["cases"] if case["kind"] == "Evidence conflict"), None
            )
            if conflict:
                chips.append(f"Why is {conflict['order']} different?")
        elif card["type"] == "batch" and card["batch_id"]:
            chips.append("Reply to the customers and file the carrier claim")
        elif card["type"] == "conflict":
            chips.append("Reply to the customers")
    return list(dict.fromkeys(chips))[:3]


def model_chain():
    """Which model of the chain answered this request, and which ones failed before it (see chat/fallback.py)."""
    from decisionops.chat import fallback

    answered, failed = fallback.answered_by()
    if answered is None and not failed:
        return {}  # no model chain in this turn (a plain model, or none)
    return {"model": answered, **({"fell_back_from": list(failed)} if failed else {})}


def message(c, engine, conversation, text, request_id, **options):
    """One Copilot turn. It is the single named trace root for everything it asks a model."""
    from decisionops.chat import fallback

    fallback.reset()
    from decisionops.agents.observability import traced_turn

    with traced_turn(
        "Copilot turn",
        session_id=conversation["id"],
        case_id=conversation["selected_case_id"],
        staff_id=conversation["actor"],
        input={"surface": "ops copilot"},
    ):
        return _message(c, engine, conversation, text, request_id, **options)


def _message(
    c,
    engine,
    conversation,
    text,
    request_id,
    *,
    role,
    mode,
    model_name=None,
    extract=None,
    now=None,
    progress=None,
    priced_as=None,
    reply_model=None,
):
    previous = (
        c.execute(
            sa.select(db.conversation_messages).where(
                db.conversation_messages.c.conversation_id == conversation["id"],
                db.conversation_messages.c.request_id == request_id,
            )
        )
        .mappings()
        .one_or_none()
    )
    if previous:
        if previous["message"] != text:
            raise ValueError("Message request identity reused")
        return previous["response"]
    ctx = Context(
        c,
        engine,
        conversation,
        text,
        request_id,
        role=role,
        mode=mode,
        model_name=model_name,
        now=now,
        reply_model=reply_model,
    )
    # Greetings, thanks and the exact "what can you do" are anchored phrases: rules. Product-help questions are the
    # planner's to recognise when there is a model; the patterns answer only when there is none (or the model failed).
    found = None if ctx.references else guide.recognise(text, social_only=True)
    if found:
        return _guide_turn(ctx, found, request_id, text)
    wanted = asks_to_act(text)
    if wanted:
        # Asked to send or approve: the agent cannot. If it just showed drafts or proposals, hand them back.
        shown = handback.rebuild(
            c, ctx.store, ctx.role, handback.last_cards(c, conversation["id"]), wanted
        )
        named = {reference.lstrip("#") for reference in ctx.references}
        if shown and (not named or named & {card.get("order") for card in shown}):
            return _hand_back(ctx, text, request_id, wanted, shown)
    context = memory.planner_context(c, conversation["id"])
    if not ctx.references and not ctx.unknown and memory.points_at_unseen(text, context):
        return _ask_which(ctx, text, request_id)
    tools, chooser, elapsed, start, targets, help_subject = plan_turn(
        text,
        extract,
        model=ctx.reply_model,
        case_id=conversation["selected_case_id"],
        staff_id=conversation["actor"],
        has_target=bool(ctx.references),
        selected=bool(conversation["selected_case_id"]),
        context=context,
    )
    if not ctx.references:
        found = (
            guide.from_choice(help_subject, text)
            if help_subject and chooser != "rules"
            else guide.recognise(text)
            if chooser == "rules"
            else None
        )
        # With no model the patterns decide as they always did (the guide before any read); a model's help choice
        # already excludes reads (`plan_turn` returns no tools with it).
        if found and (chooser == "rules" or not tools):
            return _guide_turn(ctx, found, request_id, text)
    ctx.explicit = start  # decided by code from the person's words, never by a model alone
    ctx.planned_tools = tuple(tools)
    steps = [
        {
            "who": "Copilot",
            # What this turn is, in plain words: the request it answers and the reads it chose.
            "what": "Your request: "
            + (", ".join(LABELS[t].lower() for t in tools) or "no records needed"),
            "meta": (ctx.reply_model or "model") + f" · {elapsed} ms"
            if chooser == "model"
            else "rules",
            "state": "done",
        }
    ]
    if progress:
        progress(steps[0])
    cards, texts = [], []
    fallback_kind, fallback_chips = None, []
    # `priced_as`: the evaluation drives a fixture investigation (no model) but prices the turn as the model under test.
    budget = TurnBudget(priced_as or ctx.reply_model)
    if ctx.unknown:
        texts.append("I could not find that order number in this store.")
        tools = []
    if ctx.from_memory:
        steps.append(
            {
                "who": "Copilot",
                "what": f"took {ctx.from_memory} from this conversation; every record is read again",
                "meta": "rules",
                "state": "done",
            }
        )
    if tools:
        steps.append(
            {
                "who": "Copilot",
                "what": "delegates: " + specialists.plan_line(tools).removeprefix("Copilot → "),
                "meta": "manager: the Copilot writes the reply",
                "state": "done",
            }
        )
    ran = []
    planned = list(tools)

    def delegate(name):
        if not budget.can_call_specialist():
            budget.skip(LABELS[name].lower())
            return
        if progress:
            progress(LABELS[name])
        began = monotonic()
        new, said = _run_tool(ctx, name)
        budget.specialist_called()
        ran.append(name)
        if (
            name.startswith("draft_")
            and ("investigate_case" in ran or "prepare_batch" in ran)
            and not new
        ):
            said = "The checks are still running; ask again once they finish and I will draft it."
        specialist = specialists.for_tool(name)
        step = {
            "who": specialist.name,
            "what": LABELS[name].lower(),
            "meta": f"{specialist.label(ctx.mode, model_name)} · {round((monotonic() - began) * 1000)} ms",
            "state": "done",
        }
        steps.append(step)
        if progress:
            progress(step)
        if ctx.from_memory and not any("took " in x["what"] for x in steps):
            steps.append(
                {
                    "who": "Copilot",
                    "what": f"took {ctx.from_memory} from this conversation; every record is read again",
                    "meta": "rules",
                    "state": "done",
                }
            )
        cards.extend(new)
        if said:
            texts.append(said)

    for name in tools:
        delegate(name)
    # Follow-ups: a model may ask for one more read tool, never an action, within the turn's budget.
    if extract is not None and chooser == "model" and not ctx.unknown:
        while ran:
            more = _follow_up(ctx, extract, text, set(ran), cards, budget)
            if more is None:
                break
            if not budget.can_call_specialist(follow_up=True):
                budget.skip(LABELS[more].lower())  # wanted, and the budget was spent
                break
            delegate(more)
        if budget.stopped in ("cost", "time"):
            budget.skip("anything further the answer may need")
    if chooser == "refused":
        texts.append(REFUSAL[classify(text).french])
    elif not tools and not ctx.unknown:
        # Never the same wording twice in a row, and the examples follow the current queue.
        wording, fallback_chips = guide.fallback(
            attention_summary(ctx.c, ctx.store, now=ctx.now),
            ctx.role == "approver",
            _variant(ctx.c, ctx.conversation["id"], "fallback"),
            classify(text).french,
        )
        texts.append(wording)
        fallback_kind = "fallback"
    case_ids = list(
        dict.fromkeys(
            [card["case_id"] for card in cards if card.get("case_id")]
            + [
                row["case_id"]
                for card in cards
                if card["type"] == "batch"
                for row in card["candidates"]
            ]
        )
    )
    attached = specialists.attach(ran)
    reply, record = _grounded_reply(
        ctx,
        text,
        cards,
        " ".join(texts) or None,
        case_ids,
        chooser,
        fallback_kind,
        ctx.reply_model,
        extract,
        guidance=attached,
    )
    if record:
        steps.append(_grounding_step(record))
        if progress:
            progress(steps[-1])
        if record["used"] == "model":
            texts = [reply]
    if budget.not_checked:
        texts.append(_not_checked_text(budget, classify(text).french))
    # The policy's reason for leaving a proposal to a person is fixed wording, said whatever the reply.
    for card in cards:
        note = card.get("policy_note")
        if note and note not in texts:
            texts.append(note)
    # One-tap offers: from the order numbers in the person's own words after a refusal (no model), else the
    # validated targets the planner named, such as "the other two".
    numbers = (
        [
            _short(_order(c, case_id))
            for order in ctx.references
            for case_id in ctx.cases_for(order)
        ][:MAX_TARGETS]
        if chooser == "refused"
        else targets
    )
    chips = list(
        dict.fromkeys(
            [
                *offers(ctx, numbers, cards),
                *(fallback_chips if fallback_kind else suggestions(cards)),
            ]
        )
    )[:4]
    result = {
        "intent": "copilot",
        "text": " ".join(texts) or None,
        "tools": list(dict.fromkeys(ran)),
        "planned": planned,
        "chooser": chooser,
        "cards": cards,
        "case_ids": case_ids,
        "activity": steps,
        "specialists": [specialists.for_tool(t).name for t in dict.fromkeys(ran)],
        "instructions": [item["id"] for item in attached],
        "budget": budget.summary(),
        "listed_orders": memory.listed_orders(cards),
        "focus_order": next((card["order"] for card in cards if card.get("case_id")), None)
        or ctx.named_order(),
        **({"grounding": record} if record else {}),
        "suggestions": chips,
        **({"guide": fallback_kind} if fallback_kind else {}),
        "selected_case_id": ctx.conversation["selected_case_id"],
    }
    return _save(c, ctx.conversation, request_id, text, result)


LOGGER = logging.getLogger(__name__)
