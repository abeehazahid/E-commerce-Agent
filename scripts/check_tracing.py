"""Check LangSmith tracing before you trust it.

    python scripts/check_tracing.py          # offline: env settings + masking self-test
    python scripts/check_tracing.py --live   # also sends ONE small test trace to LangSmith

The --live run uses no model and costs no Groq/Gemini tokens. In LangSmith, open the
project and look for a run named "tracing_check": its input must show [EMAIL] and
[PHONE], never the real values.
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: F401, E402  (loads .env)
from observability import (  # noqa: E402
    build_run_config, customer_ref, flush_traces, mask_text, tracing_requested,
)

MASK_CASES = [
    ("mera email ali@example.com hai", "mera email [EMAIL] hai"),
    ("phone 03001234567", "phone [PHONE]"),
    ("phone 0300-1234567", "phone [PHONE]"),
    ("phone +92 300 1234567", "phone [PHONE]"),
    ("phone 923001234567", "phone [PHONE]"),
    ("phone 3001234567", "phone [PHONE]"),
    ("call +1 415 555 2671 now", "call [PHONE] now"),
    # Things that must NOT be masked:
    ("order 15, total 1200, qty 2", "order 15, total 1200, qty 2"),
    ("created 2026-12-11 06:11:00", "created 2026-12-11 06:11:00"),
    ("price 15000 aur shipping 200", "price 15000 aur shipping 200"),
]


def offline_checks():
    failed = 0
    print("Masking self-test")
    for text, expected in MASK_CASES:
        got = mask_text(text)
        ok = got == expected
        failed += 0 if ok else 1
        print(f"  {'PASS' if ok else 'FAIL'}  {text!r} -> {got!r}")
    print("\nSettings")
    print(f"  LANGSMITH_TRACING   : {os.getenv('LANGSMITH_TRACING') or '(not set)'}  -> requested={tracing_requested()}")
    print(f"  LANGSMITH_API_KEY   : {'set' if os.getenv('LANGSMITH_API_KEY') else 'MISSING'}")
    print(f"  LANGSMITH_PROJECT   : {os.getenv('LANGSMITH_PROJECT') or '(default)'}")
    print(f"  customer_ref(7)     : {customer_ref(7)}   guest: {customer_ref(0)}")
    return failed


def live_check():
    from langchain_core.runnables import RunnableLambda
    from langsmith import Client

    print("\nLive check")
    try:
        next(iter(Client().list_projects(limit=1)), None)
        print("  PASS  API key accepted by LangSmith")
    except Exception as e:  # noqa: BLE001
        print(f"  FAIL  could not reach LangSmith: {type(e).__name__}: {e}")
        return 1

    cfg = build_run_config("check", 0, "tracing-check")
    cfg["run_name"] = "tracing_check"
    RunnableLambda(lambda text: {"echo": text}).invoke(
        "test mail ali@example.com phone 03001234567", config=cfg
    )
    flush_traces()
    print("  Sent. Open LangSmith -> project -> run 'tracing_check' and confirm the input is masked.")
    return 0


if __name__ == "__main__":
    failures = offline_checks()
    if "--live" in sys.argv:
        failures += live_check()
    print("\nRESULT:", "all good" if failures == 0 else f"{failures} problem(s)")
    sys.exit(1 if failures else 0)
