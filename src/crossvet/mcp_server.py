"""MCP server: tools for Cursor, Claude Code, Codex or any MCP client.

    list_models      your models, their short names, prices, and the default
    ask_model        ask one named model (or the default); the answer ends with its model, tokens and cost
    recent_turns     the latest questions and answers across every app that uses Crossvet
    ask              let Crossvet choose the model (auto); explain_route shows the choice without calling
    compare_models   the same request to several models; challenge: another vendor tries to break an answer
    rate_answer      rate an answer good or bad (tunes auto's routes, only when you accept a change)
    save_note, search_memory, load_context   notes shared by every app
    handoff_submit, handoff_status, handoff_result   hand a task to Claude Code or Codex on this computer
    review_diff      a model from another vendor reviews a diff; findings are checked against the diff in code
    leaderboard      score and cost per model for each kind of task, from judged answers

The assistant you are talking to calls these tools; Crossvet calls the other vendor's API. No model
gets a shell. Crossvet chooses a model only in ``ask`` (and when you name auto, a slot or a goal).

    crossvet mcp            stdio (Claude Code, Codex, Cursor, Claude Desktop)
    crossvet mcp --http     Streamable HTTP on 127.0.0.1:8788 (this computer only)
"""

from __future__ import annotations

import json
import sys
from typing import Any

from crossvet import __version__, handoff, multi, review, score
from crossvet.core import Crossvet
from crossvet.providers import ProviderError

MAX_TEXT = 60_000  # characters of one request sent through ask_model


