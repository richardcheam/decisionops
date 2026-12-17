"""The rules-only arm for the v2 set: structured fields only.

It receives ``case["structured"]`` and nothing else: no message, no carrier note, no photo transcription. Those hold the
signal in this design, so a rule on database fields can only use what a shop's database holds (the claim counts and the
age of the account). Thresholds were set on the dev split.
"""


def check(structured):
    reasons = []
    if structured["claims_12m"] >= 3:
        reasons.append("Three or more claims in the last twelve months.")
    elif structured["claims_12m"] >= 2 and structured["account_age_days"] < 365:
        reasons.append("Two claims in the last twelve months on an account under a year old.")
    return bool(reasons), reasons
