"""Run every offline test. Run: python tests/run_all_tests.py [--with-model]

Offline tests need no API key and no internet. --with-model also runs the scope check,
which sends ~25 short messages to your Groq model (needs GROQ_API_KEY).
Exit code is 0 only when everything passed, so this can run in CI before every deploy.
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

OFFLINE = [
    "test_guards.py",              # limits, input guard, state expiry
    "test_claim_guard.py",         # reply guard (claims the bot may not make)
    "tests/test_config.py",        # empty .env lines use defaults (DATABASE_PATH= bug)
    "tests/test_confirmation.py",  # yes / no reader
    "tests/test_order_flow.py",    # whole order flow, quoted total, price change
    "tests/test_interruptions.py", # side questions while an order is open
]
WITH_MODEL = [
    "scripts/check_scope.py",      # off-topic filter on real messages (calls Groq)
]


def run(script):
    result = subprocess.run([sys.executable, str(ROOT / script)], cwd=ROOT, capture_output=True, text=True)
    last = [line for line in result.stdout.strip().splitlines() if line.strip()][-1:] or [""]
    status = "PASS" if result.returncode == 0 else "FAIL"
    print(f"{status}  {script:32} {last[0]}")
    if result.returncode != 0:
        print(result.stdout[-1500:])
        print(result.stderr[-1500:])
    return result.returncode == 0


if __name__ == "__main__":
    scripts = OFFLINE + (WITH_MODEL if "--with-model" in sys.argv else [])
    results = [run(s) for s in scripts]
    print(f"\n{sum(results)}/{len(results)} test files passed")
    sys.exit(0 if all(results) else 1)
