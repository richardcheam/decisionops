"""Greetings, a capabilities card and fixed product help for the Copilot (English and French).

Nothing here is written by a model. A message is recognised by rules, and the answer is text we
wrote, chosen by intent. Several wordings exist for each kind and the one used rotates with how
many times that kind was already answered in the conversation, so the same words never come back
twice in a row. Facts (counts, an order number) come from the store and are filled in by code.

`recognise` never fires when the person names an order, asks for an investigation, or is refused:
those paths are decided by `intent.py`.
"""

from dataclasses import dataclass
import re

from decisionops.chat import intent

DOCS = "https://github.com/richardcheam/decisionops/blob/main/docs/"

SOCIAL = {
    "greeting": re.compile(
        r"^(?:hi|hello|hey|heya|hiya|yo|good (?:morning|afternoon|evening)|bonjour|bonsoir|salut|"
        r"coucou)(?: (?:there|copilot|everyone|all|team))?$"
    ),
    "thanks": re.compile(
        r"^(?:(?:ok |okay |great |perfect )?(?:thanks|thank you|thx|ty|cheers)(?: a lot| so much)?|"
        r"merci(?: beaucoup| bien)?)$"
    ),
    "ack": re.compile(
        r"^(?:ok|okay|k|kk|got it|understood|cool|nice|great|fine|sure|alright|all right|"
        r"sounds good|noted|yes|yep|yeah|no|nope|nah|d accord|entendu|parfait|super|compris|bien|"
        r"oui|non|ok merci|top)$"
    ),
    "goodbye": re.compile(
        r"^(?:bye|goodbye|see you(?: later| soon)?|later|good night|au revoir|a plus|a bientot|"
        r"ciao|bonne soiree|bonne journee)$"
    ),
}
CAPABILITIES = re.compile(
    r"^(?:help|help me|aide|aide moi|au secours|what can you do(?: for me)?|what do you do|"
    r"what can i ask(?: you)?|what are you|who are you|what are you for|how can you help(?: me)?|"
    r"how does this work|how do you work|what is this|what can this do|what are your abilities|"
    r"que peux tu faire(?: pour moi)?|que sais tu faire|comment ca marche|a quoi sers tu|"
    r"qui es tu|que fais tu|tu peux faire quoi|comment tu peux m aider|"
    r"que pouvez vous faire(?: pour moi)?|comment pouvez vous m aider)$"
)

# (topic, pattern). The words must be about the product itself; a clause question
# ("what is the policy for lost parcels") is not here: that is the policy search tool.
TOPICS = (
    (
        "approval_links",
        r"\bapproval links?\b|\bapprove links?\b|\blien d approbation\b|\bliens d approbation\b",
    ),
    (
        "agent_keys",
        r"\b(?:agent|api|mcp|delegated|assistant) keys?\b|\bmcp\b|\bclaude (?:desktop|code)\b|"
        r"\bcles? (?:d agent|api|mcp)\b|\bagent keys?\b",
    ),
    (
        "approval_policy",
        r"\bapproval polic\w+\b|\bauto ?(?:matic)? ?approv\w*\b|\bshadow mode\b|\bundo window\b|"
        r"\bpolitique d approbation\b|\bmode shadow\b|\bapprobation automatique\b",
    ),
    (
        "webhooks",
        r"\bwebhooks?\b|\bproposal ready\b|\bcase opened\b|\boutbound events?\b|\bcrochets? web\b",
    ),
    (
        "integrations",
        r"\bintegrations?\b|\bhelpdesk\b|\bintake (?:api|key|keys|endpoint)\b|\bplug (?:in|into)\b|"
        r"\bconnect (?:my|our|the|a) (?:helpdesk|stack)\b|"
        r"\bservice client\b",
    ),
    (
        "shop_adapter",
        r"\badapters?\b|\bshop port\b|\bplatform port\b|\bconnect (?:my|our|a) (?:shopify|shop|platform)\b|"
        r"\badaptateur\b",
    ),
)
HELP_FORM = re.compile(
    r"\b(?:what|how|why|which|who|where|when|do you know|tell me|explain|about|help|does|do|is|are|"
    r"can i|can we|should i|peux|comment|pourquoi|quel|quelle|qu est ce|c est quoi|explique\w*|"
    r"parle\w*|savez vous|sais tu|dis moi)\b|\?"
)
# An instruction to do something with a product feature is not a question about it.
IMPERATIVE = re.compile(
    r"^(?:enable|disable|switch|turn|set|change|create|issue|revoke|delete|remove|add|configure|"
    r"activate|active|desactive|cree|supprime|revoque)\b"
)


@dataclass(frozen=True)
class Guide:
    kind: str  # greeting | thanks | ack | goodbye | capabilities | topic
    topic: str | None = None
    french: bool = False


