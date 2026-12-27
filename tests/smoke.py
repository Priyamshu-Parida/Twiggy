"""Run the server with IGNORE_HOURS=1, then: python tests/smoke.py"""
import asyncio, httpx2 as httpx
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
BASE = "http://127.0.0.1:8000"

async def main():
    tok = httpx.post(BASE + "/api/eval/token", json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}).json()["token"]
    assert httpx.post(BASE + "/mcp", json={}).status_code == 401
    async with httpx.AsyncClient(headers={"Authorization": f"Bearer {tok}"}) as h:
        async with Client(streamable_http_client(BASE + "/mcp", http_client=h)) as c:
            assert len((await c.list_tools()).tools) == 8
            found = await c.call_tool("search_restaurants", {"max_price": 300, "min_spice": 4})
            dish = found.structured_content["result"][0]["dishes"][0]
            assert dish["veg_type"] == "veg" and "peanut" not in dish["allergens"]
            bad = await c.call_tool("place_order", {"confirmation_id": "fake"})
            assert bad.is_error and "preview_order" in bad.content[0].text, bad.content
            await c.call_tool("add_to_cart", {"dish_id": dish["id"]})
            cid = (await c.call_tool("preview_order", {"max_total": 300})).structured_content["confirmation_id"]
            placed = await c.call_tool("place_order", {"confirmation_id": cid})
            assert not placed.is_error
            order_id = placed.structured_content["order_id"]
            latest = await c.call_tool("track_order", {})
            assert not latest.is_error and latest.structured_content["order_id"] == order_id
            assert (await c.call_tool("place_order", {"confirmation_id": cid})).is_error

    other_tok = httpx.post(BASE + "/api/eval/token", json={"diet": "veg", "city": "Bengaluru"}).json()["token"]
    async with httpx.AsyncClient(headers={"Authorization": f"Bearer {other_tok}"}) as h:
        async with Client(streamable_http_client(BASE + "/mcp", http_client=h)) as c:
            isolated = await c.call_tool("track_order", {"order_id": order_id})
            assert isolated.is_error
    print("smoke test passed")
asyncio.run(main())
