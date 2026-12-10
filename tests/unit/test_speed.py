"""Speed and cost per model in `crossvet report`: median seconds, seconds to the first streamed piece,
output characters per second and cost per 1,000 output characters. A missing number is blank, never 0."""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx

from crossvet import care, providers, relay
from crossvet.providers import Reply

Q = [{"role": "user", "content": "How many miles is too many for a 2019 Tacoma?"}]


def clock(*ticks: float) -> SimpleNamespace:
    """A stand-in for the time module whose monotonic() returns the given ticks in order."""
    it = iter(ticks)
    return SimpleNamespace(monotonic=lambda: next(it), time=lambda: 0.0)


def sse(*events) -> httpx.Response:
    body = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
    return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})


def test_a_streamed_answer_records_the_seconds_to_its_first_piece(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    transport = httpx.MockTransport(lambda r: sse(
        {"choices": [{"delta": {"content": "Low "}}]},
        {"choices": [{"delta": {"content": "mileage."}, "finish_reason": "stop"}]}))
    monkeypatch.setattr(providers, "time", clock(10.0, 10.4, 11.5))  # start, first piece, end
    reply = providers.call("openai:gpt-6-luna", Q, 50, transport)
    assert (reply.first_piece_seconds, reply.seconds) == (0.4, 1.5)


def test_an_answer_that_came_in_one_piece_has_no_first_piece_time(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    whole = {"choices": [{"message": {"content": "Low mileage."}, "finish_reason": "stop"}],
             "usage": {"prompt_tokens": 20, "completion_tokens": 3}}
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json=whole))
    monkeypatch.setattr(providers, "time", clock(10.0, 12.0))
    reply = providers.call("openai:gpt-6-luna", Q, 50, transport)
    assert reply.text == "Low mileage." and reply.seconds == 2.0 and reply.first_piece_seconds is None


def test_the_relay_counts_the_first_delta_with_text_not_the_role_only_one(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    transport = httpx.MockTransport(lambda r: sse(
        {"choices": [{"delta": {"role": "assistant", "content": ""}}]},
        {"choices": [{"delta": {"content": "Yes."}}]},
        {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 12, "completion_tokens": 2}}))
    items: list = []  # the clock reads one second per item already received, so it tells the deltas apart
    monkeypatch.setattr(relay, "time", SimpleNamespace(monotonic=lambda: 5.0 + len(items), time=lambda: 0.0))
    for item in relay.send_stream("openrouter:z-ai/glm-5", {"messages": Q}, transport=transport):
        items.append(item)
    assert items[0] == {"delta": {"role": "assistant", "content": ""}, "finish_reason": None}
    assert items[-1].text == "Yes." and (items[-1].first_piece_seconds, items[-1].seconds) == (1.0, 3.0)


def test_the_report_shows_speed_and_cost_per_model_and_leaves_missing_numbers_blank(cv, fake):
    fake.on("openai:gpt-6-luna",
            Reply("a" * 1000, "openai:gpt-6-luna", 10, 250, cost=0.002, seconds=2.0, first_piece_seconds=0.5),
            Reply("b" * 3000, "openai:gpt-6-luna", 10, 750, cost=0.004, seconds=4.0, first_piece_seconds=0.9),
            Reply("c" * 2000, "openai:gpt-6-luna", 10, 500, cost=0.003, seconds=3.0))  # came in one piece
    fake.on("anthropic:claude-opus-5-5", Reply("d" * 500, "anthropic:claude-opus-5-5", 10, 120, cost=None, seconds=0.0))
    for _ in range(3):
        cv.ask("luna", Q)
    cv.ask("claude", Q)
    luna = care.summary(cv, 0)["per_model"]["openai:gpt-6-luna"]
    assert luna["median_seconds"] == 3.0
    assert luna["median_first_piece"] == 0.7  # median of 0.5 and 0.9; the one-piece answer is skipped, not 0
    assert luna["chars_per_second"] == 6000 / 9.0
    assert round(luna["usd_per_1k_chars"], 6) == 0.0015
    report = care.report(cv, 0)
    assert "| Median s | First piece s | Output chars/s | $ per 1k chars |" in report
    assert "| `openai:gpt-6-luna` | 3 | $0.0090 | 0 | 0 | 3.00 | 0.70 | 667 | $0.0015 |" in report
    claude = next(line for line in report.splitlines() if "claude-opus-5-5" in line)
    assert claude.endswith("| 1 | $0.0024 | 0 | 0 |  |  |  | $0.0049 |")  # no stored time: blank, never 0
