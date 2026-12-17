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


def test_hash_client_is_stable_and_not_the_ip():
    assert hash_client("1.2.3.4", "s") == hash_client("1.2.3.4", "s")
    assert "1.2.3.4" not in hash_client("1.2.3.4", "s")


def test_is_refusal():
    assert is_refusal(REFUSAL_EN)
    assert is_refusal("I can only assist with questions about Erasmus+ opportunities.")
    assert not is_refusal("Erasmus Mundus scholarships are EUR 1,400 per month.")
