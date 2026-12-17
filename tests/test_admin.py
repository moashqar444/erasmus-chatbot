import base64

import pytest
from fastapi.testclient import TestClient

from app import admin


def auth(user="admin", password="test-password"):
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()}


@pytest.fixture
def client():
    admin.store.log_exchange(
        conversation_id="conv-admin-1",
        lang="en",
        question="Admin test question?",
        answer="Answer, with comma",
        status="answered",
        model="m",
        latency_ms=500,
        client_hash="h",
    )
    return TestClient(admin.app)


@pytest.mark.parametrize("path", ["/", "/api/stats", "/api/messages", "/assets/admin.js", "/api/export.csv"])
def test_everything_requires_auth(client, path):
    assert client.get(path).status_code == 401
    assert client.get(path, headers=auth(password="wrong")).status_code == 401


def test_dashboard_and_api(client):
    assert client.get("/", headers=auth()).status_code == 200
    stats = client.get("/api/stats", headers=auth()).json()
    assert stats["totals"]["questions"] >= 1
    items = client.get("/api/messages?q=Admin%20test", headers=auth()).json()["items"]
    assert items[0]["conversation_id"] == "conv-admin-1"
    turns = client.get("/api/conversations/conv-admin-1", headers=auth()).json()
    assert turns[0]["answer"] == "Answer, with comma"


def test_export_csv(client):
    r = client.get("/api/export.csv?q=Admin%20test", headers=auth())
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert '"Answer, with comma"' in r.text and r.text.startswith("\ufeffid,")


def test_rejects_bad_date(client):
    assert client.get("/api/stats?date_from=yesterday", headers=auth()).status_code == 422
