"""Vendor calls, checked against recorded request and reply shapes (no network)."""

from __future__ import annotations

import json

import httpx
import pytest

from crossvet import providers
from crossvet.providers import AccountError, Outage, ProviderError, Reply


def recorder(handler):
    seen = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    return httpx.MockTransport(handle), seen


def sse(*events) -> httpx.Response:
    body = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
    return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})


def test_openai_streams_with_its_own_limit_field(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    transport, seen = recorder(lambda r: sse(
        {"model": "gpt-6-luna-2026", "choices": [{"delta": {"content": "Low "}}]},
        {"choices": [{"delta": {"content": "mileage."}, "finish_reason": "stop"}]},
        {"choices": [], "usage": {"prompt_tokens": 20, "completion_tokens": 3}}))
    items = list(providers.stream("openai:gpt-6-luna", [{"role": "user", "content": "q"}], 50, transport))
    assert items[:2] == ["Low ", "mileage."]
    reply = items[-1]
    assert (reply.text, reply.input_tokens, reply.output_tokens, reply.served_by) == ("Low mileage.", 20, 3, "gpt-6-luna-2026")
    body = json.loads(seen[0].content)
    assert body["max_completion_tokens"] == 50 and "max_tokens" not in body and body["model"] == "gpt-6-luna"
    assert seen[0].headers["authorization"] == "Bearer sk-test"


def test_anthropic_streams_from_its_messages_api(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    transport, seen = recorder(lambda r: sse(
        {"type": "message_start", "message": {"model": "claude-opus-5-5", "usage": {"input_tokens": 12}}},
        {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Yes."}},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 2}}))
    reply = providers.call("anthropic:claude-opus-5-5",
                           [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "q"}], 100, transport)
    assert (reply.text, reply.input_tokens, reply.output_tokens) == ("Yes.", 12, 2)
    body = json.loads(seen[0].content)
    assert seen[0].url == providers.ANTHROPIC_URL and body["system"] == "Be brief." and body["max_tokens"] == 100
    assert body["messages"] == [{"role": "user", "content": "q"}] and seen[0].headers["x-api-key"] == "sk-ant-test"


def test_openrouter_reports_real_cost(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-test")
    transport, seen = recorder(lambda r: sse({"choices": [{"delta": {"content": "x"}}], "usage": {"cost": 0.0021}}))
    assert providers.call("openrouter:openai/gpt-x", [{"role": "user", "content": "q"}], 10, transport).cost == 0.0021
    assert json.loads(seen[0].content)["usage"] == {"include": True} and seen[0].headers["x-title"] == "Crossvet"


def test_a_server_that_ignores_stream_still_works(monkeypatch):
    transport, _ = recorder(lambda r: httpx.Response(200, json={
        "choices": [{"message": {"content": "whole"}, "finish_reason": "length"}], "usage": {"prompt_tokens": 1}}))
    items = list(providers.stream("ollama:gemma3", [{"role": "user", "content": "q"}], 10, transport))
    assert items[0] == "whole" and items[-1].truncated


@pytest.mark.parametrize(("status", "text", "kind"), [
    (401, "bad key", AccountError), (402, "pay", AccountError), (429, "You exceeded your current quota", AccountError),
    (429, "rate limited, slow down", Outage), (500, "oops", Outage), (503, "busy", Outage),
    (408, "timeout", Outage), (400, "bad request", ProviderError), (404, "no such model", ProviderError)])
def test_account_refusals_are_told_apart_from_other_errors(monkeypatch, status, text, kind):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    transport, _ = recorder(lambda r: httpx.Response(status, text=text))
    with pytest.raises(ProviderError) as raised:
        providers.call("openai:gpt-6-luna", [{"role": "user", "content": "q"}], 10, transport)
    assert type(raised.value) is kind


def test_a_missing_key_is_named():
    with pytest.raises(ProviderError, match="ANTHROPIC_API_KEY is not set"):
        providers.call("anthropic:claude-opus-5-5", [{"role": "user", "content": "q"}])
    with pytest.raises(ProviderError, match="OPENAI_API_KEY is not set"):
        providers.call("openai:gpt-6-luna", [{"role": "user", "content": "q"}])


def test_images_are_converted_for_anthropic():
    system, turns = providers.anthropic_turns([{"role": "user", "content": [
        {"type": "text", "text": "What trim is this?"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
        {"type": "image_url", "image_url": {"url": "https://example.com/truck.jpg"}}]}])
    assert system == "" and turns[0]["content"] == [
        {"type": "text", "text": "What trim is this?"},
        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"}},
        {"type": "image", "source": {"type": "url", "url": "https://example.com/truck.jpg"}}]
    with pytest.raises(ProviderError, match="not supported"):
        providers.anthropic_turns([{"role": "user", "content": [{"type": "input_audio"}]}])


def test_model_names_need_a_known_provider():
    assert providers.split("openrouter:anthropic/claude") == ("openrouter", "anthropic/claude")
    for bad in ("gpt-6", "nope:x", "openai:"):
        with pytest.raises(ProviderError):
            providers.split(bad)


def test_ollama_needs_no_key_and_local_needs_an_address(monkeypatch):
    assert providers.available("ollama") and not providers.available("local")
    monkeypatch.setenv("LOCAL_BASE_URL", "http://127.0.0.1:1234/v1")
    assert providers.available("local")


def test_reply_defaults():
    assert Reply("x", "m").tool_calls == []


@pytest.mark.parametrize("error", [httpx.ConnectError("no route"), httpx.ReadTimeout("slow")])
def test_no_connection_and_a_time_limit_are_outages(monkeypatch, error):
    from crossvet import relay

    monkeypatch.setenv("OPENAI_API_KEY", "x")

    def fail(request):
        raise error

    transport, messages = httpx.MockTransport(fail), [{"role": "user", "content": "q"}]
    with pytest.raises(Outage):
        providers.call("openai:gpt-6-luna", messages, 10, transport)
    with pytest.raises(Outage):
        list(providers.stream("openai:gpt-6-luna", messages, 10, transport))
    with pytest.raises(Outage):
        relay.send("openai:gpt-6-luna", {"messages": messages}, {}, transport)
    with pytest.raises(Outage):
        list(relay.send_stream("openai:gpt-6-luna", {"messages": messages}, {}, transport))


OLLAMA = "ollama:gemma3"
CLOSED = "cannot connect to Ollama at {}: check that Ollama is running there (on a Mac, open the Ollama app), then ask again"


def failures(model, error, kind=Outage):
    """Return the error text of each of the four ways to call a model."""
    from crossvet import relay

    def fail(request):
        raise error

    transport, messages = httpx.MockTransport(fail), [{"role": "user", "content": "q"}]
    ways = (lambda: providers.call(model, messages, 10, transport), lambda: list(providers.stream(model, messages, 10, transport)),
            lambda: relay.send(model, {"messages": messages}, {}, transport),
            lambda: list(relay.send_stream(model, {"messages": messages}, {}, transport)))
    said = set()
    for way in ways:
        with pytest.raises(ProviderError) as caught:
            way()
        assert type(caught.value) is kind
        assert kind is Outage or (caught.value.__cause__ is None and caught.value.__context__ is None)
        said.add(str(caught.value))
    return said


@pytest.mark.parametrize("base, shown", [
    ("", "localhost:11434"), ("http://box.example:1234/v1/", "box.example:1234"), ("http://user:pw@box.example:1234/v1?x=1", "box.example:1234"),
    ("http://box.example/v1", "box.example:80"), ("https://box.example/v1", "box.example:443"), ("http://[::1]:11434/v1", "[::1]:11434"),
    ("http://localhost:0/v1", "localhost:0")])
def test_ollama_that_is_not_running_says_what_to_do(monkeypatch, base, shown):
    monkeypatch.setenv("OLLAMA_BASE_URL", base)
    assert failures(OLLAMA, httpx.ConnectError("refused")) == {CLOSED.format(shown)}


def test_other_connection_errors_keep_their_text(monkeypatch):
    monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    monkeypatch.setenv("LOCAL_BASE_URL", "http://localhost:1234/v1")
    assert failures(OLLAMA, httpx.ReadTimeout("slow")) == {"ReadTimeout calling localhost"}
    assert failures(OLLAMA, httpx.ConnectTimeout("slow")) == {"ConnectTimeout calling localhost"}
    assert failures("local:m", httpx.ConnectError("refused")) == {"ConnectError calling localhost"}
    monkeypatch.setenv("LOCAL_BASE_URL", "http://localhost:11434/v1")  # Ollama's address, used as another provider
    assert failures("local:m", httpx.ConnectError("refused")) == {"ConnectError calling localhost"}
    assert failures("openai:gpt-6-luna", httpx.ConnectError("no route")) == {"ConnectError calling api.openai.com"}


BAD_ADDRESSES = ["http://localhost:abc/v1", "http://localhost:99999/v1", "http://localhost:-1/v1", "http://[::1/v1", "http://xn--/v1",
                 "http://user:made/up@box:1/v1"]


@pytest.mark.parametrize("base", BAD_ADDRESSES)
@pytest.mark.parametrize("name, model", [("OLLAMA_BASE_URL", OLLAMA), ("LOCAL_BASE_URL", "local:m")])
def test_an_address_that_cannot_be_read_names_the_setting(monkeypatch, name, model, base):
    monkeypatch.setenv(name, base)
    said = {f"{name} is not a valid address: write it like http://localhost:11434/v1"}  # and nothing of the address itself
    assert failures(model, httpx.ConnectError("not reached"), ProviderError) == said


def test_an_address_without_http_keeps_its_text(monkeypatch):
    monkeypatch.setenv("OLLAMA_BASE_URL", "localhost:11434")
    assert failures(OLLAMA, httpx.UnsupportedProtocol("no scheme")) == {"UnsupportedProtocol calling "}
