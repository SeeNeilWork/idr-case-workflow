"""Optional LLM redraft of the rationale wording (``idr offer --llm``).

Never required and never used by default. Reads an OpenAI-compatible endpoint from
environment variables (values are never printed):

* ``IDR_LLM_BASE_URL``  for example ``https://api.example.com/v1``
* ``IDR_LLM_API_KEY``
* ``IDR_LLM_MODEL``

The redraft may change wording only. The output is rejected if it mentions a
prohibited factor or introduces a dollar amount that was not in the template.
"""

from __future__ import annotations

import json
import os
import re
import urllib.request
from collections.abc import Callable, Mapping

from .factors import check_text

ENV_BASE_URL = "IDR_LLM_BASE_URL"
ENV_API_KEY = "IDR_LLM_API_KEY"
ENV_MODEL = "IDR_LLM_MODEL"

Transport = Callable[[str, dict[str, str], bytes], dict]

SYSTEM_PROMPT = (
    "You edit dispute rationale text for clarity. Keep every fact and number exactly. "
    "Do not add facts, numbers or arguments. Never mention billed charges, usual and "
    "customary charges, or Medicare, Medicaid, CHIP, TRICARE or VA rates."
)

_DOLLARS = re.compile(r"\$[\d,]+\.\d{2}")


class LLMUnavailable(RuntimeError):
    """The optional LLM endpoint is not configured."""


class LLMRejected(ValueError):
    """The LLM output failed the permitted-factor or number check."""


def _urllib_transport(url: str, headers: dict[str, str], body: bytes) -> dict:
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode("utf-8"))


def validate_redraft(original: str, redraft: str) -> str:
    hits = check_text(redraft)
    if hits:
        found = ", ".join(sorted({h.matched for h in hits}))
        raise LLMRejected(f"LLM text mentions prohibited factor(s): {found}")
    new_amounts = set(_DOLLARS.findall(redraft)) - set(_DOLLARS.findall(original))
    if new_amounts:
        raise LLMRejected(f"LLM text introduced new dollar amounts: {sorted(new_amounts)}")
    return redraft


def redraft(
    text: str,
    env: Mapping[str, str] | None = None,
    transport: Transport | None = None,
) -> str:
    env = os.environ if env is None else env
    base, key, model = env.get(ENV_BASE_URL), env.get(ENV_API_KEY), env.get(ENV_MODEL)
    if not (base and key and model):
        raise LLMUnavailable(f"--llm needs {ENV_BASE_URL}, {ENV_API_KEY} and {ENV_MODEL} to be set")
    payload = {
        "model": model,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": text},
        ],
    }
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {key}"}
    send = transport or _urllib_transport
    data = send(
        base.rstrip("/") + "/chat/completions", headers, json.dumps(payload).encode("utf-8")
    )
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMRejected("LLM response had no message content") from exc
    return validate_redraft(text, str(content).strip())
