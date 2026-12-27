# Deploy Twiggy Genie on Render with Neon and Groq

## 1. Keys (keep both private)
1. Neon (console.neon.tech): create a project, preferably in Singapore. Click **Connect**, turn **Connection pooling** on, and copy the connection string (host contains `-pooler`, ends with `sslmode=require`).
2. Groq (console.groq.com): create an API key.

## 2. GitHub
Create a new **private** repository with no README. In a terminal, inside the folder that contains `server.py`:

    git init
    git add .
    git commit -m "Twiggy Genie deployment"
    git branch -M main
    git remote add origin https://github.com/YOUR-USERNAME/YOUR-REPO.git
    git push -u origin main

Check on GitHub that `server.py`, `render.yaml` and `requirements.txt` are at the top level, and that no `.env` or `.db` file is there.

## 3. Render
1. dashboard.render.com: **New > Blueprint**, connect GitHub, pick the repository.
2. When asked, paste `DATABASE_URL` (the Neon string only, no quotes, no `psql` prefix) and `GROQ_API_KEY`.
3. Apply, then wait for the deploy to show **Live**.

Do not set `BASE_URL`, `PORT` or `IGNORE_HOURS`.

## 4. Check the live site
1. `https://YOUR-SERVICE.onrender.com/health` returns `{"status":"ok"}`.
2. On the home page: start a profile, search, "add option 1", reply "yes", then "track my latest order". Restaurants follow their opening hours in IST, so test during the day.
3. In Render **Manual Deploy > Restart service**, reload, and ask to track the order again (confirms Neon is storing data).
4. Leave it idle for 10 minutes and send a message (confirms reconnection).

## Limits (environment variables)
| Variable | Default |
|---|---|
| LIMIT_CHAT_PER_MINUTE (per user) | 15 |
| LIMIT_CHAT_PER_HOUR (everyone) | 300 |
| LIMIT_NEW_USERS_PER_HOUR (everyone) | 60 |
| LIMIT_LOGINS_PER_5MIN (per email) | 10 |

## Known limitations
- Anyone with the URL can use the demo. The limits cap abuse but also mean one abuser can use up the shared allowance.
- Tokens never expire, and old rows stay in the `kv` table.
- Chat history, pending confirmations and rate limits are held in memory: run one instance. A restart clears them.
- Cart updates are not locked against simultaneous requests from the same user.

## Tests
    python tests/test_all.py
    python tests/genie.py
    python tests/test_deploy.py
Run these without `DATABASE_URL`, or point it at a throwaway database: the tests write data.