TOPIC_NAMES = tuple(name for name, _ in TOPICS)
HELP_CHOICES = ("capabilities", *TOPIC_NAMES)


def from_choice(choice, text):
    """The guide answer a planner's `help` choice names, or None. The model only picks the subject: the words shown are fixed."""
    folded = intent.fold(text)
    french = intent.is_french(folded) or (folded.split() or [""])[0] in FRENCH_START
    if choice == "capabilities":
        return Guide("capabilities", None, french)
    if choice in TOPIC_NAMES:
        return Guide("topic", choice, french)
    return None


def recognise(text, *, social_only=False):
    """What the guide should answer for this message, or None to leave it to the router.

    `social_only`: only the anchored phrases (greetings, thanks, acknowledgements, goodbyes, the exact "what can you do").
    The product-help topics are found by the planner when there is a model, and by these patterns only when there is not."""
    folded = intent.fold(text)
    stripped = re.sub(r"[!?.,;:]+", " ", folded)
    stripped = " ".join(stripped.split())
    if not stripped or len(stripped) > 200 or intent.ORDER.search(folded):
        return None
    french = intent.is_french(folded)
    base = intent.classify(text)
    if base.refuse or base.start:
        return None
    for kind, pattern in SOCIAL.items():
        if pattern.match(stripped):
            return Guide(kind, None, french or stripped.split()[0] in FRENCH_START)
    if CAPABILITIES.match(stripped):
        return Guide("capabilities", None, french or stripped.split()[0] in FRENCH_START)
    if social_only or IMPERATIVE.match(stripped):
        return None
    for topic, pattern in TOPICS:
        if re.search(pattern, folded) and HELP_FORM.search(folded):
            return Guide("topic", topic, french)
    return None


# The first word of a short message that makes it French (the general detector misses these).
FRENCH_START = {
    "bonjour",
    "bonsoir",
    "salut",
    "coucou",
    "merci",
    "d",
    "entendu",
    "parfait",
    "compris",
    "aide",
    "que",
    "comment",
    "qui",
    "oui",
    "non",
    "super",
    "top",
    "au",
    "bien",
}

# --- fixed wordings. {state} is a sentence built by code from the store. -----------------

VARIANTS = {
    ("greeting", False): (
        "Hello! {state}",
        "Hi there. {state}",
        "Good to see you. {state}",
        "Hey! {state}",
    ),
    ("greeting", True): (
        "Bonjour ! {state}",
        "Bonjour, ravi de vous voir. {state}",
        "Salut ! {state}",
        "Bienvenue. {state}",
    ),
    ("thanks", False): (
        "You're welcome. {state}",
        "Glad to help. {state}",
        "Anytime. {state}",
        "No problem. {state}",
    ),
    ("thanks", True): (
        "Avec plaisir. {state}",
        "Je vous en prie. {state}",
        "Pas de souci. {state}",
        "De rien. {state}",
    ),
    ("ack", False): (
        "Okay. {state}",
        "Got it. {state}",
        "Right. {state}",
        "Understood. {state}",
    ),
    ("ack", True): (
        "D'accord. {state}",
        "Très bien. {state}",
        "Entendu. {state}",
        "C'est noté. {state}",
    ),
    ("goodbye", False): (
        "Goodbye. Anything still open will be here when you are back.",
        "See you later. The open cases keep their place.",
        "Bye for now. Nothing is approved or created until you do it.",
    ),
    ("goodbye", True): (
        "Au revoir. Les dossiers ouverts vous attendront.",
        "À bientôt. Rien n'est approuvé ni créé sans vous.",
        "À plus tard. Les dossiers gardent leur place.",
    ),
    ("capabilities", False): (
        "Here is what I can do. Pick an example or type your own.",
        "I read the shop's records, investigate delivery problems and prepare proposals. "
        "You approve and confirm. Try one of these.",
        "I can help with these. Each example below is a message you can send as it is.",
    ),
    ("capabilities", True): (
        "Voici ce que je peux faire. Choisissez un exemple ou écrivez le vôtre.",
        "Je lis les dossiers de la boutique, j'enquête sur les problèmes de livraison et je "
        "prépare des propositions. C'est vous qui approuvez et confirmez. Essayez l'un de ceux-ci.",
        "Je peux vous aider sur ces points. Chaque exemple est un message à envoyer tel quel.",
    ),
    ("fallback", False): (
        "I did not catch what you want to do with that. {state}",
        "That is outside what I can read or draft. {state}",
        "I am not sure how to help with that one. {state}",
        "I could not match that to something I can do. {state}",
    ),
    ("fallback", True): (
        "Je n'ai pas compris ce que vous souhaitez faire. {state}",
        "Cela sort de ce que je peux lire ou rédiger. {state}",
        "Je ne vois pas comment vous aider sur ce point. {state}",
        "Je n'ai pas pu relier cela à une action possible. {state}",
    ),
}

