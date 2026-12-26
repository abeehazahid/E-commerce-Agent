from dotenv import load_dotenv
load_dotenv()

from Agents.identites import identify_customer, needs_identity
from Agents.supervisor import run_supervisor
from observability import flush_traces

GUEST_ID = 0  # browsing only (products, policy). Cart and orders need identity first.


def ask_details():
    """Ask for details until the customer is identified. Type 'cancel' as the name to stop."""
    print("\nCart ya order ke liye pehle aap ki details chahiye.")
    print("(Naam ki jagah 'cancel' likh kar ruk sakte hain.)")
    while True:
        name = input("Naam: ").strip()
        if name.lower() == "cancel":
            return None
        email = input("Email: ").strip()
        phone = input("Phone: ").strip()
        address = input("Address: ").strip()
        result = identify_customer(name, email, phone, address)
        if result["ok"]:
            return result
        print(f"Masla: {result['error']} Dobara likhein.")


def main():
    print("\n=== AI E-COMMERCE ASSISTANT (console) ===")
    print("Products dekh sakte hain aur policy pooch sakte hain.")
    print("Cart ya order ke liye details maangi jayengi.")
    print("Band karne ke liye 'exit' likhein.\n")

    customer_id = None
    thread_id = "console-session"

    while True:
        text = input("Customer: ").strip()
        if text.lower() in {"exit", "quit"}:
            print("Goodbye!")
            flush_traces()
            break
        if not text:
            continue

        if customer_id is None and needs_identity(text):
            result = ask_details()
            if result is None:
                print("Theek hai. Products dekh sakte hain ya policy pooch sakte hain.\n")
                continue
            customer_id = result["customer_id"]
            if result["returning"]:
                print(f"\nWelcome back, {result['name']}!\n")
            else:
                print(f"\nShukriya {result['name']}, aap ka account ban gaya.\n")

        try:
            agent, reply = run_supervisor(
                customer_id if customer_id is not None else GUEST_ID,
                text,
                thread_id,
                channel="console",
            )
            print(f"\nAI [{agent}]: {reply}\n")
        except Exception as exc:
            print(f"\nError: {type(exc).__name__}: {exc}\n")


if __name__ == "__main__":
    main()