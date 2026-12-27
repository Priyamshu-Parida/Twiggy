"""Regression tests for explicit user selection and checkout authorization."""
import sys
sys.path.insert(0, ".")
import agent

candidates = [
    ("D1216", "Kadai Paneer (Combo)"),
    ("D1217", "Paneer Butter Masala"),
]

# A search/recommendation request must never authorize a cart mutation or preview.
search_request = "Find me a vegetarian paneer dish under 300 rupees."
assert not agent._explicit_add_request(search_request)
assert not agent._explicit_checkout_request(search_request)
assert agent._selected_dish_id(search_request, candidates) is None

# Explicit ordinal and named selections resolve only to dishes in the latest results.
assert agent._explicit_add_request("Add the first one to my cart")
assert agent._selected_dish_id("Add the first one to my cart", candidates) == "D1216"
assert agent._selected_dish_id("I'll take Kadai Paneer (Combo)", candidates) == "D1216"
assert agent._selected_dish_id("Add option 2", candidates) == "D1217"

# Checkout is allowed only after an explicit checkout/preview request.
assert agent._explicit_checkout_request("Please show my order preview")
assert agent._explicit_checkout_request("Proceed to checkout")
assert not agent._explicit_checkout_request("Show me some paneer dishes")

print("genie guard tests passed")
