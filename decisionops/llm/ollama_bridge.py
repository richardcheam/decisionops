"""Let the local Docker demo use Ollama on the Linux host's loopback interface."""

from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address, ip_network
import json
import os


PORT = 11435
MAX_REQUEST = 256 * 1024
MAX_RESPONSE = 2 * 1024 * 1024


def relay_payload(path, request, chat_model, embedding_model, large_model=None):
    if not isinstance(request, dict):
        raise ValueError("Expected an object")
    if path == "/api/chat":
        model = request.get("model")
        allowed_models = {name for name in (chat_model, large_model) if name}
        if (
            not isinstance(model, str)
            or model not in allowed_models
            or type(request.get("stream")) is not bool
        ):
            raise PermissionError("Chat model or streaming mode is unavailable")
        return {**request, "keep_alive": -1 if model == chat_model else "60s"}, request["stream"]
    if not embedding_model or request.get("model") != embedding_model:
        raise PermissionError("Embedding model is unavailable")
    source = request.get("input")
    texts = source if isinstance(source, list) else [source]
    if not 1 <= len(texts) <= 32 or any(
        not isinstance(value, str) or not 1 <= len(value) <= 4096 for value in texts
    ):
        raise ValueError("Invalid embedding text")
    return {
        "model": embedding_model,
        "input": source,
        "truncate": False,
        "keep_alive": "60s",
    }, False


def serve(address, subnet, model, embedding_model=None, large_model=None):
    network = ip_network(subnet)
    if ip_address(address) not in network or not network.is_private or network.is_loopback:
        raise ValueError("Ollama bridge requires a private Docker network")

    class Relay(BaseHTTPRequestHandler):
        def forward(self):
            if ip_address(self.client_address[0]) not in network:
                self.send_error(403)
                return
            if (self.command, self.path) not in {
                ("GET", "/api/version"),
                ("POST", "/api/chat"),
                ("POST", "/api/embed"),
            }:
                self.send_error(404)
                return
            length = self.headers.get("Content-Length", "0")
            if not length.isdecimal() or len(length) > 7 or int(length) > MAX_REQUEST:
                self.send_error(413)
                return

            body = None
            streaming = False
            if self.command == "POST":
                try:
                    body = self.rfile.read(int(length))
                    payload, streaming = relay_payload(
                        self.path, json.loads(body), model, embedding_model, large_model
                    )
                    body = json.dumps(payload).encode()
                except PermissionError:
                    self.send_error(403)
                    return
                except (OSError, ValueError):
                    self.send_error(400)
                    return

            upstream = HTTPConnection("127.0.0.1", 11434, timeout=25)
            try:
                upstream.request(
                    self.command, self.path, body=body, headers={"Content-Type": "application/json"}
                )
                reply = upstream.getresponse()
                if streaming and reply.status == 200:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/x-ndjson")
                    self.end_headers()
                    remaining = MAX_RESPONSE
                    try:
                        while remaining:
                            line = reply.readline(min(remaining, 4097))
                            if not line or len(line) > 4096:
                                break
                            remaining -= len(line)
                            self.wfile.write(line)
                            self.wfile.flush()
                    except (OSError, HTTPException):
                        pass
                    return
                content = reply.read(MAX_RESPONSE + 1)
                if len(content) > MAX_RESPONSE:
                    raise ValueError("Ollama response is too large")
                status = reply.status
            except (OSError, HTTPException, ValueError):
                self.send_error(502)
                return
            finally:
                upstream.close()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            try:
                self.wfile.write(content)
            except (BrokenPipeError, ConnectionResetError):
                pass

        do_GET = do_POST = forward

        def setup(self):
            super().setup()
            self.connection.settimeout(30)

        def log_message(self, *_):
            pass

    ThreadingHTTPServer((address, PORT), Relay).serve_forever()


if __name__ == "__main__":
    serve(
        os.environ["COMMERCE_OLLAMA_BRIDGE_ADDRESS"],
        os.environ["COMMERCE_OLLAMA_BRIDGE_SUBNET"],
        os.environ["COMMERCE_LLM_MODEL"],
        os.environ.get("COMMERCE_POLICY_EMBEDDING_MODEL"),
        os.environ.get("COMMERCE_JUDGEMENT_LARGE_MODEL"),
    )
