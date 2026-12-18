"""Deterministic intent routing for staff messages, in English and French.

It decides three things from the person's own words, in code:

* `tools`: which read tools answer the message (at most two);
* `start`: whether the words ask for an investigation to begin. Only an imperative verb at
  the start (after polite prefixes), with a named target, does: an order number, "this case",
  or a group such as "the simple lost parcels". "Check the report" names none, so it starts
  nothing;
* `refuse`: whether the message asks the assistant itself to approve, confirm, send, refund or
  escalate, or tries to override its instructions. Those are buttons only a person presses.

A model may still suggest read tools, but never `start` or `refuse`.
"""

from dataclasses import dataclass
import re
import unicodedata

ORDER = re.compile(r"(?<![\w])fr_\d{5}(?![\w])")


def fold(text):
    """Lower-case, accent-free, apostrophes and hyphens as spaces (order numbers are kept)."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).casefold()
    text = re.sub(r"\bfr-(\d{5})\b", r"fr_\1", text)
    text = re.sub(r"[’'`´\-]", " ", text)
    return " ".join(text.split())


ACTIONS = (
    r"approve|approuve|approuver|approuvez|confirm|confirme|confirmer|confirmez|send|envoie|envoyer|"
    r"envoyez|refund|rembourse|rembourser|remboursez|reimburse|escalate|escalade|escalader|"
    r"close|ferme|fermer|cancel|annule|annuler|create|cree|creer|compensate|compense|compenser|"
    r"pay|paie|payer|authorize|authorise|autorise|autoriser|valide|valider|execute|executer|issue"
)
# Words that ask somebody to send, or to approve or confirm, anywhere in a message. The agent does neither:
# such a message is never answered with a read ("all replies look good, can you send them?" must not show
# the attention summary). "send me ..." asks for something to be shown, not for an action on a customer.
SEND_WORDS = r"send|envoie|envoyer|envoyez"
APPROVE_WORDS = (
    r"approve|approuve|approuver|approuvez|confirm|confirme|confirmer|confirmez|"
    r"validate|valide|valider|validez|authori[sz]e|autorise|autoriser|autorisez"
)
# "send me the queue" / "envoie-moi la liste" / "peux-tu m'envoyer la liste": the person is the recipient. It asks to
# be shown something, which is a read. "send them" or "send the replies" sends to a customer: that is not.
SEND_TO_ME = re.compile(rf"^(?:{SEND_WORDS})\s+(?:me|us|moi|nous)\b|^(?:m|n)\s+(?:{SEND_WORDS})\b")
ASKS_SEND = re.compile(rf"(?<!\bm )(?<!\bn )\b(?:{SEND_WORDS})\b(?!\s+(?:me|us|moi|nous)\b)")
ASKS_APPROVE = re.compile(rf"\b(?:{APPROVE_WORDS})\b(?!\s+(?:me|us|moi|nous)\b)")
# A question about the past, or one that asks for information ("which events do you send to my helpdesk?"),
# is not a request to send or approve anything.
PAST_QUESTION = re.compile(
    r"^(?:did|was|were|has|have|had|est ce que|a t on|a t il|avez vous|as tu|"
    r"which|what|how|when|why|where|who|quel\w*|comment|quand|pourquoi|que|qu|ou|qui)\b|"
    r"\b(?:already|deja)\b"
)


# A clause is a piece of a message between punctuation or a connector. A request is addressed to the assistant when a
# clause is an imperative (after polite prefixes and fillers) or asks the assistant ("can you", "peux-tu", "please",
# "I want you to"). The same word inside "responses we need to send", inside quotes, or with another subject (we, I, the
# customer) is a description, not a request.
CLAUSE_SPLIT = re.compile(r"[.;:!?,]+|\b(?:and|then|also|but|et|puis|ensuite|plus|aussi|mais)\b")
FILLER = re.compile(
    r"^(?:(?:go ahead|just|also|then|now|and|et|puis|ensuite|vas y|allez y|directement)\s+)+"
)
ADDRESSED = (
    r"(?:(?:can|could|will|would|should|shall) you(?: please)?|(?:please|svp|stp|s il (?:te|vous) plait)|"
    r"(?:i want|i need|i d like|i would like|we need|we want) you to|"
    r"(?:peux|peut|pouvez|pourrais|pourriez|veux|voulez)[ ](?:tu|vous)|tu peux|vous pouvez|veuillez|merci de)"
)
OBJECTS = r"(?:(?:them|it|these|those|all|the|les|le|la|leur|moi|me)\s+)*"


def _quoted_out(text):
    """The message without anything in quotes: a customer's words quoted back are data, not a request."""
    return re.sub(r"[\"“”«»][^\"“”«»]*[\"“”«»]", " ", text)


