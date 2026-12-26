from langchain_core.messages import AIMessage, SystemMessage
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition

from Agents.context import recent_history
from Agents.prompts import build_prompt
from Agents.session_guard import bind_customer_to_session
from LLM.connectionLLM import get_LLm
from memory.check_pointer import get_checkpointer
from Tools.common_tools import handoff_to_human, search_store_policy
from Tools.order_tools import cancel_order, my_orders, order_status
from Tools.product_tools import search_products


# Support answers questions and handles status, cancel and handoff.
# Placing orders, payments and cart changes belong to the order flow (Agents/booking.py), not here.
TOOLS = [
    search_products,
    my_orders,
    order_status,
    cancel_order,
    search_store_policy,
    handoff_to_human,
]

llm = get_LLm().bind_tools(TOOLS)

CHECKPOINTER = get_checkpointer()
MAX_STEPS = 20


class SupportState(MessagesState):
    customer_id: int


def call_model(state: SupportState):
    prompt = SystemMessage(content=build_prompt("support", state["customer_id"]))
    response = llm.invoke([prompt] + recent_history(state["messages"]))
    for call in (getattr(response, "tool_calls", None) or []):
        raw = call["args"].get("customer_id")
        if raw is not None and raw != state["customer_id"]:
            print(f"[GUARD] model sent customer_id={raw}, bound to {state['customer_id']}")
    response = bind_customer_to_session(response, state["customer_id"], state["messages"])
    return {"messages": [response]}


def route_after_agent(state: SupportState):
    last = state["messages"][-1]
    if getattr(last, "tool_calls", None):
        return "tools"
    return END


builder = StateGraph(SupportState)
builder.add_node("agent", call_model)
builder.add_node("tools", ToolNode(TOOLS))
builder.add_edge(START, "agent")
builder.add_conditional_edges("agent", route_after_agent, {"tools": "tools", END: END})
builder.add_edge("tools", "agent")

support_agent = builder.compile(checkpointer=CHECKPOINTER)


def run_support_agent(customer_id: int, message: str, thread_id: str):
    """Send one customer message. The customer_id comes from the session, not the model."""
    config = {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": MAX_STEPS,
    }
    try:
        return support_agent.invoke(
            {"customer_id": customer_id, "messages": [("user", message)]},
            config=config,
        )
    except Exception as e:
        print(f"[AGENT ERROR] {type(e).__name__}: {e}")
        return {"messages": [AIMessage(
            content="Sorry, I could not complete that request. "
                    "I can connect you with a human representative."
        )]}