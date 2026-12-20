import re
from pathlib import Path

PROMPT_PATH = Path(__file__).parent / "prompts" / "system_v1.md"
OPEN_TAG = "<customer_message>"
CLOSE_TAG = "</customer_message>"
TAG_PATTERN = re.compile(r"<\s*/?\s*customer_message\s*>", re.IGNORECASE)


def render_system_prompt(policy: str) -> str:
    template = PROMPT_PATH.read_text(encoding="utf-8")
    return template.replace("{policy}", policy)


def wrap_customer_message(text: str) -> str:
    clean = text
    while True:
        stripped = TAG_PATTERN.sub("", clean)
        if stripped == clean:
            break
        clean = stripped
    return f"{OPEN_TAG}\n{clean}\n{CLOSE_TAG}"
