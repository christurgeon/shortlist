"""Get the JSON object from the text of a model response."""
from __future__ import annotations

import contextlib
import json
import re
from typing import Optional


def _salvage_json(text: str) -> Optional[str]:
    """Strip code fences, then return the first *balanced* {...} object. A string- and
    escape-aware brace scan avoids the first-`{`..last-`}` trap, where trailing prose
    containing a `}` breaks json.loads on a valid object."""
    if not text:
        return None
    t = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", t, re.DOTALL)
    if fence:
        t = fence.group(1).strip()
    start = t.find("{")
    if start == -1:
        return None
    depth, in_str, esc = 0, False, False
    for i in range(start, len(t)):
        c = t[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            continue
        if c == '"':
            in_str = True
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return t[start:i + 1]
    return None   # unbalanced / truncated object -> let the caller retry


_THESIS_KEYS = ("bull_case", "bear_case", "what_would_change_my_mind", "takeaway")


def _parse_payload(text: str) -> Optional[dict]:
    """Salvage and parse the model's JSON object, or None if there is none. Raises
    json.JSONDecodeError like json.loads. Repairs one misplaced brace: the model can
    close 'thesis' a key early, which leaves 'takeaway' at the root and, when the root
    then closes too, 'call' after the object, where salvage alone would drop it."""
    salvaged = _salvage_json(text)
    if salvaged is None:
        return None
    payload = json.loads(salvaged)
    rest = text[text.find(salvaged) + len(salvaged):]
    if rest.lstrip().startswith(","):
        rejoined = _salvage_json(salvaged[:-1] + rest)
        with contextlib.suppress(json.JSONDecodeError):
            payload = json.loads(rejoined) if rejoined else payload
    thesis = payload.get("thesis")
    if isinstance(thesis, dict):
        for key in _THESIS_KEYS:
            if key not in thesis and key in payload:
                thesis[key] = payload.pop(key)
        if "call" not in payload and isinstance(thesis.get("call"), dict):
            payload["call"] = thesis.pop("call")
    return payload
