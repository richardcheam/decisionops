"""Run the approval policy (shadow, then on) over the seeded sweep cases and print each decision."""
import json, os, sys, uuid
from datetime import timedelta
from pathlib import Path
from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url
import decisionops
from decisionops.store.database import database_engine
from decisionops.store.delivery_seed import seed
from decisionops.store.approval_settings import DEFAULT_RULES, save
from decisionops.store.approval_automation import advance
from decisionops.domain.cases import investigate_case, open_case
from decisionops.domain.read_tools import AssessmentRequest
sys.path.insert(0, "tests")
from test_commerce_sweep_seed import AT

root = Path(decisionops.__file__).resolve().parents[1]
url = os.environ["COMMERCE_TEST_DATABASE_URL"]
schema = "dec_" + uuid.uuid4().hex
admin = database_engine(url)
with admin.begin() as c: c.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
engine = database_engine(make_url(url).update_query_dict({"options": "-csearch_path=" + schema}))
out = {"code": str(root)}
try:
    cfg = Config(str(root / "alembic.ini"))
    with engine.begin() as c:
        cfg.attributes["connection"] = c; command.upgrade(cfg, "head")
    seed(engine, AT, sweep=True)
    names = (("LOST-1","canvas-tote"),("LOST-2","linen-shirt"),("LOST-3","leather-pouch"),("LOST-4","canvas-tote"))
    ids = []
    with engine.begin() as c:
        for name, item in names:
            case = open_case(c, AssessmentRequest(name, f"PARCEL-{name}", {item: 1}), AT)
            case = investigate_case(c, case["id"], AT)
            ids.append((name, case["status"]))
    out["cases"] = ids
    rules = {**DEFAULT_RULES, "customer_daily_count": 5, "daily_count": 50}
    rows = []
    with engine.begin() as c:
        sh = save(c, "demo-store", "manager", "shadow", rules, 0)
        save(c, "demo-store", "manager", "on", rules, sh["version"], override_reason="eval")
    for i in range(8):
        with engine.begin() as c:
            r = advance(c, "demo-store", AT + timedelta(minutes=i))
        if r: rows.append({k: r.get(k) for k in ("event","decision","reason")})
    out["decisions"] = rows
finally:
    engine.dispose()
    with admin.begin() as c: c.exec_driver_sql(f'DROP SCHEMA "{schema}" CASCADE')
print(json.dumps(out, indent=1))
