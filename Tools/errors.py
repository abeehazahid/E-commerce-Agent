"""One safe way to report a tool failure.

The model reads tool results and repeats them to the customer, so raw exception text
(table names, SQL, file paths) must never be returned. The full detail goes to the server
log instead. Call this from inside an `except` block.
"""
import logging

log = logging.getLogger("shop.tools")


def public_error(what, exc):
    """Log the real error; return a short message that is safe to show a customer."""
    log.error("%s failed: %s: %s", what, type(exc).__name__, exc, exc_info=exc)
    return f"{what} failed. Please try again in a moment."