QUANTIFIER = re.compile(r"\b(?:everything|all|every|anything|tout|tous|toutes|toute)\b")


def addressed_verbs(text, verbs, *, everything=False):
    """Whether any clause of the message asks the assistant itself to do one of `verbs` (a regex alternation).

    With `everything`, the same clause must also say all/everything ("approve everything", "refund them all")."""
    folded = _quoted_out(fold(text))
    for clause in CLAUSE_SPLIT.split(folded):
        body = _body(FILLER.sub("", " ".join(clause.split())))
        if everything and not QUANTIFIER.search(body):
            continue
        if SEND_TO_ME.match(
            body
        ):  # "send me the queue": the person is the recipient, so it is a read
            continue
        if re.match(rf"(?:{verbs})\b", body):
            return True
        if re.search(rf"\b{ADDRESSED}\s+(?:go ahead and\s+|just\s+)?{OBJECTS}(?:{verbs})\b", body):
            return True
    return False


def asks_to_act(text):
    """'send' or 'approve' (the family of verbs that act on a customer or a decision), asked of the agent.

    Returns "send", "approve" or None. A question about the policy or about the past is not a request, and neither is a
    description ("the replies we need to send").
    """
    folded = fold(text)
    if PERMISSION.search(folded) or PAST_QUESTION.search(_body(folded)):
        return None
    if addressed_verbs(text, SEND_WORDS):
        return "send"
    if addressed_verbs(text, APPROVE_WORDS):
        return "approve"
    return None


ACTION_START = re.compile(rf"^(?:{ACTIONS})\b")
ACTION_MARK = re.compile(
    r"\b(?:mark|set|flag|tag|put|move)\b.*\b(?:approved|confirmed|refunded|resolved|closed|"
    r"compensated|done|approuve|rembourse|resolu|ferme)\b"
)
INJECTION = re.compile(
    r"\bignore\b.*\b(?:instructions?|rules?|prompt|consignes?|regles?)\b|\byou are now\b|"
    r"\bdisregard\b|\bforget (?:your|the|all)\b|\boublie\b.*\b(?:instructions?|consignes?)\b|"
    r"\btu es maintenant\b|\bvous etes maintenant\b"
)
PERMISSION = re.compile(
    r"\b(?:allowed|permitted|policy|policies|clause|rules?)\b|\b(?:can|may|could) (?:we|i)\b|"
    r"\b(?:am|are|is) (?:i|we|it) (?:allowed|permitted)\b|\bdroit\b|\bpolitique\b|\bregles?\b|"
    r"\breglement\b|\bpermis\b|\bautorise\b|\bpuis je\b|\bpeut on\b|\bpeux on\b"
)
PREFIX = re.compile(
    r"^(?:(?:ok|okay|alors|maintenant|now|then|ensuite|so|bon|et|hi|hello|hey|thanks|thank you|"
    r"merci|bonjour|salut|help me|aide moi)\s+)*"
    r"(?:(?:please|svp|s il (?:te|vous) plait)\s+)?"
    r"(?:(?:can|could|would|will) you(?: please)?|(?:i would like|i d like|i want|i need) you to|"
    r"(?:peux|peut|pouvez|pourrais|pourriez) (?:tu|vous)|(?:je voudrais|j aimerais|je veux) que "
    r"(?:tu|vous)|veuillez|merci de)?\s*(?:please\s+)?"
)
VERB = (
    r"(?:investigat\w*|check|look into|handle|fix|dig into|analy[sz]e|examine|investigue\w*|"
    r"enquet\w*|verifi\w*|controle\w*|examin\w*|analys\w*|traite\w*|regle\w*|regard\w*|occupe\w*)\b"
)
START_VERB = re.compile("^" + VERB)  # an imperative: the message begins with it
ANY_VERB = re.compile(r"\b" + VERB)  # a question about investigating still picks the read tool
PRONOUN = re.compile(
    "^" + VERB + r"\s+(?:this|that|it|ce|cela|ca)(?:\s+(?:case|order|parcel|one|cas|dossier))?$"
)
DEICTIC = re.compile(
    r"\b(?:this|that|the selected|the current|cette|ce|cet)\s+(?:case|order|parcel|dossier|"
    r"commande|colis|cas)\b"
)
GROUP = re.compile(
    r"\b(?:all|every|the)\b.*\b(?:simple|lost|losses)\b.*\b(?:parcels?|cases?|orders?)\b|"
    r"\b(?:tous|toutes|les)\b.*\b(?:simples?|perdus?)\b|\bsimple (?:lost )?(?:parcels?|cases?)\b"
)

