import json, os, sys, boto3
from decisionops.chat import grounding
d = json.load(open(os.environ["FACTS"]))
client = boto3.client("bedrock-runtime", region_name="eu-north-1")
MODEL = os.environ.get("PROBE_MODEL", "eu.amazon.nova-micro-v1:0")
usage = {"in": 0, "out": 0}

def extract(prompt, payload, schema, timeout=6, config=None):
    system = prompt + " Reply with only a JSON object {\"reply\": \"...\"}."
    r = client.converse(modelId=MODEL, system=[{"text": system}],
        messages=[{"role": "user", "content": [{"text": json.dumps(payload, ensure_ascii=False)}]}],
        inferenceConfig={"maxTokens": 300, "temperature": 0})
    usage["in"] += r["usage"]["inputTokens"]; usage["out"] += r["usage"]["outputTokens"]
    text = r["output"]["message"]["content"][0]["text"].strip()
    text = text[text.index("{"): text.rindex("}") + 1]
    return json.loads(text)

results = {}
for name, item in d.items():
    sheet = grounding.fact_sheet(item["facts"]["cards"], item["facts"].get("facts"))
    reply = grounding.compose(extract, item["text"], sheet, french=item["french"])
    ok, problems = grounding.verify(reply or "", sheet)
    results[name] = {"message": item["text"], "reply": reply, "verified": ok, "problems": problems}
    print(f"[{name}] {item['text']!r}\n  -> {reply!r}\n  verified={ok} {problems}\n")
print(MODEL, usage)

from decisionops.llm.spend import charge_nanos, model_catalog
cost = charge_nanos(model_catalog("config/model_costs.toml"), MODEL, usage["in"], usage["out"])
total = sum(cost.values()) / 1e9
json.dump({"model": MODEL, "tokens": usage, "cost_usd": total, "prompt": grounding.COMPOSE_PROMPT, "results": results},
          open(os.environ["OUT"], "w"), indent=2, ensure_ascii=False)
print("cost_usd", total)