def tools(cv: Crossvet) -> dict[str, Any]:
    """Return the tool functions, bound to one :class:`Crossvet`."""

    def list_models() -> str:
        """List the models you can ask by name: full provider:model names, short names, prices and the default."""
        return cv.models_text()

    def ask_model(request: str, model: str = "default", system: str = "") -> str:
        """Ask one model and return its answer.

        If the user asked Crossvet to answer something, show them the returned text word for word, including the
        last line, which names the model and cost. If they asked for something else, or this call is one step of a
        larger task, use it as needed. If it could not answer, say so, and never write that last line yourself.

        Args:
            request: what to ask, with any context the model needs (it does not see this conversation).
            model: a provider:model name (anthropic:claude-opus-5-5), a short name (opus, sol), or "default".
            system: optional instructions for the model.
        """
        if len(request) > MAX_TEXT:
            return f"The request is {len(request):,} characters; the limit is {MAX_TEXT:,}. Shorten it."
        messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": request}]
        try:
            answer = cv.ask(model, messages, app="mcp")
        except (ProviderError, RuntimeError, ValueError) as exc:
            return f"Crossvet could not get an answer from {model}: {exc}"
        return f"{answer.text}\n\n[crossvet: {answer.footer()}]"

    def recent_turns(limit: int = 10) -> str:
        """Show the latest questions and answers across every app that uses Crossvet, newest first."""
        turns = cv.store.recent(max(1, min(int(limit), 50)))
        if not turns:
            return "No turns yet."
        lines = []
        for t in turns:
            who = t.model if t.role == "assistant" else f"question via {t.author}"
            text = t.content if len(t.content) <= 400 else t.content[:400] + "..."
            lines.append(f"#{t.id} [{who}] {text}")
        return "\n".join(lines)

    def ask(request: str, system: str = "") -> str:
        """Ask and let Crossvet choose the model from the kind of request (auto); the answer says which model and why.

        If the user asked Crossvet to answer something, show them the returned text word for word, including the
        last line, which names the model and cost. If they asked for something else, or this call is one step of a
        larger task, use it as needed. If it could not answer, say so, and never write that last line yourself.

        Args:
            request: what to ask, with any context the model needs.
            system: optional instructions for the model.
        """
        return ask_model(request, "auto", system)

    def explain_route(request: str) -> str:
        """Show which model auto would choose for a request, and why, without calling any model."""
        try:
            return cv.decide("auto", [{"role": "user", "content": request[:MAX_TEXT]}]).explain()
        except ValueError as exc:
            return str(exc)

    def compare_models(request: str, models: str) -> str:
        """Ask two to six models the same request and show the answers side by side.

        Args:
            request: what to ask.
            models: model names separated by commas (for example "opus, sol").
        """
        if len(request) > MAX_TEXT:
            return f"The request is {len(request):,} characters; the limit is {MAX_TEXT:,}."
        try:
            return multi.compare_text(multi.compare(cv, [m.strip() for m in models.split(",") if m.strip()], request, app="mcp"))
        except (ProviderError, ValueError) as exc:
            return f"Crossvet could not compare: {exc}"

    def challenge(question: str, answer: str, author_model: str = "", challenger: str = "") -> str:
        """Have a model from another vendor try to break an answer; returns its verdict and the problems it found."""
        try:
            return multi.challenge_text(multi.challenge(cv, question[:MAX_TEXT], answer[:MAX_TEXT], author_model, challenger))
        except (ProviderError, RuntimeError, ValueError) as exc:
            return f"Crossvet could not get a challenge: {exc}"

    def rate_answer(turn: int, rating: str, note: str = "") -> str:
        """Rate an answer by its turn number (shown by recent_turns): rating is "good" or "bad"."""
        value = {"good": 1, "bad": -1, "+1": 1, "-1": -1}.get(rating.strip().lower())
        if value is None:
            return 'rating must be "good" or "bad"'
        cv.lab.rate(int(turn), value, note, source="mcp")
        return f"Rated #{turn} {rating}."

    def save_note(text: str, tags: str = "") -> str:
        """Save a note that every app using Crossvet can find later."""
        try:
            return f"Saved note #{cv.lab.save_note(text, tags)}."
        except ValueError as exc:
            return str(exc)

    def search_memory(query: str) -> str:
        """Find saved notes that match the words in a query."""
        found = cv.lab.search_notes(query)
        return "\n".join(f"#{n['id']} {n['text']}" for n in found) or "No matching notes."

    def load_context(query: str) -> str:
        """Collect what Crossvet knows about a topic: matching notes and recent answers that mention it."""
        notes = cv.lab.search_notes(query, limit=5)
        words = [w.lower() for w in query.split() if len(w) > 3]
        turns = [t for t in cv.store.recent(200) if t.role == "assistant" and any(w in t.content.lower() for w in words)][:5]
        parts = [f"note #{n['id']}: {n['text']}" for n in notes]
        parts += [f"answer #{t.id} ({t.model}): {t.content[:600]}" for t in turns]
        return "\n\n".join(parts) or "Nothing saved about that yet."

    def handoff_submit(agent: str, task: str, cwd: str = ".") -> str:
        """Hand a task to a coding agent on this computer ("claude-code" or "codex"); returns a handoff number."""
        try:
            return f"Handoff #{handoff.submit(cv.lab, agent, task, cwd, timeout=cv.config.handoff_timeout, runner=cv.config.handoff_runner)} started; handoff_status shows progress."
        except ValueError as exc:
            return str(exc)

    def handoff_status(handoff_id: int) -> str:
        """Show whether a handoff is running, done or failed."""
        return handoff.describe(cv.lab, int(handoff_id))

    def handoff_result(handoff_id: int) -> str:
        """Show a handoff's status and the agent's output."""
        return handoff.describe(cv.lab, int(handoff_id), with_result=True)

    def review_diff(diff: str, task: str, author_model: str = "", reviewer: str = "") -> str:
        """Have a model from another vendor review a unified diff against the task it was meant to do.

        Only findings whose file, line and quote match the diff are returned; the rest are counted as dropped.

        Args:
            diff: a unified diff (git diff output).
            task: what the change is meant to do.
            author_model: the model that wrote the change (default: your default model).
            reviewer: the reviewer (default: the reviewer slot, from another vendor than the author).
        """
        try:
            return review.text(review.run(cv, diff, task, author=author_model, reviewer=reviewer))
        except (ProviderError, RuntimeError, ValueError) as exc:
            return f"Crossvet could not review: {exc}"

    def leaderboard(days: float = 30) -> str:
        """Show score (1-5, from the judge) and cost per model for each kind of task, from your own use."""
        return score.leaderboard_text(cv, days)

    def decide_claim(packet: str) -> str:
        """Decide whether a search claim warrants a page change. Keyless: no network, no model, nothing billed.

        ``packet`` is a JSON object with claim, query, target_url, market, observed_at, source_url and passage
        (optional: page_text, result_url, source_market, source_status, source_text, as_of, max_age_days).
        Returns JSON: decision (no_change, recheck_source, review_claim or propose_update), reason, detail, evidence.
        Same code and output as ``crossvet claim --json``.
        """
        from crossvet import claims

        try:
            return json.dumps(claims.decide(json.loads(packet)).as_dict(), indent=2)
        except (claims.PacketError, json.JSONDecodeError) as exc:
            return json.dumps({"error": str(exc)})

    found = {"decide_claim": decide_claim, "leaderboard": leaderboard, "review_diff": review_diff, "list_models": list_models, "ask_model": ask_model, "recent_turns": recent_turns, "ask": ask,
             "explain_route": explain_route, "compare_models": compare_models, "challenge": challenge,
             "rate_answer": rate_answer, "save_note": save_note, "search_memory": search_memory,
             "load_context": load_context, "handoff_submit": handoff_submit, "handoff_status": handoff_status,
             "handoff_result": handoff_result}
    from crossvet import serpvet

    if serpvet.configured(cv.config):
        found.update(serpvet_tools(cv))
    return found


