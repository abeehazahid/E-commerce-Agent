import sqlite3

from langchain_core.tools import tool

from Database.db import get_db_connection
from Tools.errors import public_error
from RAG.Rag_sys import search_policy


@tool
def handoff_to_human(
    customer_id: int,
    issue: str,
    conversation_summary: str,
    urgency: str = "medium"
) -> dict:
    """Save a customer support handoff request for a human representative.

    Use this tool when the customer needs human assistance, the issue cannot
    be resolved by the AI agent, or the customer explicitly requests a human.
    """
    if customer_id <= 0:
        return {"success": False, "message": "Invalid customer ID."}

    if not issue or not issue.strip():
        return {"success": False, "message": "Please provide the customer's issue."}

    if not conversation_summary or not conversation_summary.strip():
        return {"success": False, "message": "Please provide a conversation summary."}

    urgency = urgency.strip().lower()
    if urgency not in ["low", "medium", "high"]:
        return {"success": False, "message": "Urgency must be low, medium, or high."}

    conn = None
    try:
        conn = get_db_connection()

        customer = conn.execute(
            "SELECT id FROM Customer WHERE id = ?", (customer_id,)
        ).fetchone()
        if customer is None:
            return {"success": False, "message": "Customer not found."}

        cursor = conn.execute(
            """
            INSERT INTO HandoffRequest (
                customer_id, issue, conversation_summary, urgency, status
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (customer_id, issue.strip(), conversation_summary.strip(), urgency, "pending"),
        )
        request_id = cursor.lastrowid
        conn.commit()

        return {
            "success": True,
            "handoff_required": True,
            "handoff_details": {
                "request_id": request_id,
                "customer_id": customer_id,
                "issue": issue.strip(),
                "conversation_summary": conversation_summary.strip(),
                "urgency": urgency,
                "status": "pending",
            },
            "message": (
                "Customer handoff request saved successfully. "
                "It is now available for the store owner to review."
            ),
        }
    except sqlite3.Error as e:
        if conn:
            conn.rollback()
        return {"success": False, "message": public_error("Saving the request", e)}
    finally:
        if conn:
            conn.close()


@tool
def search_store_policy(query: str) -> dict:
    """Search store policies about returns, shipping, warranty, payments,
    cancellations, and customer support.
    """
    if not query or not query.strip():
        return {"success": False, "message": "Please provide a customer question."}

    try:
        documents = search_policy(query.strip(), k=3)
        results = [
            {
                "topic": doc.metadata.get("topic", "Unknown"),
                "content": doc.page_content,
            }
            for doc in documents
        ]

        if not results:
            return {
                "success": True,
                "query": query,
                "results": [],
                "message": "No relevant store policy was found.",
            }

        return {
            "success": True,
            "query": query,
            "results": results,
            "message": "Relevant store policies retrieved successfully.",
        }
    except Exception as e:
        return {"success": False, "message": public_error("Unable to search store policies", e)}
