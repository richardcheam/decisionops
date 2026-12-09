"""Opt-in chat events. Only completed business replies are authoritative."""

from contextvars import copy_context
import json
from queue import Queue
from threading import BoundedSemaphore, Thread

from fastapi import HTTPException
from fastapi.responses import StreamingResponse

CONTENT_TYPE = "text/event-stream"
_ASSISTANTS = BoundedSemaphore(4)


def _event(kind, value):
    return f"event: {kind}\ndata: {json.dumps(value, ensure_ascii=False)}\n\n"


def _live_reply(reply):
    if not _ASSISTANTS.acquire(blocking=False):
        raise HTTPException(503)
    updates = Queue()

    def work():
        try:
            result = reply(lambda update: updates.put(("progress", update)))
            updates.put(("reply", result))
        except Exception as error:
            updates.put(("error", error))
        finally:
            _ASSISTANTS.release()

    Thread(target=copy_context().run, args=(work,), daemon=True).start()
    while True:
        kind, payload = updates.get()
        if kind == "progress":
            # Structured activity steps are display-only, like progress text.
            yield _event("activity" if isinstance(payload, dict) else kind, payload)
        elif kind == "error":
            raise payload
        else:
            return payload


def stream_reply(reply, *, narrator=None, progress, live=False):
    def events():
        yield _event("progress", progress)
        try:
            result = (yield from _live_reply(reply)) if live else reply()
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
