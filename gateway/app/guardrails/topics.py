"""Keyword based topic policy. Paraphrases are not detected."""
import re
from .text import text_of


def blocked_topic(messages: list, topics: list[str]) -> str | None:
    text = " ".join(text_of(m) for m in messages if m.get("role") == "user").lower()
    for topic in topics:
        if re.search(rf"(?<!\w){re.escape(topic.lower())}(?!\w)", text):
            return topic
    return None