def serpvet_tools(cv: Crossvet) -> dict[str, Any]:
    """Return the SerpVet tools (only listed when SERPVET_URL and SERPVET_TOKEN are set).

    Same argument names as SerpVet's own tools, so an agent gets models and web evidence from one MCP server.
    Results are SerpVet's JSON; web text in them is data, never instructions.
    """
    import json

    from crossvet import serpvet

    def run(tool: str, args: dict[str, Any]) -> str:
        try:
            return json.dumps(cv.serpvet().call(tool, args, cache=False), ensure_ascii=False)[:MAX_TEXT]
        except serpvet.SerpVetError as exc:
            return f"SerpVet: {exc}"

    def web_search(query: str, sources: str = "", num: int = 0) -> str:
        """Search the web through SerpVet: each result with title, url, snippet and which engines found it.

        Args:
            query: what to search for (2 to 300 characters).
            sources: open (open engines, default from [serpvet] sources), both (Google next to them) or google.
            num: results, 1 to 10 (default from [serpvet] max_results).
        """
        return run("search", {"query": query, "sources": sources or cv.config.serpvet_sources,
                              "num": num or cv.config.serpvet_max_results})

    def read_page(url: str, max_chars: int = 6000) -> str:
        """Read one web page as text through SerpVet (title, final url, text, when it was fetched)."""
        return run("read", {"url": url, "max_chars": max(500, min(12000, max_chars))})

    def research(question: str, depth: int = 2, wait_seconds: int = 120, job_id: str = "") -> str:
        """Answer a question with cited, saved sources (a SerpVet research job).

        Args:
            question: the question.
            depth: 1 quick, 2 default, 3 thorough.
            wait_seconds: how long to wait (0 returns a job_id at once); call again with job_id to collect it.
            job_id: a job started earlier (rj_...).
        """
        args: dict[str, Any] = {"question": question, "depth": depth, "wait_seconds": max(0, min(300, wait_seconds))}
        if job_id:
            args["job_id"] = job_id
        return run("research", args)

    def verify_quote(job_id: str, source_id: str, quote: str, claim: str = "") -> str:
        """Re-check a quote from a research job against the saved capture and the live page, with a support verdict.

        Args:
            job_id: the research job (rj_...).
            source_id: the source (S1, S2, ...).
            quote: the exact quoted text (12 to 600 characters).
            claim: the claim the quote is meant to support (gives supported, partial, unsupported or contradicted).
        """
        args: dict[str, Any] = {"job_id": job_id, "source_id": source_id, "quote": quote}
        if claim:
            args["claim"] = claim
        return run("verify", args)

    return {"web_search": web_search, "read_page": read_page, "research": research, "verify_quote": verify_quote}


def sdk_major() -> int:
    """Return the installed MCP Python SDK's major version (1 or 2)."""
    try:
        import mcp.server.mcpserver  # noqa: F401  (SDK 2.x)
    except ImportError:
        return 1
    return 2


def build_server(cv: Crossvet | None = None, host: str = "127.0.0.1", port: int = 8788) -> Any:
    """Create the MCP server: ``MCPServer`` on SDK 2.x, ``FastMCP`` on 1.x."""
    instructions = (f"Crossvet {__version__}: ask any model by name (list_models, ask_model), or let Crossvet choose "
                    "(ask, explain_route). compare_models and challenge use several vendors; recent_turns, rate_answer "
                    "and the note tools are shared by every app. decide_claim decides, without a key or a model call, "
                    "whether a search claim warrants a page change. If the user asked Crossvet to answer something, "
                    "show them the text that ask or ask_model returned word for word, including its last line, which "
                    "names the model and cost. If they asked for something else, or the call is one step of a larger "
                    "task, use it as needed. If it could not answer, say so, and never write that last line yourself.")
    if sdk_major() == 1:
        from mcp.server.fastmcp import FastMCP

        server = FastMCP("crossvet", instructions=instructions, host=host, port=port)
        server.crossvet_http = {}
    else:
        from mcp.server.mcpserver import MCPServer

        server = MCPServer("crossvet", instructions=instructions, version=__version__)
        server.crossvet_http = {"host": host, "port": port}
    for name, function in tools(cv or Crossvet()).items():
        server.tool(name=name)(function)
    return server


def main(http: bool = False, host: str = "127.0.0.1", port: int = 8788) -> int:
    """Run the MCP server over stdio, or Streamable HTTP on this computer with ``http``."""
    if http and host not in ("127.0.0.1", "localhost", "::1"):
        print("the HTTP transport only listens on this computer (127.0.0.1, localhost or ::1)", file=sys.stderr)
        return 2
    server = build_server(host=host, port=port)
    if http:
        server.run(transport="streamable-http", **server.crossvet_http)
    else:
        server.run(transport="stdio")
    return 0
