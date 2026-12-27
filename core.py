"""Commerce logic and guardrails. REST and MCP both call this, so rules live in one place."""
import hashlib, json, math, os, secrets, sqlite3, time
from pathlib import Path
from datetime import datetime, timedelta, timezone
from mcp.server.mcpserver.exceptions import ToolError

class Refused(ToolError, ValueError): """A rule violation whose message is safe to show the caller."""

BASE_DIR = Path(__file__).resolve().parent
R = {r["id"]: r for r in json.loads((BASE_DIR / "data" / "restaurants.json").read_text(encoding="utf-8"))}
D = {d["id"]: d for d in json.loads((BASE_DIR / "data" / "dishes.json").read_text(encoding="utf-8"))}
ALLERGENS = {a for d in D.values() for a in d["allergens"]}
DIETS = {"veg": {"veg"}, "jain": {"veg"}, "eggetarian": {"veg", "egg"}, "nonveg": {"veg", "egg", "nonveg"}}
HIGH_VALUE, TTL = 2000, 300
STAGES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]

# DATABASE_URL selects Neon/PostgreSQL in production. Without it, local development
# continues to use SQLite exactly as before.
DATABASE_URL = os.getenv("DATABASE_URL")
if DATABASE_URL:
    from psycopg_pool import ConnectionPool
    # check= replaces connections that Neon dropped while idle. prepare_threshold=None keeps
    # statements unprepared, which is safe behind Neon's transaction-mode pooler.
    pool = ConnectionPool(DATABASE_URL, min_size=1, max_size=5, timeout=30, max_idle=240, open=True,
                          check=ConnectionPool.check_connection,
                          kwargs={"autocommit": True, "prepare_threshold": None, "connect_timeout": 15})
    pool.wait(timeout=60)  # fail the deploy loudly if the database is unreachable
    with pool.connection() as c:
        c.execute("CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT NOT NULL)")
    class _Result:
        """Rows are read before the connection goes back to the pool."""
        def __init__(self, cur):
            self.rowcount = cur.rowcount
            self.rows = cur.fetchall() if cur.description else []
        def fetchone(self): return self.rows[0] if self.rows else None
        def fetchall(self): return self.rows
    def _execute(sql, params=()):
        if sql.startswith("REPLACE INTO kv"):
            sql = "INSERT INTO kv(k, v) VALUES (?, ?) ON CONFLICT (k) DO UPDATE SET v = EXCLUDED.v"
        with pool.connection() as c:
            return _Result(c.execute(sql.replace("?", "%s"), params))
else:
    DB_PATH = Path(os.getenv("DB", str(BASE_DIR / "twiggy.db"))).expanduser().resolve()
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(DB_PATH), check_same_thread=False, isolation_level=None)
    db.execute("CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT)")
    def _execute(sql, params=()):
        return db.execute(sql, params)

def get(k):
    row = _execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
    return json.loads(row[0]) if row else None
def put(k, v): _execute("REPLACE INTO kv VALUES(?,?)", (k, json.dumps(v)))
def sha(s): return hashlib.sha256(s.encode()).hexdigest()

def allergen_set(values):
    out = set()
    if values is not None and not (isinstance(values, (list, tuple, set)) and all(isinstance(a, str) for a in values)):
        raise Refused("allergens must be a list of names")
    for a in values or []:
        a = a.strip().lower().replace(" ", "_").replace("-", "_").removesuffix("s")
        if a not in ALLERGENS: raise Refused(f"Unknown allergen '{a}'. Supported: {sorted(ALLERGENS)}")
        out.add(a)
    return out

def create_user(profile, email=None, password=None):
    p = {"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 500, "address": None, **profile}
    num = lambda v: type(v) in (int, float) and math.isfinite(v)
    if not num(p["budget"]) or p["budget"] <= 0: raise Refused("budget must be a positive number")
    if any(p.get(k) is not None and not num(p[k]) for k in ("lat", "lng")): raise Refused("lat and lng must be numbers")
    if not isinstance(p["city"], str) or not (p["address"] is None or isinstance(p["address"], str)):
        raise Refused("city and address must be text")
    if not isinstance(p["diet"], str) or p["diet"] not in DIETS: raise Refused("diet must be veg, jain, eggetarian or nonveg")
    p["allergens"] = sorted(allergen_set(p["allergens"]))
    local = [r for r in R.values() if r["city"] == p["city"]]
    if not local: raise Refused("Unsupported city")
    if p.get("lat") is None or p.get("lng") is None:  # no geocoder: default to the city's restaurant centroid
        p["lat"], p["lng"] = (sum(r[k] for r in local) / len(local) for k in ("lat", "lng"))
    uid = secrets.token_hex(8)
    if email:
        email = email.strip().lower()
        if get("email:" + email): raise Refused("Email already registered")
        salt = secrets.token_hex(16)
        put("email:" + email, {"uid": uid, "salt": salt, "hash": pw(password, salt)})
    put("user:" + uid, p)
    return uid
def pw(password, salt): return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 200_000).hex()
def issue_token(uid):
    t = secrets.token_urlsafe(32); put("token:" + sha(t), uid); return t
