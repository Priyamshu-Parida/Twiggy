# Twiggy Genie

Live demo: https://twiggy-0t1v.onrender.com

The free hosting sleeps when idle, so the first load can take about a minute.

## Requirements
- Windows 10/11
- Python 3.11 or newer (64-bit); Python 3.12 is supported
- Internet connection for the first dependency installation
- Groq API key only for live LLM chat (the API/MCP smoke tests do not need it)

## Start locally
1. Extract this ZIP into a folder.
2. Double-click `start_local.bat`.
3. Wait for Uvicorn to report that the application has started.
4. Open http://127.0.0.1:8000
5. Select a demo profile and click **Start**. The browser remembers the demo token in localStorage, so refreshing the page resumes the same user. Use **New demo profile** only when you intentionally want a different user.

The local server serves the Genie page, REST API, and MCP endpoint from one process.
- Website: `http://127.0.0.1:8000/`
- Health check: `http://127.0.0.1:8000/health`
- MCP: `http://127.0.0.1:8000/mcp`

## Enable Groq-powered chat
Set `GROQ_API_KEY` in the terminal before starting the server, or create a `.env` only if you separately add a dotenv loader. Never commit the key.
PowerShell:
```powershell
$env:GROQ_API_KEY="your_groq_api_key"
$env:BASE_URL="http://127.0.0.1:8000"
.\start_local.bat
```
The model defaults to `openai/gpt-oss-120b`; change `GROQ_MODEL` if needed.

## Run tests
Start the app first, then in a second terminal:
```powershell
cd path\to\twiggy-local-ready
$env:IGNORE_HOURS="1"
$env:BASE_URL="http://127.0.0.1:8000"
.\.venv\Scripts\python.exe tests\smoke.py
.\.venv\Scripts\python.exe tests\genie.py
```
The smoke test uses a test user and checks MCP authentication, tool registration, diet/allergen filtering, confirmation, order placement, and single-use confirmation IDs. The Genie guard test verifies that searches cannot add dishes or preview orders without explicit selection/checkout; it does not consume Groq credits.

## Local persistence
SQLite is stored beside `core.py` as `twiggy.db` by default. Set `DB` to use another absolute path. The database is ignored by Git. Delete `twiggy.db` only when you intentionally want to reset local users, carts, tokens, and orders.

## Notes
- The app uses the supplied 120-restaurant / 3,000-dish dataset unchanged. `track_order` accepts an order ID or, when omitted, returns the latest order for the authenticated user only.
- `IGNORE_HOURS=1` is for automated tests only. Do not set it when testing normal restaurant opening-hour behaviour.

## Full regression suite
`.\.venv\Scripts\python.exe tests\test_all.py` (or `run_smoke_tests.bat`) starts its own server on a free port with a temporary database. No Groq key is needed; the chat test uses a fake model.

## Deploy on Render + Neon

- Set `DATABASE_URL` to the Neon pooled PostgreSQL connection string.
- Set `GROQ_API_KEY` in Render Environment.
- Render uses `render.yaml`; health check is `/health`.
- When `DATABASE_URL` is absent, local runs continue to use SQLite.
- Never commit `.env`, API keys, or database credentials.
