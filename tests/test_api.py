import os
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from app import create_app, make_token, verify_token  # noqa: E402


@pytest.fixture()
def client(tmp_path):
    return create_app(str(tmp_path / "t.db")).test_client()


def signup(client, email="a@example.com"):
    assert client.post("/api/register", json={"email": email, "password": "password123"}).status_code == 201
    tok = client.post("/api/login", json={"email": email, "password": "password123"}).get_json()["token"]
    return {"Authorization": f"Bearer {tok}"}


def test_health(client):
    assert client.get("/api/health").get_json()["status"] == "ok"


def test_register_validation_and_duplicate(client):
    assert client.post("/api/register", json={"email": "bad", "password": "password123"}).status_code == 400
    assert client.post("/api/register", json={"email": "a@example.com", "password": "short"}).status_code == 400
    signup(client)
    assert client.post("/api/register", json={"email": "a@example.com", "password": "password123"}).status_code == 409


def test_login_wrong_password(client):
    signup(client)
    assert client.post("/api/login", json={"email": "a@example.com", "password": "nope"}).status_code == 401


def test_auth_required_and_token_tamper(client):
    assert client.get("/api/categories").status_code == 401
    h = signup(client)
    bad = {"Authorization": h["Authorization"][:-2] + "xx"}
    assert client.get("/api/categories", headers=bad).status_code == 401


def test_token_expiry():
    tok = make_token(5, now=time.time() - 10 * 3600 * 24)
    assert verify_token(tok) is None
    assert verify_token(make_token(5)) == 5


def test_expense_flow_and_summary_alert(client):
    h = signup(client)
    cid = client.post("/api/categories", json={"name": "Food", "monthly_budget": 100}, headers=h).get_json()["id"]
    for amt, d in [(60, "2026-12-01"), (55.5, "2026-12-09"), (10, "2026-11-30")]:
        r = client.post("/api/expenses", json={"category_id": cid, "amount": amt, "date": d}, headers=h)
        assert r.status_code == 201
    s = client.get("/api/summary/2026-12", headers=h).get_json()
    assert s["total"] == 115.5
    assert s["categories"][0]["over_budget"] is True
    assert "Food is over budget by 15.5" in s["alerts"]
    assert client.get("/api/summary/2026-11", headers=h).get_json()["total"] == 10


def test_expense_validation(client):
    h = signup(client)
    cid = client.post("/api/categories", json={"name": "Rent"}, headers=h).get_json()["id"]
    assert client.post("/api/expenses", json={"category_id": cid, "amount": -5, "date": "2026-12-01"}, headers=h).status_code == 400
    assert client.post("/api/expenses", json={"category_id": cid, "amount": 5, "date": "12/01"}, headers=h).status_code == 400
    assert client.post("/api/expenses", json={"category_id": 999, "amount": 5, "date": "2026-12-01"}, headers=h).status_code == 404


def test_users_are_isolated(client):
    h1 = signup(client, "a@example.com")
    h2 = signup(client, "b@example.com")
    cid = client.post("/api/categories", json={"name": "Food"}, headers=h1).get_json()["id"]
    eid = client.post("/api/expenses", json={"category_id": cid, "amount": 5, "date": "2026-12-01"}, headers=h1).get_json()["id"]
    assert client.delete(f"/api/expenses/{eid}", headers=h2).status_code == 404
    assert client.get("/api/categories", headers=h2).get_json() == []
    assert client.delete(f"/api/expenses/{eid}", headers=h1).status_code == 200


def test_duplicate_category(client):
    h = signup(client)
    assert client.post("/api/categories", json={"name": "Food"}, headers=h).status_code == 201
    assert client.post("/api/categories", json={"name": "Food"}, headers=h).status_code == 409


def test_valid_calendar_days_and_numeric_budgets(client):
    h = signup(client)
    for budget in [True, float("inf"), 10**400]:
        r = client.post("/api/categories", json={"name": "Test", "monthly_budget": budget}, headers=h)
        assert r.status_code == 400
    cid = client.post("/api/categories", json={"name": "Test"}, headers=h).get_json()["id"]
    expense = {"category_id": cid, "amount": 12, "date": "2024-02-29"}
    for change in [{"date": "2025-02-29"}, {"date": "2024-04-31"}, {"amount": float("nan")}, {"amount": 10**400}]:
        assert client.post("/api/expenses", json={**expense, **change}, headers=h).status_code == 400
    assert client.post("/api/expenses", json=expense, headers=h).status_code == 201


def test_non_object_payloads(client):
    h = signup(client)
    for endpoint in ("login", "register", "categories", "expenses"):
        assert client.post("/api/" + endpoint, json=["example"], headers=h).status_code == 400