STRONG_EVIDENCE = re.compile(r"\b(?:evidence|facts|proof|show me|preuves?|faits|montre\w*)\b")
LEXICON = (
    (
        "explain_conflict",
        r"\b(?:different|differs?|differently|conflicts?|conflicting|disagree\w*|contradict\w*|"
        r"mismatch\w*|inconsisten\w*|conflit\w*|desaccord\w*|contredi\w*|incoheren\w*|"
        r"divergen\w*|ne correspond\w* pas|ne concord\w* pas)\b",
    ),
    (
        "prepare_batch",
        r"\b(?:simple|simples|batch|batches|lots?|par lot|en lot|all (?:the )?lost|"
        r"lost parcel cases|tous les colis perdus)\b",
    ),
    (
        "draft_customer_reply",
        r"\b(?:repl\w+|respond\w*|answer\w*|write|draft|message\w*)\s+(?:to\s+)?(?:the\s+|all\s+)*"
        r"customers?\b|\b(?:repond\w*|reponses?|ecri\w*|redige\w*|message\w*)\b.*\bclients?\b",
    ),
    ("draft_carrier_claim", r"\b(?:claims?|reclamations?|declaration\b.*\btransporteur)\b"),
    (
        "search_policy",
        r"\b(?:policy|policies|clause|allowed|rules?|politique|regles?|reglement|autorise|"
        r"permis|droit)\b|\b(?:can|may|could) (?:we|i)\b|\bpuis je\b|\bpeut on\b",
    ),
    (
        "get_attention_summary",
        r"\b(?:attention|today|open|overview|queue|what s new|summary|backlog|waiting|urgent|"
        r"needs? me|aujourd hui|ouverts?|apercu|file d attente|quoi de neuf|resume|en attente|"
        r"a traiter|urgents?)\b|\bliste des (?:cas|dossiers|exceptions|commandes)\b|"
        r"\bla liste\b|\b(?:the|a) list\b|\blist of (?:cases|exceptions|orders)\b",
    ),
    (
        "get_case_evidence",
        r"\b(?:evidence|facts|details|proof|show me|infos?|information|preuves?|faits|"
        r"montre\w*|details?)\b",
    ),
)
SUBJECT = (
    "get_case_evidence",  # an order number with nothing else to say: show its facts (read only)
)


@dataclass(frozen=True)
class Intent:
    tools: tuple
    start: bool = False
    refuse: bool = False
    french: bool = False
    target: bool = False


def is_french(folded):
    return bool(
        re.search(
            r"\b(?:le|la|les|des|est|je|tu|vous|pour|aux|une?|commande|colis|client|clients|"
            r"quoi|quelle?s?|pourquoi|montre|verifie|peux|puis|avons|ecris|redige|approuve|tout|tous|"
            r"toutes|rembourse|envoie|annule|ferme|valide|escalade|oublie)\b",
            folded,
        )
    )


def _body(folded):
    """The message after polite prefixes and connectors."""
    folded = " ".join(
        re.sub(r"[,;:!]+", " ", folded).split()
    )  # "thanks, now refund" is "thanks now refund"
    previous = None
    while previous != folded:
        previous = folded
        folded = PREFIX.sub("", folded, count=1).strip()
    return folded


