"""Sign-in, access tokens and account management.

Seeded accounts all use the demo password; usernames are 'admin', 'principal'
(both admins) and each teacher's email name, e.g. dhriti.nagarajan for T001.
"""

import json
from datetime import timedelta

import pytest

from app.core.tokens import create_access_token
from tests.conftest import ADMIN, DEMO_PASSWORD, auth, persisted_dir, stored_rows

NO_AUTH = {"Authorization": ""}


def login(client, username, password=DEMO_PASSWORD):
    return client.post("/api/v1/auth/login", headers=NO_AUTH, json={"username": username, "password": password})


def bearer(token_response) -> dict[str, str]:
    return {"Authorization": f"Bearer {token_response.json()['access_token']}"}


def test_every_data_endpoint_requires_sign_in(ro_client):
    for path in ["/api/v1/students", "/api/v1/analytics/summary", "/api/v1/chat/status", "/api/v1/users"]:
        r = ro_client.get(path, headers=NO_AUTH)
        assert r.status_code == 401, path
        assert r.headers["www-authenticate"] == "Bearer"
        assert r.json()["error"]["code"] == "unauthenticated"
    for bad in ("Bearer nonsense", "Basic YWRtaW46eA==", "Bearer "):
        assert ro_client.get("/api/v1/students", headers={"Authorization": bad}).status_code == 401
    assert ro_client.get("/health", headers=NO_AUTH).status_code == 200


def test_login_by_username_or_email(client):
    r = login(client, "Dhriti.Nagarajan")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["token_type"] == "bearer"
    assert body["user"] == body["user"] | {"user_id": "U003", "role": "teacher", "teacher_id": "T001"}
    assert "password_hash" not in body["user"]
    me = client.get("/api/v1/auth/me", headers=bearer(r)).json()
    assert me["username"] == "dhriti.nagarajan" and me["last_login_at"]
    assert login(client, "dhriti.nagarajan@staff.example.org").status_code == 200
    # the teacher sees only what teachers may do
    assert client.get("/api/v1/users", headers=bearer(r)).status_code == 403


def test_wrong_password_and_unknown_user_look_the_same(client):
    wrong = login(client, "admin", "wrong-password1")
    unknown = login(client, "no.such.user", "wrong-password1")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["error"]["message"] == unknown.json()["error"]["message"] == "Incorrect username or password."


def test_repeated_failures_lock_the_username(client):
    for _ in range(5):
        assert login(client, "principal", "wrong-password1").status_code == 401
    locked = login(client, "principal")  # even the right password is refused for now
    assert locked.status_code == 429
    assert "Too many failed sign-in attempts" in locked.json()["error"]["message"]
    assert login(client, "admin").status_code == 200  # other accounts are not affected


def test_expired_and_forged_tokens_are_rejected(client):
    user = next(u for u in stored_rows(client, "users") if u["username"] == "admin")
    from app.core.passwords import fingerprint
    expired, _ = create_access_token(user["user_id"], fingerprint(user["password_hash"]), timedelta(seconds=-5))
    r = client.get("/api/v1/students", headers={"Authorization": f"Bearer {expired}"})
    assert r.status_code == 401 and "expired" in r.json()["error"]["message"]
    forged = ADMIN["Authorization"][:-4] + ("AAAA" if not ADMIN["Authorization"].endswith("AAAA") else "BBBB")
    assert client.get("/api/v1/students", headers={"Authorization": forged}).status_code == 401


def test_change_password_signs_out_old_sessions(client):
    old = bearer(login(client, "principal"))
    weak = client.post("/api/v1/auth/change-password", headers=old,
                       json={"current_password": DEMO_PASSWORD, "new_password": "short"})
    assert weak.status_code == 422
    wrong = client.post("/api/v1/auth/change-password", headers=old,
                        json={"current_password": "not-it-123", "new_password": "Better-pass-2027"})
    assert wrong.status_code == 422 and wrong.json()["error"]["details"][0]["field"] == "current_password"
    r = client.post("/api/v1/auth/change-password", headers=old,
                    json={"current_password": DEMO_PASSWORD, "new_password": "Better-pass-2027"})
    assert r.status_code == 200, r.text
    assert client.get("/api/v1/auth/me", headers=old).status_code == 401  # old token no longer works
    assert client.get("/api/v1/auth/me", headers=bearer(r)).status_code == 200  # the returned one does
    assert login(client, "principal").status_code == 401
    assert login(client, "principal", "Better-pass-2027").status_code == 200
    # the hash is stored, the password is not, and the audit log never shows either
    row = next(u for u in stored_rows(client, "users") if u["username"] == "principal")
    assert row["password_hash"].startswith("scrypt$") and "Better-pass-2027" not in row["password_hash"]
    audit = (persisted_dir(client) / "audit_log.csv").read_text()
    assert "scrypt$" not in audit and "Better-pass-2027" not in audit


