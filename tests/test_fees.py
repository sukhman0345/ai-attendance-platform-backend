"""Fee structure, payment plans and payments. The school data bills quarterly; no monthly amounts."""

from app.core.config import settings
from tests.conftest import TEACHER, stored_rows
from tests.test_writes import NEW_STUDENT, assert_consistent

FEES = "/api/v1/fees"


def set_fee(client, grade, fee_type, quarterly, monthly=None):
    r = client.put(f"{FEES}/structure", json={"grade": grade, "fee_type": fee_type, "quarterly_amount": quarterly,
                                              "monthly_amount": monthly})
    assert r.status_code == 200, r.text
    return r.json()


def admit(client, **changes):
    return client.post("/api/v1/students", json={**NEW_STUDENT, **changes})


def fees_of(client, sid):
    return client.get(f"/api/v1/students/{sid}/fees").json()


def pay(client, sid, amount, mode="UPI", **extra):
    return client.post(f"{FEES}/students/{sid}/payments", json={"amount": amount, "payment_mode": mode, **extra})


def test_quote_depends_on_the_class_and_the_database(client):
    by_class = {c: client.get(f"{FEES}/quote", params={"class_id": c}).json()["annual_total"] for c in
                ("C01A", "C07B", "C10A", "C12A")}
    assert len(set(by_class.values())) == 4
    set_fee(client, 10, "Tuition", 20000)
    quote = client.get(f"{FEES}/quote", params={"class_id": "C10A", "uses_transport": True}).json()
    assert quote["charges"][0]["quarterly_amount"] == 20000 and quote["annual_total"] == 4 * (20000 + 4500)
    student = admit(client).json()["student"]["student_id"]
    assert [f["amount_due"] for f in fees_of(client, student)["fees"]] == [4500, 20000]  # Q4; the rest was due before
    other = admit(client, class_id="C07B", date_of_birth="2014-06-15", uses_transport=False,
                  parent={**NEW_STUDENT["parent"], "email": "other@example.com"}).json()["student"]["student_id"]
    assert [f["amount_due"] for f in fees_of(client, other)["fees"]] == [by_class["C07B"] // 4]
    assert client.put(f"{FEES}/structure", headers=TEACHER, json={
        "grade": 10, "fee_type": "Tuition", "quarterly_amount": 1}).status_code == 403


def test_admission_without_a_configured_fee_changes_nothing(client):
    """No amount is ever assumed, and the new parent is not left behind."""
    rows = stored_rows(client, "parents")
    r = admit(client, fee_plan="monthly")
    assert r.status_code == 422 and "No monthly" in r.json()["error"]["message"]
    repo = client.app.dependency_overrides
    services = next(iter(repo.values()))()
    import asyncio
    asyncio.run(services.repos.fee_structures.delete_where(grade=10))
    quote = client.get(f"{FEES}/quote", params={"class_id": "C10A"}).json()
    assert quote["configured"] is False and quote["missing"] == ["Tuition"] and quote["charges"] == []
    r = admit(client)
    assert r.status_code == 422 and "configured for grade 10" in r.json()["error"]["message"]
    assert stored_rows(client, "parents") == rows


def test_monthly_plan_with_part_payments(client):
    set_fee(client, 10, "Tuition", 13500, 4700)  # deliberately not a third of the quarter
    set_fee(client, 10, "Transport", 4500, 1500)
    sid = admit(client, fee_plan="monthly").json()["student"]["student_id"]
    body = fees_of(client, sid)
    tuition = [f for f in body["fees"] if f["fee_type"] == "Tuition"]
    assert [(f["term"], f["amount_due"]) for f in tuition] == [("Jan", 4700), ("Feb", 4700), ("Mar", 4700)]
    assert body["overview"]["outstanding"] == 3 * 6200

    first = pay(client, sid, 2000, "Cash")
    assert first.status_code == 201 and first.json()["overview"]["outstanding"] == 3 * 6200 - 2000
    second = pay(client, sid, 5000, "Card").json()  # finishes January and starts February
    assert second["receipt_no"] != first.json()["receipt_no"]
    assert sum(p["amount"] for p in second["payments"]) == 5000
    assert {p["receipt_no"] for p in second["payments"]} == {second["receipt_no"]}
    body = fees_of(client, sid)
    assert {f["term"] for f in body["fees"] if f["status"] == "paid"} == {"Jan"}
    assert sorted({p["payment_mode"] for p in body["payments"]}) == ["Card", "Cash"]  # both kept
    history = client.get(f"{FEES}/payments", params={"class_id": "C10A"}).json()["items"]
    assert sum(p["amount"] for p in history if p["student_id"] == sid) == 7000
    assert_consistent(client)


def test_full_year_payment(client):
    sid = admit(client, fee_plan="full_year").json()["student"]["student_id"]
    total = fees_of(client, sid)["overview"]["outstanding"]
    assert pay(client, sid, total + 1).status_code == 422
    done = pay(client, sid, total, "Net Banking").json()
    assert done["overview"]["outstanding"] == 0 and {p["plan"] for p in done["payments"]} == {"full_year"}
    assert pay(client, sid, 1).status_code == 422  # nothing left to pay
    assert_consistent(client)


def test_refused_payments_leave_no_trace(client, monkeypatch):
    sid = client.get(f"{FEES}/pending", params={"limit": 1}).json()["items"][0]["student_id"]
    before, rows = fees_of(client, sid), len(stored_rows(client, "payments"))
    assert pay(client, sid, 100, "Bitcoin").status_code == 422
    assert pay(client, sid, 100, paid_date="2026-12-30").status_code == 422
    assert pay(client, sid, 0).status_code == 422
    assert client.post(f"{FEES}/students/{sid}/payments", headers=TEACHER,
                       json={"amount": 1, "payment_mode": "UPI"}).status_code == 403
    monkeypatch.setattr(settings, "payment_modes", "Cash, Demand Draft")  # methods come from the configuration
    assert client.get(f"{FEES}/payment-methods").json() == ["Cash", "Demand Draft"]
    assert pay(client, sid, 100, "UPI").status_code == 422
    assert fees_of(client, sid) == before and len(stored_rows(client, "payments")) == rows


def test_storage_failure_does_not_leave_a_fee_marked_paid(client):
    import asyncio

    import pytest

    from app.core.security import Actor, Role
    from app.schemas.fee import PaymentCreate

    services = next(iter(client.app.dependency_overrides.values()))()
    sid = client.get(f"{FEES}/pending", params={"limit": 1}).json()["items"][0]["student_id"]
    before = fees_of(client, sid)

    async def broken(*_):
        raise OSError("disk full")
    services.repos.payments.create_many = broken
    with pytest.raises(OSError):
        asyncio.run(services.fees.record_student_payment(
            sid, PaymentCreate(amount=100, payment_mode="Cash"), Actor("admin", Role.ADMIN)))
    assert fees_of(client, sid) == before


def test_change_plan_keeps_history(client):
    set_fee(client, 10, "Tuition", 13500, 4600)
    sid = client.get("/api/v1/classes/C10A/students").json()[0]["student_id"]
    client.patch(f"/api/v1/students/{sid}", json={"uses_transport": False})
    transport_fees = [f for f in fees_of(client, sid)["fees"] if f["fee_type"] == "Transport"]
    if transport_fees:
        set_fee(client, 10, "Transport", 4500, 1500)
    before = fees_of(client, sid)

    def switch(plan):
        return client.put(f"{FEES}/students/{sid}/plan", json={"plan": plan})
    monthly = switch("monthly").json()
    past = [f for f in before["fees"] if f["term"] != "Q4"]
    assert [f for f in monthly["fees"] if f["term"].startswith("Q")] == past
    assert [f["amount_due"] for f in monthly["fees"] if f["plan"] == "monthly" and f["fee_type"] == "Tuition"] == [4600] * 3
    assert switch("monthly").status_code == 409
    q4 = switch("quarterly").json()
    assert [(f["term"], f["amount_due"]) for f in q4["fees"]] == [(f["term"], f["amount_due"]) for f in before["fees"]]
    assert {f["plan"] for f in switch("full_year").json()["fees"] if f["term"] == "Q4"} == {"full_year"}

    switch("monthly")  # pay one month: that quarter can no longer go back to quarterly
    pay(client, sid, fees_of(client, sid)["overview"]["overdue_amount"] + 4600 + (1500 if transport_fees else 0))
    assert switch("quarterly").status_code == 409
    assert_consistent(client)


def test_unpaid_filter_and_hard_delete(client):
    page = client.get(FEES, params={"status": "unpaid", "limit": 500}).json()
    assert page["total"] > 0 and {f["status"] for f in page["items"]} <= {"pending", "partial"}
    sid = client.get(f"{FEES}/payments", params={"limit": 1}).json()["items"][0]["student_id"]
    assert client.delete(f"/api/v1/students/{sid}", params={"hard": True}).json()["removed"]["payments"] >= 1
    assert_consistent(client)
