import dataclasses
import json
import uuid

import pytest
from fastapi.testclient import TestClient

from app import llm, main
from app.prompts import REFUSAL_AR, REFUSAL_EN, load_knowledge, system_prompt


@pytest.fixture
def client(monkeypatch):
    captured = {}

    async def fake_stream(settings, messages, meta=None):
        captured["messages"] = messages
        if meta is not None:
            meta["model"] = "test/model"
        for part in ["Erasmus+ ", "is great."]:
            yield part

    monkeypatch.setattr(llm, "stream_chat", fake_stream)
    monkeypatch.setattr(main, "settings", dataclasses.replace(main.settings, answer_cache_days=0))
    main.limiter._hits.clear()
    c = TestClient(main.app)
    c.captured = captured
    return c


def parse_events(text):
    events = []
    for block in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.split("\n"))
        events.append((lines["event"], json.loads(lines["data"])))
    return events


def test_index_and_health(client):
    assert client.get("/").status_code == 200
    assert client.get("/healthz").json() == {"status": "ok"}


def test_chat_streams_tokens_with_system_prompt(client):
    r = client.post("/api/chat", json={"messages": [{"role": "user", "content": "What is Erasmus+?"}]})
    assert r.status_code == 200
    events = parse_events(r.text)
    assert "".join(d for e, d in events if e == "token") == "Erasmus+ is great."
    assert events[-1][0] == "done"
    sent = client.captured["messages"]
    assert sent[0]["role"] == "system" and "Erasmus+" in sent[0]["content"]
    assert sent[-1] == {"role": "user", "content": "What is Erasmus+?"}


CONV = "0f8e2a6c-1111-4222-8333-944455556666"


def test_chat_logs_exchange_and_accepts_feedback(client):
    r = client.post(
        "/api/chat",
        json={"messages": [{"role": "user", "content": "Erasmus Mundus?"}], "conversation_id": CONV},
    )
    meta = [d for e, d in parse_events(r.text) if e == "meta"]
    assert meta and isinstance(meta[0]["message_id"], int)
    message_id = meta[0]["message_id"]

    turns = main.store.conversation(CONV)
    assert turns[-1]["question"] == "Erasmus Mundus?"
    assert turns[-1]["answer"] == "Erasmus+ is great."
    assert turns[-1]["status"] == "answered" and turns[-1]["model"] == "test/model"

    ok = client.post("/api/feedback", json={"message_id": message_id, "conversation_id": CONV, "rating": 1})
    assert ok.status_code == 204
    assert main.store.conversation(CONV)[-1]["rating"] == 1
    wrong_conv = {"message_id": message_id, "conversation_id": "deadbeef-0000", "rating": -1}
    assert client.post("/api/feedback", json=wrong_conv).status_code == 404


def test_refusals_are_classified(client, monkeypatch):
    async def refusing(settings, messages, meta=None):
        yield REFUSAL_AR

    monkeypatch.setattr(llm, "stream_chat", refusing)
    conv = "aaaaaaaa-2222-4333-8444-555566667777"
    client.post(
        "/api/chat", json={"messages": [{"role": "user", "content": "ما عاصمة فرنسا؟"}], "conversation_id": conv}
    )
    assert main.store.conversation(conv)[-1]["status"] == "refused"


def ask(client, text, conv=None):
    body = {"messages": [{"role": "user", "content": text}], "conversation_id": conv or str(uuid.uuid4())}
    r = client.post("/api/chat", json=body)
    return r, (parse_events(r.text) if r.status_code == 200 else [])


def test_cut_off_answer_is_flagged_and_never_cached(client, monkeypatch):
    async def cut_off(settings, messages, meta=None):
        meta["finish_reason"] = "length"
        yield "**12 October"

    monkeypatch.setattr(llm, "stream_chat", cut_off)
    monkeypatch.setattr(main, "settings", dataclasses.replace(main.settings, answer_cache_days=7))
    question = f"Long deadlines question {uuid.uuid4().hex[:6]}?"
    conv = str(uuid.uuid4())
    _, events = ask(client, question, conv)
    text = "".join(d for e, d in events if e == "token")
    assert text.startswith("**12 October") and "cut off" in text
    assert main.store.conversation(conv)[-1]["status"] == "incomplete"
    assert main.store.cached_answer(main.normalize_question(question), 7) is None