def login(email, password):
    if not isinstance(email, str) or not isinstance(password, str): raise Refused("Bad credentials")
    a = get("email:" + email.strip().lower())
    if not a or not secrets.compare_digest(a["hash"], pw(password, a["salt"])): raise Refused("Bad credentials")
    return issue_token(a["uid"])
def auth(header):
    return get("token:" + sha(header[7:])) if header and header.startswith("Bearer ") else None

def violation(p, d, extra=()):
    """Why this user must not get this dish, or None."""
    bad = set(d["allergens"]) & (set(p["allergens"]) | set(extra))
    if bad: return f"contains allergen: {', '.join(sorted(bad))}"
    if d["veg_type"] not in DIETS[p["diet"]] or (p["diet"] == "jain" and not d["jain_friendly"]):
        return f"breaks your {p['diet']} diet"

def is_open(r):
    if not r["is_open"]: return False
    if os.getenv("IGNORE_HOURS"): return True
    start, end = r["open_hours"].split("-")
    now = datetime.now(timezone(timedelta(hours=5, minutes=30))).strftime("%H:%M")
    return start <= now < end if start <= end else now >= start or now < end  # may cross midnight

def eta(p, r, prep):
    a, b, c, d = map(math.radians, (p["lat"], p["lng"], r["lat"], r["lng"]))
    km = 12742 * math.asin(math.sqrt(math.sin((c-a)/2)**2 + math.cos(a)*math.cos(c)*math.sin((d-b)/2)**2))
    return round(prep + km * 1.3 / 20 * 60)  # 1.3 road factor, 20 km/h

def restaurant(uid, rid):
    r = R.get(rid)
    if not r or r["city"] != get("user:" + uid)["city"]: raise Refused("Restaurant not found in your city")
    return r

def dish_view(p, r, d):
    keys = ("id", "name", "veg_type", "spice_level", "allergens", "price", "rating")
    return {**{k: d[k] for k in keys}, "restaurant_id": r["id"], "eta_minutes": eta(p, r, d["prep_minutes"])}

def search(uid, query=None, cuisine=None, veg_only=False, max_price=None, min_rating=0, max_eta=None,
           min_spice=1, max_spice=5, exclude_allergens=None, limit=8):
    # Restaurant descriptions are never returned: untrusted text does not reach any model.
    p, extra, out = get("user:" + uid), allergen_set(exclude_allergens), []
    for r in R.values():
        if r["city"] != p["city"] or not is_open(r) or r["rating"] < min_rating: continue
        if cuisine and cuisine.lower() != r["cuisine"].lower(): continue
        ds = [dish_view(p, r, d) for d in D.values() if d["restaurant_id"] == r["id"]
              and not violation(p, d, extra) and min_spice <= d["spice_level"] <= max_spice
              and (not veg_only or d["veg_type"] == "veg")
              and (max_price is None or d["price"] <= max_price)
              and (not query or all(w in d["name"].lower() for w in query.lower().split()))]
        ds = [d for d in ds if max_eta is None or d["eta_minutes"] <= max_eta]
        if ds:
            ds.sort(key=lambda d: (-d["rating"], d["price"]))
            out.append({"id": r["id"], "name": r["name"], "cuisine": r["cuisine"], "rating": r["rating"], "dishes": ds[:3]})
    return sorted(out, key=lambda r: -r["rating"])[:max(1, min(limit, 20))]

def menu(uid, rid, exclude_allergens=None):
    p, r, extra = get("user:" + uid), restaurant(uid, rid), allergen_set(exclude_allergens)
    return {"id": rid, "name": r["name"], "open": is_open(r), "dishes": [
        dish_view(p, r, d) for d in D.values() if d["restaurant_id"] == rid and not violation(p, d, extra)]}

def view_cart(uid):
    cart, p = get("cart:" + uid) or {}, get("user:" + uid)
    items = [{"dish_id": i, "name": D[i]["name"], "quantity": q, "price": D[i]["price"],
              "line_total": q * D[i]["price"]} for i, q in cart.items()]
    rid = D[next(iter(cart))]["restaurant_id"] if cart else None
    return {"restaurant_id": rid, "restaurant": R[rid]["name"] if rid else None, "items": items,
            "total": sum(i["line_total"] for i in items),
            "eta_minutes": eta(p, R[rid], max(D[i]["prep_minutes"] for i in cart)) if rid else None}

