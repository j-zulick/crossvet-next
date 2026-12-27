"""Ollama that is not running: what the person sees, over real connections on this computer."""

from __future__ import annotations

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from crossvet import cli, mcp_server, server
from crossvet.config import parse
from crossvet.core import Crossvet
from crossvet.store import Store

OLLAMA, LOCAL = "ollama:gemma3", "local:small"


@pytest.fixture
def closed(monkeypatch):
    """Point Ollama at a port where nothing listens; return the message to expect."""
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    monkeypatch.setenv("OLLAMA_BASE_URL", f"http://127.0.0.1:{port}/v1")
    return (f"cannot connect to Ollama at 127.0.0.1:{port}: check that Ollama is running there "
            "(on a Mac, open the Ollama app), then ask again")


@pytest.fixture
def local_server(monkeypatch):
    """A small OpenAI-style server that answers every question."""

    class Answers(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            said = json.dumps({"choices": [{"message": {"role": "assistant", "content": "Three questions."}, "finish_reason": "stop"}],
                               "usage": {"prompt_tokens": 5, "completion_tokens": 3}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(said)))
            self.end_headers()
            self.wfile.write(said)

        def log_message(self, *args):
            pass

    answering = HTTPServer(("127.0.0.1", 0), Answers)
    threading.Thread(target=answering.serve_forever, daemon=True).start()
    monkeypatch.setenv("LOCAL_BASE_URL", f"http://127.0.0.1:{answering.server_port}/v1")
    yield
    answering.shutdown()
    answering.server_close()


def crossvet(**changes):
    return Crossvet(parse({"default_model": OLLAMA, "models": [OLLAMA], **changes}, "test"), Store())


def test_the_command_line_and_the_mcp_tool_say_what_to_do(closed, monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("CROSSVET_DB", str(tmp_path / "chat.db"))
    assert cli.main(["ask", "-m", OLLAMA, "What is a good first question?"]) != 0
    assert closed in capsys.readouterr().err
    assert closed in mcp_server.tools(crossvet())["ask_model"]("What is a good first question?", model=OLLAMA)


def test_auto_still_moves_on_to_the_next_model(closed, local_server):
    slot = [OLLAMA, LOCAL]
    cv = crossvet(slots={"quick": slot, "balanced": slot, "strong": slot})
    answer = cv.ask("auto", [{"role": "user", "content": "What is a good first question?"}])
    assert answer.model == LOCAL and answer.text == "Three questions."
    assert closed[:40] in json.dumps(answer.decision)


def test_an_address_that_cannot_be_read_everywhere(local_server, monkeypatch, tmp_path, capsys):
    from starlette.testclient import TestClient

    monkeypatch.setenv("OLLAMA_BASE_URL", "http://localhost:abc/v1")
    monkeypatch.setenv("CROSSVET_DB", str(tmp_path / "chat.db"))
    said = "OLLAMA_BASE_URL is not a valid address"
    assert cli.main(["ask", "-m", OLLAMA, "Hello?"]) != 0
    err = capsys.readouterr().err
    assert said in err and "Traceback" not in err
    slot = [OLLAMA, LOCAL]
    cv = crossvet(slots={"quick": slot, "balanced": slot, "strong": slot})
    assert said in mcp_server.tools(cv)["ask_model"]("Hello?", model=OLLAMA)
    reply = TestClient(server.create_app(cv, token="")).post("/v1/chat/completions", json={
        "model": OLLAMA, "messages": [{"role": "user", "content": "Hello?"}]})
    assert reply.status_code == 502 and said in reply.text
    assert cv.ask("auto", [{"role": "user", "content": "What is a good first question?"}]).model == LOCAL
