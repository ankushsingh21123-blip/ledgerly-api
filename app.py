"""Ledgerly API: a small expense-tracking backend (Flask + SQLite).

Features: user registration, signed-token auth, categories, expenses with
validation, monthly summaries and budget alerts. Built as a practice project
for a backend internship application (AI-assisted, synthetic data only).
"""
import base64
import hashlib
import hmac
import json
import os
import re
import sqlite3
import time
from datetime import date
from functools import wraps

from flask import Flask, g, jsonify, request

SECRET = os.environ.get("LEDGERLY_SECRET", "dev-secret-change-me").encode()
TOKEN_TTL = 60 * 60 * 12


def create_app(db_path=None):
    app = Flask(__name__)
    app.config["DB_PATH"] = db_path or os.environ.get("LEDGERLY_DB", "/tmp/ledgerly.db")

    def db():
        if "db" not in g:
            g.db = sqlite3.connect(app.config["DB_PATH"])
            g.db.row_factory = sqlite3.Row
            g.db.executescript(SCHEMA)
        return g.db

    @app.teardown_appcontext
    def close_db(_exc):
        conn = g.pop("db", None)
        if conn is not None:
            conn.close()

    def err(msg, code=400):
        return jsonify({"error": msg}), code

    def auth(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            header = request.headers.get("Authorization", "")
            if not header.startswith("Bearer "):
                return err("missing bearer token", 401)
            uid = verify_token(header[7:])
            if uid is None:
                return err("invalid or expired token", 401)
            g.uid = uid
            return fn(*a, **kw)
        return wrapper

    @app.get("/api/health")
    def health():
        return jsonify({"status": "ok", "service": "ledgerly-api"})

    @app.post("/api/register")
    def register():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return err("expected a JSON object")
        email = str(data.get("email", "")).strip().lower()
        password = str(data.get("password", ""))
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            return err("valid email required")
        if len(password) < 8:
            return err("password must be at least 8 characters")
        salt = os.urandom(16).hex()
        try:
            cur = db().execute(
                "INSERT INTO users(email, salt, pw_hash) VALUES (?,?,?)",
                (email, salt, hash_pw(password, salt)),
            )
            db().commit()
        except sqlite3.IntegrityError:
            return err("email already registered", 409)
        return jsonify({"id": cur.lastrowid, "email": email}), 201

    @app.post("/api/login")
    def login():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return err("expected a JSON object")
        email = str(data.get("email", "")).strip().lower()
        row = db().execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        pw = str(data.get("password", ""))
        if not row or not hmac.compare_digest(row["pw_hash"], hash_pw(pw, row["salt"])):
            return err("wrong email or password", 401)
        return jsonify({"token": make_token(row["id"])})

    @app.post("/api/categories")
    @auth
    def add_category():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return err("expected a JSON object")
        name = data["name"].strip() if isinstance(data.get("name"), str) else ""
        budget = data.get("monthly_budget")
        if not name or len(name) > 40:
            return err("name required (max 40 chars)")
        if budget is not None and (type(budget) not in (int, float) or not 0 <= budget < 2**63):
            return err("monthly_budget must be a non-negative number")
        try:
            cur = db().execute(
                "INSERT INTO categories(user_id,name,monthly_budget) VALUES (?,?,?)",
                (g.uid, name, budget),
            )
            db().commit()
        except sqlite3.IntegrityError:
            return err("category already exists", 409)
        return jsonify({"id": cur.lastrowid, "name": name, "monthly_budget": budget}), 201

    @app.get("/api/categories")
    @auth
    def list_categories():
        rows = db().execute(
            "SELECT id,name,monthly_budget FROM categories WHERE user_id=? ORDER BY name", (g.uid,)
        ).fetchall()
        return jsonify([dict(r) for r in rows])

    @app.post("/api/expenses")
    @auth
    def add_expense():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return err("expected a JSON object")
        amount = data.get("amount")
        day = str(data.get("date", ""))
        if type(amount) not in (int, float) or not 0 < amount < 2**63 or not round(amount, 2):
            return err("amount must be a positive number")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            return err("date must be YYYY-MM-DD")
        try:
            date.fromisoformat(day)
        except ValueError:
            return err("date must be a calendar day")
        category = data.get("category_id")
        if type(category) is not int or not 0 < category < 2**63:
            return err("category_id must be a positive integer")
        cat = db().execute(
            "SELECT id FROM categories WHERE user_id=? AND id=?", (g.uid, category)
        ).fetchone()
        if not cat:
            return err("unknown category_id", 404)
        note = str(data.get("note", ""))[:200]
        cur = db().execute(
            "INSERT INTO expenses(user_id,category_id,amount,day,note) VALUES (?,?,?,?,?)",
            (g.uid, cat["id"], round(float(amount), 2), day, note),
        )
        db().commit()
        return jsonify({"id": cur.lastrowid}), 201

    @app.delete("/api/expenses/<int:eid>")
    @auth
    def delete_expense(eid):
        cur = db().execute("DELETE FROM expenses WHERE id=? AND user_id=?", (eid, g.uid))
        db().commit()
        if cur.rowcount == 0:
            return err("not found", 404)
        return jsonify({"deleted": eid})

    @app.get("/api/summary/<month>")
    @auth
    def summary(month):
        if not re.fullmatch(r"\d{4}-\d{2}", month):
            return err("month must be YYYY-MM")
        try:
            date.fromisoformat(month + "-01")
        except ValueError:
            return err("invalid calendar month")
        rows = db().execute(
            """SELECT c.name, c.monthly_budget, COALESCE(SUM(e.amount),0) AS spent
               FROM categories c LEFT JOIN expenses e
                 ON e.category_id=c.id AND substr(e.day,1,7)=?
               WHERE c.user_id=? GROUP BY c.id ORDER BY c.name""",
            (month, g.uid),
        ).fetchall()
        cats, total, alerts = [], 0.0, []
        for r in rows:
            spent = round(r["spent"], 2)
            total += spent
            over = r["monthly_budget"] is not None and spent > r["monthly_budget"]
            cats.append({"category": r["name"], "spent": spent, "budget": r["monthly_budget"], "over_budget": over})
            if over:
                alerts.append(f"{r['name']} is over budget by {round(spent - r['monthly_budget'], 2)}")
        return jsonify({"month": month, "total": round(total, 2), "categories": cats, "alerts": alerts})

    return app


SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, salt TEXT NOT NULL, pw_hash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS categories(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, name TEXT NOT NULL, monthly_budget REAL, UNIQUE(user_id,name));
CREATE TABLE IF NOT EXISTS expenses(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, category_id INTEGER NOT NULL, amount REAL NOT NULL, day TEXT NOT NULL, note TEXT);
"""


def hash_pw(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 100_000).hex()


def make_token(uid, now=None):
    payload = json.dumps({"uid": uid, "exp": int((now or time.time()) + TOKEN_TTL)}).encode()
    body = base64.urlsafe_b64encode(payload).decode()
    sig = hmac.new(SECRET, body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def verify_token(token, now=None):
    try:
        body, sig = token.rsplit(".", 1)
        good = hmac.new(SECRET, body.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, good):
            return None
        data = json.loads(base64.urlsafe_b64decode(body.encode()))
        if data["exp"] < (now or time.time()):
            return None
        return data["uid"]
    except Exception:
        return None


app = create_app()

if __name__ == "__main__":
    app.run(debug=False)
