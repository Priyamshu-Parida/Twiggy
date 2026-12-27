# Architecture

Twiggy Genie is a food ordering agent. The user chats in plain language, and the server enforces diet, allergen and confirmation rules in code.

## Flow

```
Browser (index.html)
   | POST /api/chat (bearer token, streamed reply)
FastAPI (server.py)
   |
Agent (agent.py)  <-->  Groq LLM (openai/gpt-oss-120b)
   | MCP tool calls
MCP server (server.py, /mcp)
   |
Commerce rules (core.py)  -->  Neon PostgreSQL (SQLite locally)
```

## Components

| File | Role |
|---|---|
| `index.html` | Single-page chat interface |
| `server.py` | REST API, MCP tools, authentication check, rate limits |
| `agent.py` | Conversation handling, LLM calls, intent checks, confirmation step |
| `core.py` | Search, cart, preview, order, tracking and safety rules |
| `data/` | Restaurant, dish and intent data |

## MCP tools

`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`

## Safety rules

- Diet and allergen rules are checked when adding to the cart, at preview and again when placing the order.
- An order needs a `confirmation_id` from a preview. It is single use, expires in 5 minutes and is rejected if the cart has changed.
- Orders above ₹2000 need the total to be acknowledged.
- Restaurant descriptions are never passed to the model, which limits prompt injection from that text.
- Passwords are hashed with salted PBKDF2. Tokens are stored as SHA-256 hashes.

## Storage

A single key-value table, `kv`, holds users, tokens, carts, confirmations and orders as JSON.

## Deployment

Render runs the app with Uvicorn (`render.yaml`, health check `/health`). Data is stored in Neon through a pooled connection. Secrets are set as environment variables.

## Limitations

- Chat history, pending confirmations and rate limits are held in memory, so the app runs as one instance.
- Order status is simulated from elapsed time. There is no real payment or delivery.
- Cart updates are not locked against simultaneous requests from one user.
- Tokens do not expire.

## Next steps

Move session state into the database, add token expiry, and lock cart updates.
