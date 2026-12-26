import json
import os
import sys
import tempfile
from pathlib import Path

# Use a throw-away database (the reply guard reads the payment_methods table).
os.environ["DATABASE_PATH"] = os.path.join(tempfile.mkdtemp(), "claim_test.db")
sys.path.insert(0, str(Path(__file__).resolve().parent))

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from Agents.reply_guard import SAFE_CLAIM_REPLY, sanitize_result
from Database.db import init_db

init_db(with_demo_data=True)

passed = 0
failed = 0


def check(name, condition, detail=""):
    global passed, failed
    if condition:
        passed += 1
        print(f"PASS  {name}")
    else:
        failed += 1
        print(f"FAIL  {name}  {detail}")


def tool(name, success):
    return ToolMessage(content=json.dumps({"success": success}), tool_call_id="t", name=name)


def run(*msgs):
    return sanitize_result({"messages": list(msgs)})["messages"][-1].content


check("C1 'order placed' with no tool call is blocked",
      run(HumanMessage(content="order kar do"),
          AIMessage(content="Aapka order place ho gaya hai.", id="a1")) == SAFE_CLAIM_REPLY)

check("C2 'order placed' backed by a successful place_order is kept",
      run(HumanMessage(content="haan"), tool("place_order", True),
          AIMessage(content="Aapka order place ho gaya hai.", id="a2"))
      == "Aapka order place ho gaya hai.")

check("C3 'order placed' with a FAILED place_order is blocked",
      run(HumanMessage(content="haan"), tool("place_order", False),
          AIMessage(content="Aapka order place ho gaya hai.", id="a3")) == SAFE_CLAIM_REPLY)

check("C4 read-only status listing is kept",
      run(HumanMessage(content="mere orders dikhao"), tool("my_orders", True),
          AIMessage(content="Order 3: status placed.", id="a4")) == "Order 3: status placed.")

check("C5 negated claim ('no order placed') is kept when my_orders looked",
      run(HumanMessage(content="order status?"), tool("my_orders", True),
          AIMessage(content="Aapke ab tak koi order placed nahi hua hai.", id="a5"))
      == "Aapke ab tak koi order placed nahi hua hai.")

check("C5b negated claim with NO tool behind it is blocked (a guess about the customer's data)",
      run(HumanMessage(content="order status?"),
          AIMessage(content="Aapke ab tak koi order placed nahi hua hai.", id="a5b")) == SAFE_CLAIM_REPLY)

check("C6 'cancelled' with no cancel_order is blocked",
      run(HumanMessage(content="cancel kar do"),
          AIMessage(content="Your order has been cancelled.", id="a6")) == SAFE_CLAIM_REPLY)

check("C7 'added to cart' backed by add_to_cart is kept",
      run(HumanMessage(content="haan add kar do"), tool("add_to_cart", True),
          AIMessage(content="Mouse cart mein add ho gaya hai.", id="a7"))
      == "Mouse cart mein add ho gaya hai.")

check("C8 'added to cart' with no tool is blocked",
      run(HumanMessage(content="cart mein daal do"),
          AIMessage(content="Mouse cart mein add ho gaya hai.", id="a8")) == SAFE_CLAIM_REPLY)

check("C9 success from an EARLIER turn does not back this turn's claim",
      run(HumanMessage(content="haan"), tool("place_order", True),
          HumanMessage(content="order status?"),
          AIMessage(content="Aapka order place ho gaya hai.", id="a9")) == SAFE_CLAIM_REPLY)

check("C10 screenshot-style claim with no tool is blocked",
      run(HumanMessage(content="card"),
          AIMessage(content="Aapka order Wireless Mouse ke saath place ho gaya hai aur payment card se process ki jayegi.", id="a10"))
      == SAFE_CLAIM_REPLY)

check("C11 question asking for confirmation is kept",
      run(HumanMessage(content="order karna hai"),
          AIMessage(content="Kya aap order place karna chahte hain? (yes / no)", id="a11"))
      == "Kya aap order place karna chahte hain? (yes / no)")

check("C12 Roman Urdu claim with no tool is blocked",
      run(HumanMessage(content="order kar do"),
          AIMessage(content="Aapka order ho gaya hai.", id="a12")) == SAFE_CLAIM_REPLY)

check("C13 'cart khali hai' after get_cart found no cart is kept",
      run(HumanMessage(content="mera cart?"), tool("get_cart", False),
          AIMessage(content="Aap ka cart khali hai.", id="a13")) == "Aap ka cart khali hai.")

check("C14 'added' backed only by a get_cart read is blocked",
      run(HumanMessage(content="add kar do"), tool("get_cart", True),
          AIMessage(content="Mouse cart mein add ho gaya hai.", id="a14")) == SAFE_CLAIM_REPLY)

check("C15 'cannot add' after a failed add_to_cart (limit or stock) is kept",
      run(HumanMessage(content="5 mouse"), tool("add_to_cart", False),
          AIMessage(content="Aap 5 mouse add nahi kar sakte, limit 3 hai.", id="a15"))
      == "Aap 5 mouse add nahi kar sakte, limit 3 hai.")

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)