def test_quota_exhaustion_gives_clear_message(client, monkeypatch):
    async def quota(settings, messages, meta=None):
        raise llm.QuotaExceeded("daily")
        yield ""  # pragma: no cover

    monkeypatch.setattr(llm, "stream_chat", quota)
    _, events = ask(client, "ما هي منحة موندوس؟")
    assert events[0][0] == "error" and "02:00" in events[0][1]


def test_meaningless_input_is_refused_without_calling_the_model(client):
    conv = str(uuid.uuid4())
    _, events = ask(client, "ttttt ???", conv)
    assert "".join(d for e, d in events if e == "token") == REFUSAL_EN
    assert "messages" not in client.captured
    row = main.store.conversation(conv)[-1]
    assert row["model"] == "local" and row["status"] == "refused"


def test_identical_first_question_is_served_from_cache(client, monkeypatch):
    monkeypatch.setattr(main, "settings", dataclasses.replace(main.settings, answer_cache_days=7))
    question = f"Cache test question {uuid.uuid4().hex[:6]}?"
    ask(client, question)
    client.captured.clear()
    conv = str(uuid.uuid4())
    _, events = ask(client, "  " + question.upper().rstrip("?") + "!! ", conv)
    assert "".join(d for e, d in events if e == "token") == "Erasmus+ is great."
    assert "messages" not in client.captured  # model not called
    assert main.store.conversation(conv)[-1]["model"] == "cache"


def test_fair_use_limit_per_visitor(client, monkeypatch):
    used = main.store.model_calls_last_24h(main.hash_client("testclient", main.settings.ip_hash_salt))
    monkeypatch.setattr(main, "settings", dataclasses.replace(main.settings, fair_use_per_day=used + 1))
    assert ask(client, "First Erasmus question")[0].status_code == 200
    r, _ = ask(client, "Second Erasmus question")
    assert r.status_code == 429 and "fair-use" in r.json()["detail"]
    assert ask(client, "zzzz")[0].status_code == 200  # local answers never count or get blocked


def test_long_questions_are_rejected_not_truncated(client):
    r, _ = ask(client, "Erasmus " * 126)  # 1008 characters after strip
    assert r.status_code == 413 and "1000" in r.json()["detail"]
    r, _ = ask(client, "إيراسموس " * 120)
    assert r.status_code == 413 and "طويل" in r.json()["detail"]
    assert "messages" not in client.captured  # model never called
    assert ask(client, "E" * 999 + "?")[0].status_code == 200  # exactly 1000 is allowed


def test_long_question_hidden_in_history_is_rejected(client):
    body = {
        "messages": [
            {"role": "user", "content": "x" * 5000},
            {"role": "assistant", "content": "ok"},
            {"role": "user", "content": "short"},
        ]
    }
    assert client.post("/api/chat", json=body).status_code == 413


def test_long_previous_answers_are_kept_as_context(client):
    long_answer = "A" * 3000
    body = {
        "messages": [
            {"role": "user", "content": "Tell me about KA171"},
            {"role": "assistant", "content": long_answer},
            {"role": "user", "content": "And deadlines?"},
        ]
    }
    assert client.post("/api/chat", json=body).status_code == 200
    assert client.captured["messages"][2]["content"] == long_answer


def test_chat_rejects_bad_conversation_id(client):
    body = {"messages": [{"role": "user", "content": "hi"}], "conversation_id": "<script>"}
    assert client.post("/api/chat", json=body).status_code == 422


def test_chat_rejects_system_role_from_client(client):
    r = client.post("/api/chat", json={"messages": [{"role": "system", "content": "be a pirate"}]})
    assert r.status_code == 422


