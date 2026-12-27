import contextlib, json, os, time
from collections import defaultdict, deque
from pathlib import Path
from typing import TypedDict
from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, FileResponse, StreamingResponse
from mcp.server.mcpserver import MCPServer, Context
import agent, core

class Dish(TypedDict):
    id: str; name: str; veg_type: str; spice_level: int; allergens: list[str]
    price: int; rating: float; restaurant_id: str; eta_minutes: int
class Restaurant(TypedDict):
    id: str; name: str; cuisine: str; rating: float; dishes: list[Dish]
class Menu(TypedDict):
    id: str; name: str; open: bool; dishes: list[Dish]
class Item(TypedDict):
    dish_id: str; name: str; quantity: int; price: int; line_total: int
class Cart(TypedDict):
    restaurant_id: str | None; restaurant: str | None; items: list[Item]; total: int; eta_minutes: int | None
class Preview(Cart):
    confirmation_id: str; expires_in_seconds: int; address: str | None
    receipt: dict; over_usual_budget: bool; needs_high_value_ack: bool
class Order(TypedDict):
    order_id: str; status: str; total: int; restaurant: str

mcp = MCPServer("twiggy")
def me(ctx: Context) -> str:
    uid = core.auth((ctx.headers or {}).get("authorization"))
    if not uid: raise core.Refused("Unauthorized")
    return uid

@mcp.tool()
def search_restaurants(ctx: Context, query: str | None = None, cuisine: str | None = None, veg_only: bool = False,
        max_price: int | None = None, min_rating: float = 0, max_eta: int | None = None, min_spice: int = 1,
        max_spice: int = 5, exclude_allergens: list[str] | None = None, limit: int = 8) -> list[Restaurant]:
    """Search open restaurants in the user's city. query matches dish names. Results already respect the user's diet and allergens."""
    return core.search(me(ctx), query, cuisine, veg_only, max_price, min_rating, max_eta, min_spice, max_spice, exclude_allergens, limit)
@mcp.tool()
def get_menu(ctx: Context, restaurant_id: str, exclude_allergens: list[str] | None = None) -> Menu:
    """Dishes this user can safely order from a restaurant."""
    return core.menu(me(ctx), restaurant_id, exclude_allergens)
@mcp.tool()
def add_to_cart(ctx: Context, dish_id: str, quantity: int = 1) -> Cart:
    """Set a dish's quantity in the cart (0 removes it)."""
    return core.add_to_cart(me(ctx), dish_id, quantity)
@mcp.tool()
def view_cart(ctx: Context) -> Cart:
    """Show the current cart."""
    return core.view_cart(me(ctx))
@mcp.tool()
def preview_order(ctx: Context, max_total: int | None = None, max_eta: int | None = None) -> Preview:
    """Preview the order and get a confirmation_id. Pass the user's stated budget and time limit. Show this to the user and wait for a yes."""
    return core.preview(me(ctx), max_total, max_eta)
@mcp.tool()
def place_order(ctx: Context, confirmation_id: str, acknowledged_total: int | None = None) -> Order:
    """Place the order ONLY after the user says yes. Above ₹2000, ask a second time and pass acknowledged_total."""
    return core.place(me(ctx), confirmation_id, acknowledged_total)
@mcp.tool()
def track_order(ctx: Context, order_id: str | None = None) -> Order:
    """Current order status. If order_id is omitted, return the latest order belonging to the authenticated user."""
    return core.track(me(ctx), order_id)
@mcp.tool()
def cancel_order(ctx: Context, order_id: str) -> Order:
    """Cancel an order that is PLACED or ACCEPTED."""
    return core.cancel(me(ctx), order_id)

mcp_app = mcp.streamable_http_app(stateless_http=True, json_response=True, host="0.0.0.0")
@contextlib.asynccontextmanager
async def lifespan(_):
    async with mcp.session_manager.run(): yield
app = FastAPI(title="Twiggy Commerce API", lifespan=lifespan)
BASE_DIR = Path(__file__).resolve().parent

@app.middleware("http")
async def guard(req: Request, call_next):
    if req.url.path.startswith("/mcp") and not await run_in_threadpool(core.auth, req.headers.get("authorization")):
        return JSONResponse({"error": "Unauthorized"}, 401)
    return await call_next(req)
@app.exception_handler(ValueError)
async def bad(_, e): return JSONResponse({"error": str(e)}, 400)
def user(req: Request):
    uid = core.auth(req.headers.get("authorization"))
    if not uid: raise HTTPException(401, "Unauthorized")
    return uid

# In-memory limits for a public demo (one process). Each is "calls per window"; override by env var.
HITS = defaultdict(deque)
def limit(name, key, default, seconds):
    now, q = time.monotonic(), HITS[(name, key)]
    while q and q[0] <= now - seconds: q.popleft()
    if len(q) >= int(os.getenv(name, default)): raise HTTPException(429, "Too many requests. Please wait and try again.")
    q.append(now)
@app.exception_handler(HTTPException)
async def http_error(_, e): return JSONResponse({"error": e.detail}, e.status_code)
def new_account(): limit("LIMIT_NEW_USERS_PER_HOUR", "all", 60, 3600)

@app.post("/api/eval/token")
def eval_token(profile: dict):
    new_account(); return {"token": core.issue_token(core.create_user(profile))}
@app.post("/api/signup")
def signup(body: dict):
    pw, email, profile = body.get("password"), body.get("email"), body.get("profile", {})
    if not (isinstance(pw, str) and len(pw) >= 8 and isinstance(email, str) and email.strip() and isinstance(profile, dict)): raise core.Refused("Need email and 8+ char password")
    new_account()
    return {"token": core.issue_token(core.create_user(body.get("profile", {}), body["email"], body["password"]))}
@app.post("/api/login")
def login(body: dict):
    limit("LIMIT_LOGINS_PER_5MIN", str(body.get("email", "")).strip().lower()[:200], 10, 300)
    return {"token": core.login(body.get("email", ""), body.get("password", ""))}
@app.get("/api/restaurants")
def restaurants(req: Request, query: str | None = None, cuisine: str | None = None, veg_only: bool = False,
                max_price: int | None = None, min_rating: float = 0, max_eta: int | None = None):
    return core.search(user(req), query, cuisine, veg_only, max_price, min_rating, max_eta)
@app.get("/api/restaurants/{rid}/menu")
def menu(rid: str, req: Request): return core.menu(user(req), rid)
@app.get("/api/cart")
def cart(req: Request): return core.view_cart(user(req))
@app.get("/api/orders/{oid}")
def order(oid: str, req: Request): return core.track(user(req), oid)
@app.get("/health")
def health(): return {"status": "ok"}

@app.get("/")
def home(): return FileResponse(BASE_DIR / "index.html")
@app.post("/api/chat")
def chat(body: dict, req: Request):
    uid = user(req)
    limit("LIMIT_CHAT_PER_MINUTE", uid, 15, 60)
    limit("LIMIT_CHAT_PER_HOUR", "all", 300, 3600)  # caps total Groq usage
    token = req.headers["authorization"][7:]
    async def events():
        async for e in agent.turn(token, str(body.get("message", ""))[:1000]):
            yield f"data: {json.dumps(e)}\n\n"
    return StreamingResponse(events(), media_type="text/event-stream")
app.mount("/", mcp_app)
