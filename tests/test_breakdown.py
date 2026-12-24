import pytest
from signalworx.testing import make_client


@pytest.fixture
def client(tmp_path):
    return make_client(tmp_path, "fleet", "fleet-approver")


def send(client, event_id, type_, subject):
    body = {"id": event_id, "type": type_, "subject": subject, "data": {}}
    return client.post("/v1/events", json=body, headers={"x-api-key": "device"}).json()


def get(client, path, key="user"):
    return client.get(path, headers={"x-api-key": key}).json()


def drain(client):
    while client.app.state.service.process():
        pass


def case_of(client, subject):
    case = next(c for c in get(client, "/v1/cases") if c["subject"] == subject)
    return get(client, f"/v1/cases/{case['id']}")


def test_a_light_vehicle_breakdown_runs_without_a_person(client):
    send(client, "e1", "vehicle.fault.reported", "V-10")
    drain(client)
    case = case_of(client, "V-10")
    assert {r["agent"] for r in case["runs"]} == {"breakdown-lead", "triage", "replacement-vehicle", "communications"}
    assert {r["status"] for r in case["runs"]} == {"completed"}
    lead = next(r for r in case["runs"] if r["agent"] == "breakdown-lead")
    assert "replacement yes" in get(client, f"/v1/runs/{lead['id']}")["result"]["summary"]
    assert [n["kind"] for n in get(client, "/v1/inbox", "approver")["notices"]] == ["told"]


def test_a_truck_replacement_waits_for_approval_then_the_case_closes(client):
    send(client, "e1", "vehicle.fault.reported", "V-77")
    drain(client)
    waiting = get(client, "/v1/inbox", "approver")["approvals"]
    assert [r["agent"] for r in waiting] == ["replacement-vehicle"]
    lead = next(r for r in case_of(client, "V-77")["runs"] if r["agent"] == "breakdown-lead")
    assert lead["status"] == "waiting"
    client.post(f"/v1/runs/{waiting[0]['id']}/approval", json={"approved": True}, headers={"x-api-key": "approver"})
    drain(client)
    assert {r["status"] for r in case_of(client, "V-77")["runs"]} == {"completed"}
    send(client, "e2", "workshop.repair.completed", "V-77")
    drain(client)
    agents = [r["agent"] for r in case_of(client, "V-77")["runs"]]
    assert agents[-2:] == ["replacement-vehicle", "communications"]
