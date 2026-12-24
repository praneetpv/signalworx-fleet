import pytest
from signalworx.testing import make_client


@pytest.fixture
def client(tmp_path):
    return make_client(tmp_path, "fleet", "fleet-approver")


def h(key):
    return {"x-api-key": key}


def run(client, text):
    body = {"agent": "maintenance-authorisation", "input": text}
    return client.post("/v1/runs", json=body, headers=h("user")).json()


def send(client, event_id, type_, subject, data):
    body = {"id": event_id, "type": type_, "subject": subject, "data": data}
    return client.post("/v1/events", json=body, headers=h("device")).json()


def fetch(client, run_id):
    return client.get(f"/v1/runs/{run_id}", headers=h("user")).json()


def approve(client, run_id, approved=True):
    url = f"/v1/runs/{run_id}/approval"
    return client.post(url, json={"approved": approved}, headers=h("approver")).json()


def test_small_repair_completes(client):
    out = run(client, "Review quote Q-1001")
    assert out["status"] == "completed" and out["result"]["authorised"] == "yes"


def test_recent_duplicate_is_queried(client):
    assert run(client, "Review quote Q-1003")["result"]["recommendation"] == "query"


def test_heavy_repair_needs_a_fleet_approver(client):
    out = run(client, "Review quote Q-1002")
    assert out["pending"]["calls"][0]["approver_role"] == "fleet-approver"
    assert approve(client, out["id"])["result"]["authorised"] == "yes"


def test_rejected_repair_is_not_authorised(client):
    out = run(client, "Review quote Q-1002")
    assert approve(client, out["id"], False)["result"]["authorised"] == "no"


def test_workshop_app_starts_a_review(client):
    out = send(client, "e1", "workshop.quote.submitted", "Q-1001", {"quote_id": "Q-1001"})
    assert fetch(client, out["runs"][0])["status"] == "completed"