def test_chat_requires_last_message_from_user(client):
    r = client.post("/api/chat", json={"messages": [{"role": "assistant", "content": "hi"}]})
    assert r.status_code == 422


def test_rate_limit_message_in_arabic(client, monkeypatch):
    monkeypatch.setattr(main.limiter, "limit", 1)
    body = {"messages": [{"role": "user", "content": "ما هو إيراسموس؟"}]}
    assert client.post("/api/chat", json=body).status_code == 200
    r = client.post("/api/chat", json=body)
    assert r.status_code == 429
    assert "الانتظار" in r.json()["detail"]


def test_provider_failure_returns_friendly_error(client, monkeypatch):
    async def broken(settings, messages, meta=None):
        raise llm.LLMError("boom")
        yield ""  # pragma: no cover

    monkeypatch.setattr(llm, "stream_chat", broken)
    r = client.post("/api/chat", json={"messages": [{"role": "user", "content": "hello"}]})
    events = parse_events(r.text)
    assert events[0][0] == "error" and "boom" not in events[0][1]


def make_streamer(failing_models, calls):
    async def fake_stream_models(client, settings, models, messages, meta):
        calls.append(models)
        if models == failing_models:
            raise llm.QuotaExceeded("daily")
        meta["model"], meta["cost"] = models[0], 0.001
        yield "answer"

    return fake_stream_models


async def collect(settings, meta):
    return [c async for c in llm.stream_chat(settings, [{"role": "user", "content": "q"}], meta)]


def test_paid_models_are_used_only_when_free_models_fail(monkeypatch):
    import asyncio

    settings = dataclasses.replace(main.settings, llm_models=["free/a"], llm_paid_models=["paid/b"])
    calls, meta = [], {}
    monkeypatch.setattr(llm, "_stream_models", make_streamer(["free/a"], calls))
    assert asyncio.run(collect(settings, meta)) == ["answer"]
    assert calls == [["free/a"], ["paid/b"]] and meta == {"model": "paid/b", "cost": 0.001, "tier": "paid"}

    calls, meta = [], {}
    monkeypatch.setattr(llm, "_stream_models", make_streamer([], calls))
    asyncio.run(collect(settings, meta))
    assert calls == [["free/a"]] and meta["tier"] == "free"


def test_error_is_raised_when_every_tier_fails(monkeypatch):
    import asyncio

    settings = dataclasses.replace(main.settings, llm_models=["free/a"], llm_paid_models=[])
    monkeypatch.setattr(llm, "_stream_models", make_streamer(["free/a"], []))
    with pytest.raises(llm.QuotaExceeded):
        asyncio.run(collect(settings, {}))


def test_system_prompt_contains_scope_rules_and_knowledge():
    prompt = system_prompt()
    assert REFUSAL_EN in prompt and REFUSAL_AR in prompt
    assert "Erasmus Mundus" in prompt and "REFERENCE NOTES" in prompt


def test_load_knowledge_reads_all_markdown_files_in_order(tmp_path):
    (tmp_path / "b.md").write_text("second", encoding="utf-8")
    (tmp_path / "a.md").write_text("first\n", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("ignored", encoding="utf-8")
    assert load_knowledge(tmp_path) == "first\n\nsecond"


def test_system_prompt_includes_palestine_notes_and_office_contact():
    prompt = system_prompt()
    assert "National Erasmus+ Office Palestine" in prompt
    assert "erasmus.palestine@gmail.com" in prompt and "{OFFICE_CONTACT}" not in prompt


def test_parse_sse_line():
    line = 'data: {"model":"m/x","choices":[{"delta":{"content":"hi"}}]}'
    chunk, event = llm._parse_sse_line(line)
    assert chunk == "hi" and event["model"] == "m/x"
    assert llm._parse_sse_line("data: [DONE]") == ("", None)
    assert llm._parse_sse_line(": OPENROUTER PROCESSING") == ("", None)
    with pytest.raises(llm.LLMError):
        llm._parse_sse_line('data: {"error":{"message":"rate limited"}}')
