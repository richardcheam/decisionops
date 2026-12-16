import json
from contextlib import contextmanager

from decisionops.agents import image_reading


def test_error_text_is_one_short_line():
    text = image_reading.error_text(ValueError("Model returned\n  incomplete   JSON " + "x" * 500))
    assert "\n" not in text and "  " not in text
    assert text.startswith("Model returned incomplete JSON") and len(text) == 200


def test_a_failed_photo_read_logs_the_message_not_only_the_type(monkeypatch, capsys):
    class Engine:
        @contextmanager
        def connect(self):
            yield object()

    row = {
        "id": "IMG-1",
        "case_id": "CASE-1",
        "kind": "label",
        "content": b"x",
        "width": 1,
        "height": 1,
    }
    monkeypatch.setattr(image_reading, "pending", lambda *args, **kwargs: [row])

    def fail(*args, **kwargs):
        raise ValueError("Model did not return an evidence JSON object")

    monkeypatch.setattr(image_reading, "read_visual_bytes", fail)
    noted = []
    monkeypatch.setattr(image_reading, "note_retrying", lambda engine, row: noted.append(row["id"]))
    monkeypatch.setattr(image_reading, "_failed", {})
    monkeypatch.setattr(image_reading, "_last_call", [0.0])
    assert image_reading.read_pending(Engine(), "demo-store", object(), limit=1) == []
    line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert line["event"] == "photo_read_failed" and line["error_kind"] == "ValueError"
    assert line["error"] == "Model did not return an evidence JSON object"
    assert line["retry_in_seconds"] == 60
    assert noted == ["IMG-1"]
