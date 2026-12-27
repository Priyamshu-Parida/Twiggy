"""Self-contained regression suite (temp DB, own server, fake LLM). Run: python tests/test_all.py"""
import asyncio, os, socket, subprocess, sys, tempfile, time, unittest
from datetime import datetime
from pathlib import Path
import httpx2 as httpx
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
with socket.socket() as s: s.bind(("127.0.0.1", 0)); PORT = s.getsockname()[1]
os.environ.update(DB=str(Path(tempfile.mkdtemp()) / "t.db"), IGNORE_HOURS="1",
                  BASE_URL=f"http://127.0.0.1:{PORT}", GROQ_API_KEY="fake")
import agent, core
BASE = os.environ["BASE_URL"]

def setUpModule():
    global SERVER
    SERVER = subprocess.Popen([sys.executable, "-m", "uvicorn", "server:app", "--port", str(PORT), "--log-level", "critical"],
                              cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(100):
        try: httpx.get(BASE + "/health"); return
        except httpx.HTTPError: time.sleep(0.2)
    raise RuntimeError("server did not start")
def tearDownModule(): SERVER.terminate(); SERVER.wait()

def user(**p): return core.create_user(p)
def pick(uid, **kw): return core.search(uid, **kw)[0]["dishes"][0]

class Core(unittest.TestCase):
    def test_bad_profiles(self):
        for p in ({"diet": []}, {"diet": "x"}, {"city": "Goa"}, {"allergens": [1]}, {"allergens": "egg"},
                  {"allergens": ["fish"]}, {"budget": "x"}, {"budget": -1}, {"lat": "a"}):
            with self.subTest(p=p), self.assertRaises(core.Refused): user(**p)
    def test_diet_and_allergens_every_city(self):
        for city in ("Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"):
            for diet in core.DIETS:
                u = user(city=city, diet=diet, allergens=["peanut", "dairy"])
                for r in core.search(u, limit=20):
                    for d in r["dishes"]:
                        self.assertIn(d["veg_type"], core.DIETS[diet])
                        self.assertFalse({"peanut", "dairy"} & set(d["allergens"]))
    def test_opening_hours_cross_midnight(self):
        real, env = core.datetime, os.environ.pop("IGNORE_HOURS")
        try:
            for hour, want in ((23, True), (1, True), (2, False), (12, False), (18, True)):
                core.datetime = type("T", (), {"now": staticmethod(lambda tz, h=hour: datetime(2026, 1, 1, h))})
                self.assertEqual(core.is_open({"is_open": True, "open_hours": "18:00-02:00"}), want, hour)
        finally: core.datetime = real; os.environ["IGNORE_HOURS"] = env
    def test_cart_and_order_rules(self):
        u = user(); d = pick(u)
        for q in (-1, 51):
            with self.assertRaises(core.Refused): core.add_to_cart(u, d["id"], q)
        with self.assertRaises(core.Refused): core.preview(u)
        core.add_to_cart(u, d["id"], 50)
        with self.assertRaises(core.Refused): core.add_to_cart(u, d["id"], 1)
        with self.assertRaises(core.Refused): core.preview(u, max_total=0)
        p = core.preview(u)
        if p["total"] > core.HIGH_VALUE:
            with self.assertRaises(core.Refused): core.place(u, p["confirmation_id"])
        o = core.place(u, p["confirmation_id"], p["total"])
        with self.assertRaises(core.Refused): core.place(u, p["confirmation_id"], p["total"])
        with self.assertRaises(core.Refused): core.track(user(), o["order_id"])
        self.assertEqual(core.cancel(u, o["order_id"])["status"], "CANCELLED")
    def test_stale_confirmation(self):
        u = user(); d = pick(u); core.add_to_cart(u, d["id"]); c = core.preview(u)["confirmation_id"]
        core.add_to_cart(u, d["id"])
        with self.assertRaises(core.Refused): core.place(u, c)

class Http(unittest.TestCase):
    def test_auth_and_validation(self):
        self.assertEqual(httpx.get(BASE + "/api/cart").status_code, 401)
        self.assertEqual(httpx.post(BASE + "/mcp", json={}).status_code, 401)
        for path, body in (("/api/signup", {"email": "a@b.c", "password": 12345678}), ("/api/signup", {}),
                           ("/api/signup", {"email": "a@b.c", "password": "password1", "profile": 3}),
                           ("/api/login", {"email": "a@b.c", "password": None}), ("/api/eval/token", {"allergens": [1]})):
            with self.subTest(body=body): self.assertEqual(httpx.post(BASE + path, json=body).status_code, 400)
        self.assertEqual(httpx.get(BASE + "/").status_code, 200)
    def test_signup_login_case_insensitive(self):
        body = {"email": "Me@X.com", "password": "password1"}
        self.assertEqual(httpx.post(BASE + "/api/signup", json=body).status_code, 200)
        self.assertEqual(httpx.post(BASE + "/api/login", json={**body, "email": "me@x.com"}).status_code, 200)
        self.assertEqual(httpx.post(BASE + "/api/signup", json=body).status_code, 400)

class Chat(unittest.TestCase):
    def test_heard(self):
        for text, avoid, total in (("under 100 min", set(), None), ("under 300", set(), 300),
                ("peanut free please", {"peanut"}, None), ("dairy-free", {"dairy"}, None),
                ("allergic to peanuts and dairy", {"peanut", "dairy"}, None), ("no nuts", {"peanut", "tree_nut"}, None),
                ("no tree nuts", {"tree_nut"}, None), ("show paneer", set(), None)):
            s = {"avoid": set(), "max_total": None}; agent.heard(text, s)
            self.assertEqual((s["avoid"], s["max_total"]), (avoid, total), text)
    def test_guards(self):
        self.assertFalse(agent._explicit_add_request("don't add the first one"))
        self.assertIsNone(agent._cart_change_request("do not remove the naan"))
        cart = [{"name": "Butter Naan"}]
        self.assertIsNone(agent._match_cart_item("remove pizza", cart))
        self.assertEqual(agent._match_cart_item("remove it", cart), cart[0])
        self.assertEqual(agent.extract_quantity("I'll take 3 naan"), 3)
    def test_rate_limit_still_lists_food(self):
        u = user(); token = core.issue_token(u)
        async def limited(msgs, tools):
            req = httpx.Request("POST", agent.URL)
            raise agent.httpx2.HTTPStatusError("429", request=req, response=agent.httpx2.Response(429, request=req))
        agent.llm = limited
        async def flow():
            out = [e async for e in agent.turn(token, "Show restaurants")]
            self.assertIn("1. ", str(out))
            await asyncio.sleep(0)
            out = [e async for e in agent.turn(token, "add option 1")]
            self.assertTrue(any(e["type"] == "preview" for e in out), out)
        asyncio.run(flow())
    def test_full_chat_flow(self):
        u = user(); token = core.issue_token(u); d = pick(u, max_price=300)
        async def fake(msgs, tools):
            self.assertNotIn("place_order", [t["function"]["name"] for t in tools])
            if msgs[-1]["role"] == "tool": return {"role": "assistant", "content": "Here are options."}
            return {"role": "assistant", "tool_calls": [{"id": "1", "type": "function",
                    "function": {"name": "search_restaurants", "arguments": '{"max_price": 300}'}}]}
        agent.llm = fake
        async def say(t): return [e async for e in agent.turn(token, t)]
        async def flow():
            await say("find food"); self.assertEqual(core.view_cart(u)["items"], [])
            events = await say("add the first one")
            self.assertTrue(any(e["type"] == "preview" for e in events), events)
            await say("add 1 more " + core.view_cart(u)["items"][0]["name"])
            self.assertEqual(core.view_cart(u)["items"][0]["quantity"], 2)
            events = await say("yes")
            self.assertFalse([e for e in events if e["type"] == "tool"])
            events += await say("add the first one") + await say("yes")
            self.assertNotIn("Error executing", str(events))
            self.assertEqual(agent._clean("Error executing tool add_to_cart: Naan (D1216)"), "Naan")
            self.assertIn("Ordered", str(events)); self.assertEqual(core.view_cart(u)["items"], [])
        asyncio.run(flow())

if __name__ == "__main__": unittest.main(verbosity=1)
