import json

from tests.conftest import TEACHER, stored_rows

BUG = {"category": "bug", "title": "Register does not save", "description": "Saving C01A shows an error.",
       "page": "/attendance/register"}


def test_feedback_is_stored_and_reviewed(client):
    r = client.post("/api/v1/feedback", json=BUG, headers=TEACHER)
    assert r.status_code == 201, r.text
    saved = r.json()
    assert saved["status"] == "new" and saved["submitted_by"] == "T001" and saved["submitter_name"]
    assert saved["created_at"] and saved["page"] == BUG["page"]
    assert client.post("/api/v1/feedback", json=BUG, headers=TEACHER).json()["feedback_id"] == saved["feedback_id"]
    assert len(stored_rows(client, "feedback")) == 1  # a double click is stored once
    client.post("/api/v1/feedback", json={**BUG, "category": "feature", "title": "Dark mode please"})

    page = client.get("/api/v1/feedback", params={"category": "bug"}).json()
    assert page["total"] == 1 and page["by_category"] == {"bug": 1, "feature": 1} and page["by_status"] == {"new": 2}
    done = client.patch(f"/api/v1/feedback/{saved['feedback_id']}", json={"status": "in_progress"}).json()
    assert done["status"] == "in_progress" and done["updated_by"] and done["updated_at"]
    assert client.get("/api/v1/feedback", params={"status": "in_progress"}).json()["total"] == 1
    log = client.get("/api/v1/audit-logs", params={"entity": "feedback"}).json()[0]
    assert json.loads(log["changes"])["status"] == ["new", "in_progress"]


def test_feedback_rules(client):
    assert client.get("/api/v1/feedback", headers=TEACHER).status_code == 403
    assert client.patch("/api/v1/feedback/FB0001", json={"status": "new"}, headers=TEACHER).status_code == 403
    assert client.patch("/api/v1/feedback/FB9999", json={"status": "new"}).status_code == 404
    assert client.post("/api/v1/feedback", json=BUG, headers={"Authorization": ""}).status_code == 401
    for bad in ({"category": "praise"}, {"title": " "}, {"description": "short"}, {"status": "resolved"}):
        assert client.post("/api/v1/feedback", json={**BUG, **bad}).status_code == 422
    assert client.patch("/api/v1/feedback/FB0001", json={"status": "done"}).status_code == 422
