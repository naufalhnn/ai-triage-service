"""``triage_runs`` counts completed triage writes (PRD section 6, F6)."""

import json
from datetime import UTC, datetime

from app.models import Incident
from app.services.llm_client import LLMResponse, LLMTimeout
from conftest import XHR_HEADERS

GOOD = {
    "category": "delivery_delay",
    "priority": "high",
    "sentiment": "negative",
    "summary": "Pesanan terlambat",
    "suggested_action": "Cek kurir",
    "requires_human": False,
    "confidence": 0.9,
}


class SwitchLLM:
    def __init__(self) -> None:
        self.fail = False

    def complete(self, messages):
        if self.fail:
            raise LLMTimeout("t")
        return LLMResponse(json.dumps(GOOD), "m", None, 5, 1)


def _new_incident(session_factory, **fields) -> int:
    values = {
        "event_id": "evt-runs",
        "source": "laravel",
        "order_id": "1",
        "customer_phone_masked": "+62812****7890",
        "status": "delayed",
        "message": "belum sampai",
        "occurred_at": datetime(2026, 12, 11, tzinfo=UTC),
        "raw_payload": {},
    }
    values.update(fields)
    with session_factory() as s:
        incident = Incident(**values)
        s.add(incident)
        s.commit()
        return incident.id


def _runs(session_factory, incident_id: int) -> int:
    with session_factory() as s:
        return s.get(Incident, incident_id).triage_runs


def test_new_incident_has_zero_triage_runs(session_factory):
    incident_id = _new_incident(session_factory)

    assert _runs(session_factory, incident_id) == 0


def test_every_completed_triage_write_increments_triage_runs(session_factory):
    from app.services.triage import run_triage

    llm = SwitchLLM()
    incident_id = _new_incident(session_factory)

    run_triage(session_factory, incident_id, llm)  # LLM result
    assert _runs(session_factory, incident_id) == 1

    llm.fail = True  # fallback that keeps the earlier LLM result (only triage_error set)
    run_triage(session_factory, incident_id, llm)
    with session_factory() as s:
        row = s.get(Incident, incident_id)
        assert (row.triage_source, row.triage_error) == ("llm", "LLMTimeout: t")
        assert row.triage_runs == 2

    llm.fail = False
    run_triage(session_factory, incident_id, llm)
    assert _runs(session_factory, incident_id) == 3


def test_fallback_on_untriaged_incident_increments_triage_runs(session_factory):
    from app.services.triage import run_triage

    llm = SwitchLLM()
    llm.fail = True
    incident_id = _new_incident(session_factory)

    run_triage(session_factory, incident_id, llm)

    with session_factory() as s:
        row = s.get(Incident, incident_id)
        assert (row.state, row.triage_runs) == ("needs_review", 1)


def test_triage_runs_is_exposed_in_list_detail_patch_and_retriage(
    make_client, signed_post, make_webhook_payload
):
    client = make_client(llm_client=SwitchLLM())
    incident_id = signed_post(client, make_webhook_payload()).json()["incident_id"]

    assert client.get("/api/incidents").json()["items"][0]["triage_runs"] == 1
    assert client.get(f"/api/incidents/{incident_id}").json()["triage_runs"] == 1

    retriage = client.post(f"/api/incidents/{incident_id}/retriage", headers=XHR_HEADERS)
    assert retriage.status_code == 202
    assert retriage.json()["triage_runs"] == 1  # response is sent before the new run
    assert client.get(f"/api/incidents/{incident_id}").json()["triage_runs"] == 2

    patch = client.patch(
        f"/api/incidents/{incident_id}", json={"state": "acknowledged"}, headers=XHR_HEADERS
    )
    assert patch.status_code == 200
    assert patch.json()["triage_runs"] == 2