def test_admin_manages_accounts(client):
    r = client.post("/api/v1/users", headers=ADMIN, json={
        "username": "office.staff", "full_name": "Office Staff", "email": "Office@school.example.org",
        "role": "admin", "password": "Office-2026-pass"})
    assert r.status_code == 201, r.text
    new = r.json()
    assert new["email"] == "office@school.example.org" and "password_hash" not in new
    assert login(client, "office.staff", "Office-2026-pass").status_code == 200

    dup = client.post("/api/v1/users", headers=ADMIN, json={
        "username": "office.staff", "full_name": "X", "email": "x@school.example.org", "role": "admin",
        "password": "Office-2026-pass"})
    assert dup.status_code == 409
    taken = client.post("/api/v1/users", headers=ADMIN, json={
        "username": "second.t001", "full_name": "X", "email": "y@school.example.org", "role": "teacher",
        "teacher_id": "T001", "password": "Office-2026-pass"})
    assert taken.status_code == 409 and "already has an account" in taken.json()["error"]["message"]
    no_link = client.post("/api/v1/users", headers=ADMIN, json={
        "username": "unlinked", "full_name": "X", "email": "z@school.example.org", "role": "teacher",
        "password": "Office-2026-pass"})
    assert no_link.status_code == 422

    # deactivating an account signs it out at once
    session = bearer(login(client, "office.staff", "Office-2026-pass"))
    off = client.patch(f"/api/v1/users/{new['user_id']}", headers=ADMIN, json={"status": "inactive"})
    assert off.status_code == 200 and off.json()["status"] == "inactive"
    assert client.get("/api/v1/auth/me", headers=session).status_code == 401
    assert "deactivated" in login(client, "office.staff", "Office-2026-pass").json()["error"]["message"]

    reset = client.post(f"/api/v1/users/{new['user_id']}/reset-password", headers=ADMIN,
                        json={"new_password": "Another-pass-99"})
    assert reset.status_code == 200
    assert client.get("/api/v1/users", headers=ADMIN, params={"q": "office"}).json()[0]["username"] == "office.staff"
    log = client.get("/api/v1/audit-logs", params={"entity": "user"}, headers=ADMIN).json()
    assert [e["action"] for e in log][:3] == ["reset_password", "update", "create"]
    assert all("scrypt$" not in json.dumps(e) for e in log)


def test_admins_cannot_lock_everyone_out(client):
    me = client.get("/api/v1/auth/me", headers=ADMIN).json()
    self_off = client.patch(f"/api/v1/users/{me['user_id']}", headers=ADMIN, json={"status": "inactive"})
    assert self_off.status_code == 409
    demote_self = client.patch(f"/api/v1/users/{me['user_id']}", headers=ADMIN,
                               json={"role": "teacher", "teacher_id": "T001"})
    assert demote_self.status_code == 409
    # the other admin can be deactivated, but then the last one cannot
    assert client.patch("/api/v1/users/U001", headers=auth("principal"), json={"status": "inactive"}).status_code == 200
    principal = client.get("/api/v1/auth/me", headers=auth("principal")).json()
    assert client.patch(f"/api/v1/users/{principal['user_id']}", headers=auth("principal"),
                        json={"status": "inactive"}).status_code == 409


def test_inactive_teacher_loses_access(client):
    """Deactivating the teacher record (not just the account) also ends access."""
    teacher = client.post("/api/v1/teachers", headers=ADMIN, json={
        "first_name": "Kavya", "last_name": "Menon", "gender": "Female", "date_of_birth": "1990-05-01",
        "email": "kavya.menon@staff.example.org", "phone": "9876543210", "subject_id": "SUB01",
        "designation": "PRT", "qualification": "B.Ed"}).json()
    account = client.post("/api/v1/users", headers=ADMIN, json={
        "username": "kavya.menon", "full_name": "Kavya Menon", "email": "kavya.menon@staff.example.org",
        "role": "teacher", "teacher_id": teacher["teacher_id"], "password": "Kavya-pass-2026"})
    assert account.status_code == 201, account.text
    session = bearer(login(client, "kavya.menon", "Kavya-pass-2026"))
    assert client.get("/api/v1/auth/me", headers=session).json()["teacher_id"] == teacher["teacher_id"]

    off = client.patch(f"/api/v1/teachers/{teacher['teacher_id']}", headers=ADMIN, json={"status": "inactive"})
    assert off.status_code == 200, off.text
    assert client.get("/api/v1/students", headers=session).status_code == 401
    assert "teacher record" in login(client, "kavya.menon", "Kavya-pass-2026").json()["error"]["message"]

    # deleting the teacher removes the account too, so no account is left pointing nowhere
    assert client.delete(f"/api/v1/teachers/{teacher['teacher_id']}", headers=ADMIN).status_code in (200, 204)
    assert not [u for u in stored_rows(client, "users") if u["username"] == "kavya.menon"]


@pytest.mark.parametrize("password,problem", [
    ("Ab1", "at least 8"), ("allletters", "letter and one number"), ("12345678", "letter and one number"),
    ("xx-office.staff-1", "must not contain the username"),
])
def test_password_rules(client, password, problem):
    r = client.post("/api/v1/users", headers=ADMIN, json={
        "username": "office.staff", "full_name": "Office Staff", "email": "office@school.example.org",
        "role": "admin", "password": password})
    assert r.status_code == 422 and problem in r.json()["error"]["message"]
