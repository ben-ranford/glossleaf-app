"""A deterministic OpenAI-compatible LM Studio stub for end-to-end tests."""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler
from typing import cast


class LMStudioStub(BaseHTTPRequestHandler):
    """Return one valid hint for every request-local alias without retaining text."""

    requested_models = False
    requested_chat = False

    def log_message(self, format: str, *args: object) -> None:
        pass

    def _json(self, payload: dict[str, object]) -> None:
        body = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path != "/v1/models":
            self.send_error(404)
            return
        type(self).requested_models = True
        self._json({"data": [{"id": "stub-model"}]})

    def do_POST(self) -> None:
        if self.path != "/v1/chat/completions":
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length", "0"))
        request = cast(dict[str, object], json.loads(self.rfile.read(length)))
        messages = request.get("messages")
        if not isinstance(messages, list) or len(messages) < 2:
            self.send_error(400)
            return
        user = messages[1]
        if not isinstance(user, dict) or not isinstance(user.get("content"), str):
            self.send_error(400)
            return
        payload = cast(dict[str, object], json.loads(user["content"]))
        if payload.get("task") == "discover":
            content: dict[str, object] = {"expressions": []}
        else:
            terms = payload.get("terms", [])
            records: list[dict[str, object]] = []
            if isinstance(terms, list):
                for term in terms:
                    if isinstance(term, dict) and isinstance(term.get("id"), str):
                        records.append(
                            {
                                "id": term["id"],
                                "gloss": "water current",
                                "skip": False,
                            }
                        )
            content = {
                "records": records,
            }
        type(self).requested_chat = True
        self._json(
            {
                "id": "stub-response",
                "choices": [{"message": {"content": json.dumps(content)}}],
                "usage": {"prompt_tokens": 4, "completion_tokens": 2},
            }
        )
