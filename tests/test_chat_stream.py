from importlib.util import find_spec
import json
import unittest


@unittest.skipUnless(find_spec("fastapi") and find_spec("httpx"), "Requires Commerce API extras")
class ChatStreamTests(unittest.TestCase):
    def collect(self, reply, narrator=None):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from decisionops.chat.stream import stream_reply

        app = FastAPI()

        @app.get("/")
        def chat():
            return stream_reply(reply, narrator=narrator, progress="Checking")

        with TestClient(app) as client, client.stream("GET", "/") as response:
            self.assertEqual(response.headers["x-accel-buffering"], "no")
            lines = [line for line in response.iter_lines() if line]
        return [
            (name.removeprefix("event: "), json.loads(data.removeprefix("data: ")))
            for name, data in zip(lines[::2], lines[1::2])
        ]

    def test_public_welcome_streams_without_changing_the_saved_reply(self):
        reply = {
            "intent": "help",
            "text": "I’m the shop’s support assistant. Ask about your order.",
        }
        events = self.collect(lambda: reply, lambda: iter(("Happy", " to help!")))
        self.assertEqual(
            events,
            [
                ("progress", "Checking"),
                ("progress", "Writing your reply"),
                ("text", "Happy"),
                ("text", " to help!"),
                ("welcome", "Happy to help!"),
                ("reply", reply),
            ],
        )

    def test_incomplete_model_stream_falls_back_to_verified_reply(self):
        reply = {"intent": "help", "text": "I’m the shop’s support assistant."}

        def failure():
            yield "Hello"
            raise TimeoutError()

        events = self.collect(lambda: reply, failure)
        self.assertNotIn("welcome", [name for name, _ in events])
        self.assertEqual(events[-1], ("reply", reply))

    def test_business_outcomes_never_use_the_narrator(self):
        def unexpected():
            self.fail("Business outcomes must use the saved result")

        reply = {"intent": "report_nonreceipt", "text": "Report received", "case_id": "CASE-1"}
        self.assertEqual(self.collect(lambda: reply, unexpected)[-1], ("reply", reply))

    def test_errors_omit_internal_details(self):
        from fastapi import HTTPException

        def missing():
            raise HTTPException(404, "private details")

        self.assertEqual(self.collect(missing)[-1], ("error", {"status": 404}))