TOPIC_HELP = {
    "agent_keys": {
        "title": "Agent keys for MCP clients",
        "paragraphs": [
            "An agent key lets an assistant you already use, such as Claude Code or Claude Desktop, "
            "read your cases and drafts through the agent MCP server.",
            "A manager issues a key for this store. The secret is shown once. A key is read-only "
            "unless a manager also enables the investigate scope, which lets it start an "
            "investigation or prepare a batch. It has a daily cap on investigations and a "
            "per-minute rate limit, and a manager can revoke it at any time.",
            "A key can never approve, confirm, execute, escalate or send: those tools do not "
            "exist. Text written by a customer comes back marked as untrusted, so the assistant is "
            "not steered by it. A proposal is handed back as a one-time approval link, and opening "
            "it approves nothing.",
        ],
        "links": [
            (
                "MCP clients guide",
                "integration.md#try-the-agent-story-from-an-mcp-client-claude-code-or-claude-desktop",
            ),
            ("MCP reference", "integration.md#read-only-staff-mcp-reference"),
        ],
        "screen": "integrations",
    },
    "approval_policy": {
        "title": "The approval policy",
        "paragraphs": [
            "The approval policy is a set of written rules that a manager sets to Manual, Test run or "
            "Automatic. Manual: staff decide every case. Test run: it checks real cases and records "
            "what it would approve, but takes no action, so you can compare it with your decisions "
            "(this is shadow testing). Automatic: it approves cases that meet your rules, within your "
            "daily limits and euro limit, and keeps an undo window.",
            "It approves only when every condition is met on facts the system verified, never on "
            "model-read evidence alone, and it never handles conflicts. Creation is still a "
            "separate confirmation. Before a manager can switch it to Automatic it needs a minimum "
            "number of reviewed test-run cases (50 by default) with no unsafe one, unless the manager "
            "records a reason. If a daily cap, the hourly rate or the staff undo rate is reached, the "
            "system may lower Automatic to the test run and tell the approver; only a manager switches "
            "it back.",
        ],
        "links": [("Architecture notes", "architecture.md")],
        "screen": "policy",
    },
    "integrations": {
        "title": "Integrations",
        "paragraphs": [
            "DecisionOps plugs into the stack you already have. There are three ways in and one "
            "way out: an MCP client with an agent key, a helpdesk or carrier sending signed "
            "requests to the intake API, the shop and carrier ports that DecisionOps reads from, "
            "and webhooks that tell your systems what happened.",
            "A manager sets keys and the webhook up once. No key or signature can approve, "
            "confirm, execute or send.",
        ],
        "links": [("Integration guide", "integration.md")],
        "screen": "integrations",
    },
    "webhooks": {
        "title": "Webhooks",
        "paragraphs": [
            "A manager sets one https URL for the store. DecisionOps then sends signed events: "
            "case opened, needs triage, proposal ready, case resolved and customer reply drafted. "
            "A failed delivery is retried with backoff, up to eight attempts.",
            "The proposal-ready event carries a fresh one-time approval link. Opening a link "
            "approves nothing. Webhook auto-investigation is a separate switch, off by default.",
        ],
        "links": [("Integration guide", "integration.md")],
        "screen": "integrations",
    },
    "approval_links": {
        "title": "Approval links",
        "paragraphs": [
            "An approval link is how an assistant or a webhook hands you a proposal. Opening it "
            "shows a page and approves nothing. An approver signs in and presses one button, with "
            "a one-time token. The link expires after 15 minutes and works once.",
            "Approving does not create anything. Creating the replacement or refund is a separate "
            "confirmation, after the order is read again from the shop.",
        ],
        "links": [("Integration guide", "integration.md")],
        "screen": None,
    },
    "shop_adapter": {
        "title": "Connecting a shop",
        "paragraphs": [
            "DecisionOps reads orders and parcels through two small ports, so connecting another "
            "platform means writing an adapter, not changing the agents. The order tables are a "
            "snapshot written from those reads, and the order is read again just before any write.",
            "If an adapter does not report refunds, order status or payment status, the approval "
            "policy never approves automatically for that store, and you see which check is "
            "missing.",
        ],
        "links": [("Adapter mapping", "architecture.md")],
        "screen": None,
    },
}


