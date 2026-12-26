from langchain_core.messages import AIMessage, SystemMessage
from langgraph.graph import START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition
from Agents.session_guard import bind_customer_to_session
from Agents.prompts import build_prompt
from LLM.connectionLLM import get_LLm
from memory.check_pointer import get_checkpointer
from Tools.cart_tools import (
    get_cart,
    check_stock,
    add_to_cart,
    update_quantity,
    remove_item,
)
from Tools.common_tools import search_store_policy
from Tools.product_tools import search_products
from Agents.context import recent_history


TOOLS = [
    get_cart,
    check_stock,
    search_products,
    add_to_cart,
    update_quantity,
    remove_item,
    search_store_policy,
]

llm = get_LLm().bind_tools(TOOLS)

CHECKPOINTER = get_checkpointer()
MAX_STEPS = 20


class CartState(MessagesState):
    customer_id: int



def call_model(state: CartState):
    prompt = SystemMessage(content=build_prompt("cart", state["customer_id"]))
    response = llm.invoke([prompt] + recent_history(state["messages"]))
    response = bind_customer_to_session(response, state["customer_id"], state["messages"])
    return {"messages": [response]}


builder = StateGraph(CartState)
builder.add_node("agent", call_model)
builder.add_node("tools", ToolNode(TOOLS))
builder.add_edge(START, "agent")
builder.add_conditional_edges("agent", tools_condition)
builder.add_edge("tools", "agent")

cart_agent = builder.compile(checkpointer=CHECKPOINTER)


def run_cart_agent(customer_id: int, message: str, thread_id: str):
    """
    Send one customer message. Messages with the same thread_id share memory.
    If the model or a tool fails, return a safe message instead of crashing.
    """
    config = {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": MAX_STEPS,
    }
    try:
        return cart_agent.invoke(
            {"customer_id": customer_id, "messages": [("user", message)]},
            config=config,
        )
    except Exception as e:
        print(f"[AGENT ERROR] {type(e).__name__}: {e}")
        return {"messages": [AIMessage(
            content="Sorry, I could not complete that request. "
                    "Please try again, or I can connect you with a human representative."
        )]}