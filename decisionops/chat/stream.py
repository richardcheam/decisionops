"""Opt-in chat events. Only completed business replies are authoritative."""

import json

from fastapi import HTTPException
from fastapi.responses import StreamingResponse

CONTENT_TYPE = "text/event-stream"


def _event(kind, value):
    return f"event: {kind}\ndata: {json.dumps(value, ensure_ascii=False)}\n\n"


def stream_reply(reply, *, narrator=None, progress):
    def events():
        yield _event("progress", progress)
        try:
            result = reply()
        except HTTPException as error:
            yield _event("error", {"status": error.status_code})
            return
        except ValueError:
            yield _event("error", {"status": 409})
            return
        except Exception:
            # Never send exception text, database details or model input to the browser.
            yield _event("error", {"status": 503})
            return

        # The chat service has committed at this point. Only general help gets
        # a model-written introduction; order data and decisions use saved text.
        if (
            narrator
            and result.get("intent") == "help"
            and result["text"].startswith("I’m the shop’s support assistant.")
        ):
            yield _event("progress", "Writing your reply")
            introduction = ""
            try:
                for chunk in narrator():
                    introduction += chunk
                    yield _event("text", chunk)
            except (OSError, ValueError):
                introduction = ""
            if introduction.strip():
                yield _event("welcome", introduction.strip())
        yield _event("reply", result)

    return StreamingResponse(
        events(),
        media_type=CONTENT_TYPE,
        headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"},
    )
