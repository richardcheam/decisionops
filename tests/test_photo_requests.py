"""Staff ask for a photo with one fixed message; only the owning customer can answer it."""

import base64
from io import BytesIO

from PIL import Image
import sqlalchemy as sa

from test_commerce_customer_updates import ALEX, CAMILLE, STAFF, updates  # noqa: F401


def jpeg(color):
    out = BytesIO()
    Image.new("RGB", (48, 32), color).save(out, "JPEG")
    return base64.b64encode(out.getvalue()).decode()


def test_ask_for_a_photo_then_only_the_owner_can_add_it(updates):  # noqa: F811
    from decisionops.store import photo_requests
    from decisionops.store import schema as db

    client, engine, case_id, _ = updates
    ask = f"/api/cases/{case_id}/ask-customer-photo"
    mine = lambda: client.get(f"/customer-api/cases/{case_id}", auth=CAMILLE).json()  # noqa: E731
    add = lambda who, color="red": client.post(  # noqa: E731
        f"/customer-api/cases/{case_id}/photos",
        auth=who,
        json={"kind": "damage", "encoded": jpeg(color)},
    )

    assert client.post(ask).status_code == 401
    assert "photo_requested" not in mine()
    # Nobody asked yet, so the customer cannot add to the case.
    refused = add(CAMILLE)
    assert refused.status_code == 422 and "not asked" in refused.json()["detail"]

    sent = client.post(ask, auth=STAFF, json={})
    assert sent.status_code == 200 and sent.json()["status"] == "sent"
    again = client.post(ask, auth=STAFF, json={})
    assert again.json() == {"status": "already_asked"}
    with engine.connect() as c:
        texts = list(
            c.execute(
                sa.select(db.case_messages.c.text).where(db.case_messages.c.case_id == case_id)
            ).scalars()
        )
    assert texts == [photo_requests.TEMPLATE]  # fixed template, sent once, nothing model-written
    assert not any(word in texts[0] for word in ("LOST-1", "FR-10501", "case_id"))
    assert mine()["photo_requested"] is True
    assert client.get(f"/customer-api/cases/{case_id}", auth=ALEX).status_code == 404
    assert add(ALEX).status_code == 404

    added = add(CAMILLE)
    assert added.status_code == 200, added.text
    assert "photo_requested" not in mine()  # the request is answered
    listed = client.get(f"/api/cases/{case_id}/evidence-images", auth=STAFF).json()["images"]
    assert [(i["source"], i["kind"], i["read"]) for i in listed] == [
        ("customer_photo", "damage", False)
    ]
    # A second ask is allowed once the first was answered, with its own message.
    assert client.post(ask, auth=STAFF, json={}).json()["status"] == "sent"
    assert add(CAMILLE, "blue").status_code == 200
    assert add(CAMILLE, "green").status_code == 422  # the allowance of three is used up
    assert "photo_requested" not in mine()