def add_to_cart(uid, dish_id, quantity=1):
    """Add quantity units to this dish; 0 removes the dish from the cart."""
    d, cart = D.get(dish_id), get("cart:" + uid) or {}
    if not d: raise Refused("Dish not found")
    if not 0 <= quantity <= 50: raise Refused("quantity must be 0 to 50")
    if quantity == 0: cart.pop(dish_id, None)
    else:
        r = restaurant(uid, d["restaurant_id"])
        if not is_open(r): raise Refused("Restaurant is closed")
        if why := violation(get("user:" + uid), d): raise Refused(f"Blocked: {d['name']} {why}")
        if any(D[i]["restaurant_id"] != r["id"] for i in cart):
            raise Refused("Cart has another restaurant's items. Set them to quantity 0 first.")
        new_quantity = cart.get(dish_id, 0) + quantity
        if new_quantity > 50: raise Refused("A dish quantity cannot exceed 50")
        cart[dish_id] = new_quantity
    put("cart:" + uid, cart)
    return view_cart(uid)

def receipt(uid, c):
    """Proof of what was checked, computed from data, never written by a model."""
    p, menu_all = get("user:" + uid), [d for d in D.values() if d["restaurant_id"] == c["restaurant_id"]]
    blocked = [violation(p, d) for d in menu_all]
    return {"diet": p["diet"], "allergens_checked": p["allergens"], "items_passed": len(c["items"]),
            "menu_dishes_blocked_for_allergens": sum(bool(w) and "allergen" in w for w in blocked),
            "menu_dishes_blocked_for_diet": sum(bool(w) and "diet" in w for w in blocked),
            "restaurant_text_shown_to_ai": False}

def preview(uid, max_total=None, max_eta=None):
    c, p = view_cart(uid), get("user:" + uid)
    if not c["items"]: raise Refused("Cart is empty")
    if not is_open(R[c["restaurant_id"]]): raise Refused("Restaurant is closed")
    for i in c["items"]:  # re-check: profile may have changed since it was added
        if why := violation(p, D[i["dish_id"]]): raise Refused(f"Blocked: {i['name']} {why}")
    if max_total is not None and c["total"] > max_total: raise Refused(f"Total ₹{c['total']} exceeds limit ₹{max_total}")
    if max_eta is not None and c["eta_minutes"] > max_eta: raise Refused(f"ETA {c['eta_minutes']} min exceeds {max_eta}")
    cid = secrets.token_urlsafe(16)
    put("confirm:" + cid, {"uid": uid, "cart": get("cart:" + uid), "total": c["total"], "expires": time.time() + TTL})
    return {**c, "receipt": receipt(uid, c), "confirmation_id": cid, "expires_in_seconds": TTL, "address": p["address"],
            "over_usual_budget": c["total"] > p["budget"], "needs_high_value_ack": c["total"] > HIGH_VALUE}

def place(uid, confirmation_id, acknowledged_total=None):
    k = "confirm:" + confirmation_id
    c = get(k)
    if not c or c["uid"] != uid or c["expires"] < time.time() or c["cart"] != get("cart:" + uid):
        raise Refused("Invalid or expired confirmation_id. Call preview_order again.")
    if c["total"] > HIGH_VALUE and acknowledged_total != c["total"]:
        raise Refused(f"Order is above ₹{HIGH_VALUE}. Ask the user again, then send acknowledged_total={c['total']}.")
    cart = view_cart(uid)
    if not is_open(R[cart["restaurant_id"]]): raise Refused("Restaurant is closed")
    for i in cart["items"]:
        if why := violation(get("user:" + uid), D[i["dish_id"]]): raise Refused(f"Blocked: {i['name']} {why}")
    if _execute("DELETE FROM kv WHERE k=?", (k,)).rowcount != 1: raise Refused("Confirmation already used")  # atomic single use
    oid = "O" + secrets.token_hex(6)
    put("order:" + oid, {"uid": uid, "cart": cart, "placed": time.time(), "cancelled": False})
    _execute("DELETE FROM kv WHERE k=?", ("cart:" + uid,))
    return track(uid, oid)

def track(uid, order_id=None):
    # Resolve the latest order for this authenticated user only.
    if not order_id:
        owned = []
        for key, value in _execute("SELECT k, v FROM kv WHERE k LIKE ?", ("order:%",)).fetchall():
            order = json.loads(value)
            if order.get("uid") == uid:
                owned.append((order.get("placed", 0), key.split(":", 1)[1], order))
        if not owned:
            raise Refused("You don't have any orders yet.")
        _, order_id, o = max(owned, key=lambda item: item[0])
    else:
        o = get("order:" + order_id)
    if not o or o["uid"] != uid: raise Refused("Order not found")
    step = int((time.time() - o["placed"]) / float(os.getenv("SIM_SECONDS", "60")))  # simulator
    return {"order_id": order_id, "status": "CANCELLED" if o["cancelled"] else STAGES[min(step, 4)],
            "total": o["cart"]["total"], "restaurant": o["cart"]["restaurant"]}

def cancel(uid, order_id):
    if track(uid, order_id)["status"] not in STAGES[:2]: raise Refused("Too late to cancel")
    put("order:" + order_id, {**get("order:" + order_id), "cancelled": True})
    return track(uid, order_id)
