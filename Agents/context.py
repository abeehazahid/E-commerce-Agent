from langchain_core.messages import HumanMessage, trim_messages

# Rough budget (about 4 characters per token) for conversation history sent to the model.
MAX_CONTEXT_TOKENS = 8000


def _rough_tokens(messages):
    return sum(len(str(getattr(m, "content", "") or "")) // 4 + 10 for m in messages)


def recent_history(messages):
    """
    Keep only the recent part of the chat for the model.
    The window starts on a human message, so tool calls and tool results are never split.
    """
    trimmed = trim_messages(
        messages,
        max_tokens=MAX_CONTEXT_TOKENS,
        strategy="last",
        token_counter=_rough_tokens,
        start_on="human",
        include_system=False,
        allow_partial=False,
    )
    if not any(isinstance(m, HumanMessage) for m in trimmed):
        # The newest customer message alone is over budget: send it anyway.
        return list(messages[-1:])
    return list(trimmed)