from app.guard import has_meaningful_text, normalize_question
from app.prompts import REFUSAL_EN, is_refusal
from app.storage import ChatStore, Filters, hash_client


def make_store(tmp_path):
    store = ChatStore(tmp_path / "chat.db")
    rows = [
        ("c1", "en", "What is KA171?", "KA171 is...", "answered"),
        ("c1", "en", "And deadlines?", "18 February", "answered"),
        ("c2", "ar", "ما هي عاصمة فرنسا؟", "عذرًا", "refused"),
        ("c3", "ar", "منحة موندوس", "", "error"),
    ]
    for conv, lang, q, a, status in rows:
        store.log_exchange(
            conversation_id=conv,
            lang=lang,
            question=q,
            answer=a,
            status=status,
            model="m",
            latency_ms=1000,
            client_hash=hash_client(conv, "salt"),
        )
    return store


def test_stats_and_filters(tmp_path):
    store = make_store(tmp_path)
    totals = store.stats(Filters())["totals"]
    assert totals["questions"] == 4 and totals["conversations"] == 3 and totals["visitors"] == 3
    assert (totals["answered"], totals["refused"], totals["errors"]) == (2, 1, 1)
    assert (totals["arabic"], totals["english"]) == (2, 2)
    assert store.stats(Filters(lang="ar"))["totals"]["questions"] == 2
    assert store.list_messages(Filters(status="refused"))["total"] == 1
    assert store.list_messages(Filters(search="KA171"))["items"][0]["question"] == "What is KA171?"
    assert store.stats(Filters())["daily"][0]["questions"] == 4


def test_conversation_order_and_rating(tmp_path):
    store = make_store(tmp_path)
    turns = store.conversation("c1")
    assert [t["question"] for t in turns] == ["What is KA171?", "And deadlines?"]
    assert store.set_rating(turns[0]["id"], "c1", -1)
    assert not store.set_rating(turns[0]["id"], "c2", 1)
    assert store.list_messages(Filters(rating="down"))["total"] == 1


def test_filters_ignore_unknown_values(tmp_path):
    store = make_store(tmp_path)
    assert store.list_messages(Filters(lang="fr", status="drop table"))["total"] == 4


def test_cached_answer_rules(tmp_path):
    store = ChatStore(tmp_path / "chat.db")

    def log(conv, q, a, status="answered", first=True):
        return store.log_exchange(
            conversation_id=conv,
            lang="en",
            question=q,
            answer=a,
            status=status,
            model="m",
            latency_ms=1,
            client_hash="h",
            is_first=first,
        )

    log("a", "What is KA171?", "Answer A")
    assert store.cached_answer("what is ka171", 7) == "Answer A"
    assert store.cached_answer("what is ka171", 0) is None
    log("b", "Follow-up only", "Answer B", first=False)
    assert store.cached_answer("follow up only", 7) is None
    bad = log("c", "Rated badly?", "Bad answer")
    store.set_rating(bad, "c", -1)
    assert store.cached_answer("rated badly", 7) is None


def test_migration_adds_columns_to_old_database(tmp_path):
    import sqlite3

    path = tmp_path / "old.db"
    db = sqlite3.connect(path)
    db.execute(
        "CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT NOT NULL,"
        " created_at TEXT NOT NULL, lang TEXT NOT NULL, question TEXT NOT NULL, answer TEXT NOT NULL DEFAULT '',"
        " status TEXT NOT NULL, model TEXT, latency_ms INTEGER, client_hash TEXT, rating INTEGER)"
    )
    db.execute(
        "INSERT INTO messages (conversation_id, created_at, lang, question, answer, status)"
        " VALUES ('x', datetime('now'), 'en', 'Old Question?', 'Old answer', 'answered')"
    )
    db.commit()
    db.close()
    store = ChatStore(path)
    assert store.cached_answer("old question", 7) == "Old answer"


def test_fair_use_counter_ignores_cache_local_and_errors(tmp_path):
    store = ChatStore(tmp_path / "chat.db")
    for model, status in [
        ("m", "answered"),
        ("m", "refused"),
        ("cache", "answered"),
        ("local", "refused"),
        (None, "error"),
    ]:
        store.log_exchange(
            conversation_id="c",
            lang="en",
            question="q",
            answer="a",
            status=status,
            model=model,
            latency_ms=1,
            client_hash="visitor",
        )
    assert store.model_calls_last_24h("visitor") == 2
    assert store.model_calls_last_24h("someone-else") == 0


def test_paid_stats(tmp_path):
    store = ChatStore(tmp_path / "chat.db")
    store.log_exchange(
        conversation_id="c",
        lang="en",
        question="q",
        answer="a",
        status="answered",
        model="deepseek",
        latency_ms=1,
        client_hash="h",
        tier="paid",
        cost_usd=0.00123,
    )
    totals = store.stats(Filters())["totals"]
    assert totals["paid"] == 1 and totals["cost_usd"] == 0.0012


def test_hash_client_is_stable_and_not_the_ip():
    assert hash_client("1.2.3.4", "s") == hash_client("1.2.3.4", "s")
    assert "1.2.3.4" not in hash_client("1.2.3.4", "s")


def test_meaningful_text_and_normalisation():
    assert not has_meaningful_text("ttttt")
    assert not has_meaningful_text("??? 123")
    assert has_meaningful_text("hi")
    assert has_meaningful_text("ما")
    assert normalize_question("  What is  KA171?! ") == "what is ka171"


def test_is_refusal():
    assert is_refusal(REFUSAL_EN)
    assert is_refusal("I can only assist with questions about Erasmus+ opportunities.")
    assert not is_refusal("Erasmus Mundus scholarships are EUR 1,400 per month.")