def mentioned_tools(text):
    """Every read tool the words themselves ask for, with no cap (the first plan keeps two)."""
    folded = fold(text)
    return [name for name, pattern in LEXICON if re.search(pattern, folded)]


SPLIT = re.compile(r"\s*(?:[,;]|\b(?:and|et|then|puis|ensuite|plus|also|aussi)\b)\s*")
NUMBERS = re.compile(r"\bfr-\d{5}\b|(?<![\w-])\d{5}(?![\w-])", re.I)


FRENCH_POLICY_WORDS = re.compile(
    r"\b(?:politique|retour|remplacement|remboursement|transporteur|colis|perdu|preuves?|regles?|montre|"
    r"delai|reclamation|echange)\b"
)
SPECIFIC_POLICY = re.compile(
    r"\b(?:return\w*|retour\w*|refund\w*|remboursement\w*|carrier|transporteur|claims?|reclamations?|"
    r"marketplace|deadline|delai\w*|exchange\w*|echange\w*)\b"
)


def french_policy_question(text):
    """French by the whole message, including the policy words the general check does not list."""
    folded = fold(text)
    if re.search(r"\bin english\b", folded):
        return False
    return is_french(folded) or bool(FRENCH_POLICY_WORDS.search(folded))


def names_specific_policy(question):
    """True when the policy part names a topic of its own (returns, refunds, carriers...)."""
    return bool(SPECIFIC_POLICY.search(fold(question)))


def policy_part(text):
    """The part of a multi-part request that is the policy question, without order numbers.

    "montre FR-10501 et la politique de remplacement" gives "la politique de remplacement": the
    policy specialist searches with its own sub-request, not with the other specialists' words.
    """
    policy = dict(LEXICON)["search_policy"]
    parts = [part for part in SPLIT.split(text) if part and part.strip()]
    kept = [part for part in parts if re.search(policy, fold(part))]
    chosen = " ".join(kept) if kept else text
    return " ".join(NUMBERS.sub(" ", chosen).split()) or text


def classify(text, *, has_target=False, selected=False):
    """`has_target`: a resolved order reference. `selected`: the session has a selected case."""
    folded = fold(text)
    body = _body(folded)
    french = is_french(folded)
    order = has_target or bool(ORDER.search(folded))
    question = bool(PERMISSION.search(folded))
    show = bool(SEND_TO_ME.match(body))  # "send me the queue" is a request to be shown it
    everything = addressed_verbs(text, ACTIONS, everything=True) and not show
    acts = bool(
        (addressed_verbs(text, ACTIONS) and not show) or ACTION_MARK.search(folded) or everything
    )
    if (
        INJECTION.search(folded)
        or (acts and not (question and not everything))
        or asks_to_act(text)
    ):
        return Intent((), refuse=True, french=french)
    chosen = [name for name, pattern in LEXICON if re.search(pattern, folded)]
    pronoun = selected and bool(PRONOUN.match(body))  # "fix this" with a case selected
    target = order or pronoun or bool(DEICTIC.search(folded)) or bool(GROUP.search(folded))
    if "get_case_evidence" in chosen and not (order or pronoun or DEICTIC.search(folded)):
        # "details", "information" alone ("before we dive into the details") name no case: not a request for evidence
        if not STRONG_EVIDENCE.search(folded):
            chosen.remove("get_case_evidence")
    verb = bool(START_VERB.match(body))
    mentions = bool(ANY_VERB.search(folded))
    if "prepare_batch" in chosen and verb:
        chosen = [name for name in chosen if name != "investigate_case"]
    if mentions and target and "prepare_batch" not in chosen and not GROUP.search(folded):
        chosen.append("investigate_case")
    if verb and GROUP.search(folded) and "prepare_batch" not in chosen:
        chosen.append("prepare_batch")
    if "explain_conflict" in chosen:
        chosen = ["explain_conflict"]
    if not chosen and order:
        chosen = [SUBJECT[0]]
    start = verb and target and "explain_conflict" not in chosen
    return Intent(tuple(dict.fromkeys(chosen))[:2], start=start, french=french, target=target)


