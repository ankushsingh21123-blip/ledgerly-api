# Ledgerly API

A small expense-tracking backend: Flask + SQLite, signed-token auth, per-user data, monthly summaries with budget alerts.

Built as a practice project for a backend internship application. It was built with AI assistance and uses only synthetic data. It is a learning project, not a production system.

## Endpoints
- `GET /api/health`
- `POST /api/register`, `POST /api/login` (returns a bearer token, 12 hour expiry)
- `POST/GET /api/categories` (optional `monthly_budget`)
- `POST /api/expenses`, `DELETE /api/expenses/<id>`
- `GET /api/summary/<YYYY-MM>` (totals per category plus over-budget alerts)

## Run and test
```
pip install -r requirements.txt pytest
python -m pytest -q
python app.py
```

## Notes
Passwords use PBKDF2-SHA256 with a per-user salt. Tokens are HMAC-signed (set `LEDGERLY_SECRET` in production). On the free Vercel deploy the SQLite file lives in `/tmp`, so data resets when the instance recycles. Swap the connection for Postgres or MongoDB for real persistence.

## Check the demo

[Open the service health check](https://ledgerly-api-liart.vercel.app/api/health). Use fictional examples only. The hosted database is temporary.

Send amounts as numbers and category IDs as positive integers. Use real calendar dates such as `2024-02-29`. Invalid days, months, and amounts that round to zero return HTTP 400.