def state_line(attention, french):
    """One sentence about the current queue, built from the store by code."""
    if attention is None:
        return (
            "Ask me what needs attention."
            if not french
            else "Demandez-moi ce qui demande attention."
        )
    total = attention["total"]
    if not total:
        return (
            "Nothing needs attention right now."
            if not french
            else "Rien ne demande attention pour le moment."
        )
    if french:
        return f"{total} dossier{'s' if total > 1 else ''} demande{'nt' if total > 1 else ''} attention."
    return f"{total} case{'s' if total != 1 else ''} need{'s' if total == 1 else ''} attention."


def examples(attention, manager, french=False):
    """Clickable example messages, tailored to what is open right now."""
    out = []
    if attention and attention["total"]:
        out.append(
            ("Ce qui demande attention", "Que dois-je traiter aujourd'hui ?")
            if french
            else ("See what needs attention", "What needs my attention today?")
        )
        if attention["oldest"]:
            order = attention["oldest"]["order"]
            out.append(
                (f"Enquêter sur {order}", f"Enquête sur {order}")
                if french
                else (f"Investigate {order}", f"Investigate {order}")
            )
        if any(case["kind"] == "Lost" for case in attention["cases"]):
            out.append(
                ("Traiter les colis perdus simples", "Traite les colis perdus simples")
                if french
                else ("Handle the simple lost parcels", "Handle the simple lost-parcel cases")
            )
        conflict = next((c for c in attention["cases"] if c["kind"] == "Evidence conflict"), None)
        if conflict:
            out.append(
                (
                    f"Pourquoi {conflict['order']} est différent",
                    f"Pourquoi {conflict['order']} est-il différent ?",
                )
                if french
                else (
                    f"Why is {conflict['order']} different",
                    f"Why is {conflict['order']} different?",
                )
            )
    else:
        out.append(
            ("Voir la file", "Que dois-je traiter aujourd'hui ?")
            if french
            else ("See the queue", "What needs my attention today?")
        )
    out.append(
        ("Que dit la politique sur un colis perdu", "Que dit la politique sur un colis perdu ?")
        if french
        else ("Ask what the policy says", "What does the policy say about a lost parcel?")
    )
    if manager:
        out.append(
            ("Comment fonctionnent les clés d'agent", "Comment fonctionnent les clés d'agent ?")
            if french
            else ("How agent keys work", "How do agent keys work?")
        )
    return out[:6]


CAPABILITY_LINES = (
    "Show what needs attention, grouped by kind.",
    "Investigate an order: I read the records and the carrier, check the conditions and prepare "
    "an exact proposal for you to approve.",
    "Prepare a batch of simple lost-parcel cases and show what the policy would resolve.",
    "Explain why a case has conflicting evidence, and what you still need to verify.",
    "Draft customer replies and carrier claims for you to send or file.",
    "Look up the store policy and quote the clause.",
)


def reply(guide, *, attention, manager, variant, order_hint=None):
    """The answer for a recognised message: (text, cards, suggestions)."""
    french = guide.french
    state = state_line(attention, french)
    chips = [message for _, message in examples(attention, manager, french)][:3]
    if guide.kind == "capabilities":
        options = VARIANTS[("capabilities", french)]
        card = {
            "type": "capabilities",
            "title": "Ce que je peux faire" if french else "What I can do",
            "lines": list(CAPABILITY_LINES),
            "examples": [
                {"label": label, "message": message}
                for label, message in examples(attention, manager, french)
            ],
            "note": (
                "Je ne peux ni approuver, ni confirmer, ni envoyer : ce sont des boutons que vous "
                "pressez."
                if french
                else "I cannot approve, confirm or send anything: those are buttons you press."
            ),
        }
        return options[variant % len(options)], [card], chips
    if guide.kind == "topic":
        topic = TOPIC_HELP[guide.topic]
        links = [
            {"label": label, "href": DOCS + path, "kind": "doc"} for label, path in topic["links"]
        ]
        screen = topic["screen"]
        if screen and (manager or screen == "policy"):
            links.insert(
                0,
                {
                    "label": {
                        "integrations": "Open Integrations",
                        "policy": "Open Approval policy",
                    }[screen],
                    "action": screen,
                    "kind": "screen",
                },
            )
        notice = None
        if screen == "integrations" and not manager:
            notice = "Only a manager can issue keys or change integrations; ask one to open this."
        card = {
            "type": "help",
            "topic": guide.topic,
            "title": topic["title"],
            "paragraphs": topic["paragraphs"],
            "links": links,
            "notice": notice,
        }
        lead = "Voici l'essentiel." if french else "Here is the short version."
        return lead, [card], chips
    options = VARIANTS[(guide.kind, french)]
    return options[variant % len(options)].format(state=state), [], chips


def fallback(attention, manager, variant, french=False):
    options = VARIANTS[("fallback", french)]
    text = options[variant % len(options)].format(state=state_line(attention, french))
    chips = [message for _, message in examples(attention, manager, french)][:3]
    return text, chips