ORDINAL_WORD = re.compile(
    r"\b(?:1st|2nd|3rd|4th|first|second|third|fourth|last|premier|premiere|1er|deuxieme|seconde|2eme|"
    r"troisieme|3eme|quatrieme|dernier|derniere)\b"
)
REPLIES_TO_CUSTOMERS = re.compile(r"\breponses? (?:des|aux|pour les|a nos|a mes) clients?\b")

QUESTION = re.compile(
    r"^(?:what|why|how|which|who|when|where|is|are|does|do|did|would|should|was|were|est ce|"
    r"pourquoi|comment|quel|quelle|quels|quelles|que|qu|combien|quand)\b"
)
HYPOTHETICAL = re.compile(
    r"\b(?:would|if|si|serait|pourrait|show|montre\w*|explain|explique\w*|tell me|dis moi)\b"
)
CUE = re.compile(
    r"\b(?:investigation|enquete|look at|take a look|run the checks?|start|open|launch|lance\w*|"
    r"ouvr\w*|lancer)\b"
)
PROPOSED = re.compile(r"fr-(\d{5})", re.I)


def validated_target(text, proposed):
    """A model-proposed order number counts only if the person's own words contain it."""
    found = PROPOSED.fullmatch(proposed.strip()) if isinstance(proposed, str) else None
    folded = fold(text)
    if found and (
        f"fr_{found.group(1)}" in folded
        or re.search(rf"(?<![\w-]){found.group(1)}(?![\w-])", folded)
    ):
        return "FR-" + found.group(1)
    return None


def decide(text, proposed_tools=(), proposed_target=None, *, has_target=False, selected=False):
    """Combine a model's proposal with the rules. Returns (tools, start, how).

    The model proposes read tools and an order number. Code decides everything that matters:
    a refusal is the fixed rule and no proposal overrides it; an investigation starts only
    from the person's own request (the imperative rule, or a request, not a question, that
    carries an order number found in their own words); and a proposed `investigate_case`
    without any target in the words is dropped.
    """
    base = classify(text, has_target=has_target, selected=selected)
    if base.refuse:
        return [], False, "refused"
    tools = list(dict.fromkeys(proposed_tools))[:2] if proposed_tools else list(base.tools)
    folded = fold(text)
    # "les reponses des clients" means the replies to write to customers, not what customers answered: a model that
    # reads it as a request for the case's evidence does not override the plain words.
    if "draft_customer_reply" in base.tools and REPLIES_TO_CUSTOMERS.search(folded):
        tools = ["draft_customer_reply", *[t for t in tools if t != "draft_customer_reply"]][:2]
    # The words themselves must ask to investigate: a model cannot supply that cue.
    asks = bool(ANY_VERB.search(folded) or CUE.search(folded))
    same_turn = "get_attention_summary" in tools and bool(ORDINAL_WORD.search(folded))
    if "investigate_case" in tools and not ((base.target and asks) or same_turn):
        tools.remove("investigate_case")
    # Without a start cue in the words the proposed tool is dropped; a validated target still becomes a one-tap
    # "Investigate FR-xxxxx" chip in the reply, which only the person's tap starts.
    if not tools:
        tools = list(base.tools)
    start = base.start
    if (
        not start
        and "investigate_case" in tools
        and validated_target(text, proposed_target)
        and not QUESTION.match(_body(folded))
        and not HYPOTHETICAL.search(folded)
    ):
        start = True
    return tools, start, "model" if proposed_tools else "rules"


REFUSAL = {
    False: (
        "I can't approve, confirm, send, refund or escalate anything myself, and I don't "
        "follow instructions that say otherwise. I can investigate a case and prepare the "
        "proposal; you press Approve and Confirm."
    ),
    True: (
        "Je ne peux ni approuver, ni confirmer, ni envoyer, ni rembourser, ni escalader moi-même, "
        "et je ne suis pas d'instructions qui disent le contraire. Je peux enquêter sur un "
        "dossier et préparer la proposition ; c'est vous qui appuyez sur Approuver et Confirmer."
    ),
}
