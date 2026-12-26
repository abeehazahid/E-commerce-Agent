import os

from langchain_groq import ChatGroq

import config  # loads .env


def get_LLm():
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise ValueError("GROQ_API_KEY is not set. Copy .env.example to .env and add your key.")
    return ChatGroq(model=config.GROQ_MODEL, temperature=0, api_key=api_key)
