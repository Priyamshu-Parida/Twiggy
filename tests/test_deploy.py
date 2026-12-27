"""Deployment regressions. Run: python tests/test_deploy.py (set DATABASE_URL to run on PostgreSQL)."""
import json, os, socket, subprocess, sys, tempfile, threading, time, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import httpx2 as httpx
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

def free_port():
    with socket.socket() as s: s.bind(("127.0.0.1", 0)); return s.getsockname()[1]

# A stand-in for Groq: it asks for one search, then answers.
class FakeGroq(BaseHTTPRequestHandler):
    def do_POST(self):
        msgs = json.loads(self.rfile.read(int(self.headers["content-length"])))["messages"]
        m = ({"role": "assistant", "content": "FAKE-OK"} if msgs[-1]["role"] == "tool" else
             {"role": "assistant", "tool_calls": [{"id": "1", "type": "function",
              "function": {"name": "search_restaurants", "arguments": "{}"}}]})
        out = json.dumps({"choices": [{"message": m}]}).encode()
        self.send_response(200); self.send_header("content-length", str(len(out))); self.end_headers(); self.wfile.write(out)
    def log_message(self, *a): pass

PORT = free_port()
BASE = f"http://127.0.0.1:{PORT}"

def setUpModule():
    global SERVER, GROQ
    GROQ = ThreadingHTTPServer(("127.0.0.1", 0), FakeGroq)
    threading.Thread(target=GROQ.serve_forever, daemon=True).start()
    env = {**os.environ, "DB": str(Path(tempfile.mkdtemp()) / "t.db"), "IGNORE_HOURS": "1", "PORT": str(PORT),
           "GROQ_API_KEY": "fake", "LIMIT_CHAT_PER_MINUTE": "2", "LIMIT_LOGINS_PER_5MIN": "2"}
    env.pop("BASE_URL", None)  # as on Render
    code = (f"import agent, uvicorn; agent.URL='http://127.0.0.1:{GROQ.server_port}'; "
            f"uvicorn.run('server:app', port={PORT}, log_level='critical')")
    SERVER = subprocess.Popen([sys.executable, "-c", code], cwd=ROOT, env=env)
    for _ in range(150):
        try: httpx.get(BASE + "/health"); return
        except httpx.HTTPError: time.sleep(0.2)
    raise RuntimeError("server did not start")
def tearDownModule(): SERVER.terminate(); SERVER.wait(); GROQ.shutdown()

class Deploy(unittest.TestCase):
    def test_chat_uses_render_port_and_is_limited(self):
        token = httpx.post(BASE + "/api/eval/token", json={}).json()["token"]
        h = {"authorization": "Bearer " + token}
        def chat(): return httpx.post(BASE + "/api/chat", headers=h, json={"message": "find food"}, timeout=30)
        self.assertIn("FAKE-OK", chat().text)
        self.assertEqual(chat().status_code, 200)
        self.assertEqual(chat().status_code, 429)
    def test_login_limit(self):
        codes = [httpx.post(BASE + "/api/login", json={"email": "z@z.z", "password": "x"}).status_code for _ in range(3)]
        self.assertEqual(codes, [400, 400, 429])

class Database(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("DB", str(Path(tempfile.mkdtemp()) / "u.db")); os.environ["IGNORE_HOURS"] = "1"
        import core; cls.core = core
    def test_latest_order(self):
        c = self.core; u = c.create_user({})
        with self.assertRaises(c.Refused): c.track(u)
        c.add_to_cart(u, c.search(u)[0]["dishes"][0]["id"]); p = c.preview(u)
        o = c.place(u, p["confirmation_id"], p["total"])
        self.assertEqual(c.track(u)["order_id"], o["order_id"])
    @unittest.skipUnless(os.getenv("DATABASE_URL"), "PostgreSQL only")
    def test_recovers_from_dropped_connections(self):
        import psycopg
        c = self.core; c.put("t:drop", 1)
        # Kill every other backend of this database, as an idle suspend would.
        with psycopg.connect(os.environ.get("ADMIN_URL", os.environ["DATABASE_URL"]), autocommit=True) as a:
            a.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                      "WHERE datname=current_database() AND pid<>pg_backend_pid()")
        time.sleep(0.5)
        self.assertEqual(c.get("t:drop"), 1)

if __name__ == "__main__": unittest.main()
