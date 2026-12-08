"""Second pass on free text with a LOCAL model (Ollama on this machine): find person names and
addresses the rules missed. Nothing leaves the computer.

The model only proposes; code decides. A proposal is used only if the exact text occurs in the
input, is not a business identifier, and looks like a name. If Ollama is down or slow, masking
still happens with the rules, and the result says the local pass did not run.
"""

from __future__ import annotations

import hashlib
import json
import re

import requests

from .detect import Span, _looks_like_person, protected_spans

PROMPT_VERSION = "local_ner_v1"
PROMPT = """You find personal data in text from a Malaysian freight forwarder (English and Malay).
List every PERSON name (people, not companies) and every street ADDRESS of a person or company.
Ignore tokens in square brackets like [PERSON_3]; they are already hidden.
Ignore job numbers, B/L numbers, container numbers, vessel names, ports, carriers and company names.
Copy each item exactly as written. Reply with JSON only: {"persons": [...], "addresses": [...]}

TEXT:
<<<
%s
>>>"""


class LocalNER:
    def __init__(self, base_url: str, model: str, timeout: float = 60.0):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self._cache: dict[str, list[Span]] = {}
        self.available = True

    def find(self, text: str) -> list[Span] | None:
        """Spans found by the model, or None if the local model could not be used."""
        if not text.strip() or not re.search(r"[A-Za-z]{3}", text):
            return []
        key = hashlib.sha256(text.encode()).hexdigest()
        if key in self._cache:
            return self._cache[key]
        try:
            r = requests.post(f"{self.base_url}/api/chat", timeout=self.timeout, json={
                "model": self.model, "stream": False, "think": False, "format": "json",
                "options": {"temperature": 0},
                "messages": [{"role": "user", "content": PROMPT % text}],
            })
            r.raise_for_status()
            data = json.loads(r.json()["message"]["content"])
        except (requests.RequestException, ValueError, KeyError, TypeError):
            return None
        spans = self._validate(text, data)
        self._cache[key] = spans
        return spans

    @staticmethod
    def _validate(text: str, data) -> list[Span]:
        if not isinstance(data, dict):
            return []
        protected = protected_spans(text)
        spans: list[Span] = []
        for kind, items in (("PERSON", data.get("persons")), ("ADDRESS", data.get("addresses"))):
            for item in items if isinstance(items, list) else []:
                if not isinstance(item, str) or len(item.strip()) < 3 or "[" in item:
                    continue
                item = item.strip()
                if kind == "PERSON" and not _looks_like_person(item):
                    continue
                for m in re.finditer(re.escape(item), text):
                    if not any(a < m.end() and m.start() < b for a, b in protected):
                        spans.append(Span(m.start(), m.end(), kind, item, "local_model"))
        return spans
