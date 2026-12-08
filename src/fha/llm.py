"""Cloud model client (OpenAI-compatible chat completions) for wording explanations.

Only masked records reach it. Every reply is checked: valid JSON, sources must be ones we gave it, numbers
must appear in the facts we gave it, no personal data patterns. Anything else falls back to the template.
Each call is logged (no text, only model, prompt version, tokens, time and outcome) and cached by input hash.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import requests

from .prompts import EXPLAIN, Prompt

PROMPT_VERSION = EXPLAIN.id
SYSTEM = EXPLAIN.text
TRANSIENT = (requests.Timeout, requests.ConnectionError)


@dataclass
class Result:
    text: str
    sources: list[str]
    used_model: bool
    reason: str               # "ok", "cache", or why the template was used
    tokens_in: int = 0
    tokens_out: int = 0


@dataclass
class Call:
    """Outcome of one harness call: the checked reply, or None and the reason the caller must fall back."""
    reply: dict | None
    reason: str               # "" ok / "cache" / why not usable
    tokens_in: int = 0
    tokens_out: int = 0
    attempts: int = 0


class Breaker:
    """After `limit` failed calls in a row the model is treated as down for `cool` seconds: callers fall back to
    their deterministic answers at once instead of each waiting for a timeout."""

    def __init__(self, limit: int = 3, cool: float = 120.0):
        self.limit, self.cool, self.fails, self.open_until = limit, cool, 0, 0.0
        self.lock = threading.Lock()

    def allow(self) -> bool:
        with self.lock:
            return time.monotonic() >= self.open_until

    def result(self, ok: bool) -> None:
        with self.lock:
            self.fails = 0 if ok else self.fails + 1
            if self.fails >= self.limit:
                self.open_until, self.fails = time.monotonic() + self.cool, 0


class LLMClient:
    def __init__(self, api_key: str, model: str, base_url: str = "https://api.openai.com/v1",
                 timeout: float = 30.0, data_dir: Path | None = None, retries: int = 1, backoff: float = 0.5,
                 daily_tokens: int | None = None, max_parallel: int = 4):
        self.base_url = base_url.rstrip("/")
        # "openai/gpt-x" is router naming; OpenAI's own API wants the bare model name
        self.model = model.split("/", 1)[1] if "api.openai.com" in self.base_url and "/" in model else model
        self.api_key, self.timeout, self.retries, self.backoff = api_key, timeout, retries, backoff
        self.cache_dir = data_dir / "cache" / "llm" if data_dir else None
        self.log_file = data_dir / "logs" / "llm_runs.jsonl" if data_dir else None
        self.breaker = Breaker()
        self.slots = threading.BoundedSemaphore(max_parallel)   # queue: at most N calls in flight
        self.daily_tokens = daily_tokens if daily_tokens is not None else int(os.environ.get("LLM_DAILY_TOKENS",
                                                                                              "300000"))
        self._lock = threading.Lock()
        self._day, self._used = time.strftime("%Y-%m-%d"), self._tokens_logged_today()

    # --- run log (no text: ids, sizes, times, outcomes) ---------------------------------------------------
    def _log(self, **row) -> None:
        if self.log_file:
            with self._lock:
                self.log_file.parent.mkdir(parents=True, exist_ok=True)
                with self.log_file.open("a", encoding="utf-8") as f:
                    f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "model": self.model,
                                        "prompt": row.pop("prompt", PROMPT_VERSION), **row}) + "\n")

    def _tokens_logged_today(self) -> int:
        day, n = time.strftime("%Y-%m-%d"), 0
        if self.log_file and self.log_file.exists():
            for line in self.log_file.read_text(encoding="utf-8").splitlines():
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if r.get("ts", "").startswith(day):
                    n += int(r.get("tokens_in", 0)) + int(r.get("tokens_out", 0))
        return n

    def _spend(self, n: int) -> None:
        with self._lock:
            if time.strftime("%Y-%m-%d") != self._day:
                self._day, self._used = time.strftime("%Y-%m-%d"), 0
            self._used += n

    def over_budget(self) -> bool:
        with self._lock:
            return self._day == time.strftime("%Y-%m-%d") and self._used >= self.daily_tokens

    # --- transport ---------------------------------------------------------------------------------------
    def chat_json(self, system: str, user: str) -> tuple[dict, int, int]:
        r = requests.post(f"{self.base_url}/chat/completions", timeout=self.timeout,
                          headers={"Authorization": f"Bearer {self.api_key}"},
                          json={"model": self.model, "response_format": {"type": "json_object"},
                                "messages": [{"role": "system", "content": system},
                                             {"role": "user", "content": user}]})
        if r.status_code == 429 or r.status_code >= 500:
            raise requests.ConnectionError(f"HTTP {r.status_code}")  # transient: retry with back-off
        r.raise_for_status()
        body = r.json()
        usage = body.get("usage") or {}
        content = body["choices"][0]["message"]["content"]
        reply = json.loads(content)
        if not isinstance(reply, dict):
            raise ValueError("reply is not a JSON object")
        return reply, usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)

    # --- the harness ---------------------------------------------------------------------------------------
    def run(self, prompt: Prompt, user: str, check, task: str, ref: str = "", trace: str = "") -> Call:
        """Call the model with a registered prompt and masked input; `check(reply) -> ''|reason` validates the
        structured output. Cached by prompt id+hash, model and input. Never raises: on any problem the Call
        carries the reason and the caller uses its deterministic answer."""
        key = hashlib.sha256(f"{prompt.id}|{prompt.hash}|{self.model}|{user}".encode()).hexdigest()[:24]
        base = {"prompt": prompt.id, "prompt_hash": prompt.hash, "task": task, "ref": ref, "trace": trace}
        cached = self.cache_dir / f"{key}.json" if self.cache_dir else None
        if cached and cached.exists():
            self._log(**base, outcome="cache", tokens_in=0, tokens_out=0, ms=0, attempts=0)
            return Call(json.loads(cached.read_text(encoding="utf-8")), "cache")
        if not self.breaker.allow():
            self._log(**base, outcome="skipped", reason="model marked down (circuit open)", attempts=0)
            return Call(None, "model marked down (circuit open)")
        if self.over_budget():
            self._log(**base, outcome="skipped", reason="daily token budget used", attempts=0)
            return Call(None, "daily token budget used")
        t0, tin, tout, reason, reply, attempts = time.monotonic(), 0, 0, "", None, 0
        with self.slots:
            for attempt in range(self.retries + 1):
                attempts += 1
                try:
                    reply, i, o = self.chat_json(prompt.text, user)
                    tin, tout = tin + i, tout + o
                    self.breaker.result(True)
                except TRANSIENT as e:
                    self.breaker.result(False)
                    reason, reply = f"call failed: {type(e).__name__}", None
                    time.sleep(self.backoff * (2 ** attempt))
                    continue
                except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as e:
                    reason, reply = f"call failed: {type(e).__name__}", None
                    continue
                reason = check(reply)
                if not reason:
                    break
        self._spend(tin + tout)
        self._log(**base, outcome="ok" if not reason else "fallback", reason=reason, tokens_in=tin,
                  tokens_out=tout, ms=int((time.monotonic() - t0) * 1000), attempts=attempts)
        if reason:
            return Call(None, reason, tin, tout, attempts)
        if cached:
            cached.parent.mkdir(parents=True, exist_ok=True)
            cached.write_text(json.dumps(reply, ensure_ascii=False), encoding="utf-8")
        return Call(reply, "", tin, tout, attempts)


def model_input(record: dict) -> dict:
    """The masked facts the model may use: no raw text beyond the masked quotes already in the record."""
    def hold(h):
        return {k: h[k] for k in ("label", "procedure", "start", "end", "end_basis", "running", "days", "payer",
                                  "caused_days", "caused_amount")} if h else None
    m = record["main_cause"]
    evidence = []
    for h in [m] + record["other_holds"] if m else record["other_holds"]:
        for e in h["evidence"]:
            evidence.append({"source": e["source"], "when": e["when"], "kind": e["kind"], "text": e["text"][:240]})
    d = record["dnd"]
    return {"job": record["job"], "direction": record["direction"], "status": record["status"],
            "verdict": record["verdict"], "confidence": record["confidence"], "main_cause": hold(m),
            "other_causes": [hold(h) for h in record["other_holds"] if h["score"] > 0],
            "dnd": {"total_chargeable_days": d["total_chargeable_days"], "total_amount_rm": d["total_amount"],
                    "still_running": d["running"], "estimated": d["estimated"],
                    "split": [{k: r[k] for k in ("label", "payer", "days", "amount")} for r in d["split"]],
                    "unexplained_days": d["unexplained_days"], "unexplained_amount_rm": d["unexplained_amount"]},
            "conflicts": record["conflicts"], "missing": record["missing"], "evidence": evidence}


def _numbers(text: str) -> set[str]:
    """Numbers as written, normalised: '1,200.00' -> '1200', '06' -> '6'."""
    out = set()
    for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text):
        n = n.replace(",", "")
        n = re.sub(r"\.0+$", "", n)
        out.add(n.lstrip("0") or "0")
    return out


def _date_numbers(text: str) -> set[str]:
    """ISO dates in the facts may be written as '23 Oct 2026' or '23/10/2026' in the reply."""
    out = set()
    for y, mo, d in re.findall(r"(\d{4})-(\d{2})-(\d{2})", text):
        out |= {y, mo.lstrip("0"), d.lstrip("0")}
    return out


def check_reply(reply: dict, facts: dict, leaks=None) -> str:
    """'' if the reply may be used, else the reason it may not."""
    text, sources = reply.get("explanation"), reply.get("sources")
    if not isinstance(text, str) or not text.strip() or not isinstance(sources, list):
        return "bad shape"
    if len(text) > 1200:
        return "too long"
    allowed = {e["source"] for e in facts["evidence"]}
    bad = [s for s in sources if s not in allowed]
    if bad:
        return f"unknown source {bad[0]!r}"
    blob = json.dumps(facts, ensure_ascii=False)
    # numbers may only come from the structured facts, not from quoted email text (which could carry an
    # injected figure); sources are allowed because they are cited, not stated as facts
    structured = json.dumps({k: v for k, v in facts.items() if k != "evidence"}, ensure_ascii=False)
    structured += " " + " ".join(f"{e['source']} {e['when'] or ''}" for e in facts["evidence"])
    known = _numbers(structured) | _date_numbers(structured)
    extra = sorted(_numbers(text) - known)
    if extra:
        return f"number not in facts: {extra[0]}"
    tokens = set(re.findall(r"\[[A-Z]+_\d+\]", text))
    if tokens - set(re.findall(r"\[[A-Z]+_\d+\]", blob)):
        return "unknown token"
    if facts["verdict"] == "not_enough_evidence" and not re.search(r"not enough|no evidence|does not show|"
                                                                   r"cannot (?:say|tell|state)", text, re.I):
        return "did not say evidence is missing"
    if leaks is not None and leaks(text):
        return "personal data pattern in reply"
    return ""


def write_explanation(record: dict, client: LLMClient | None, leaks=None, trace: str = "") -> Result:
    template = record["explanation"]
    if client is None:
        return Result(template, [], False, "model off")
    facts = model_input(record)
    user = json.dumps(facts, ensure_ascii=False, sort_keys=True)
    c = client.run(EXPLAIN, user, lambda r: check_reply(r, facts, leaks), "explain", record["job"], trace)
    if c.reply is None:
        return Result(template, [], False, c.reason, c.tokens_in, c.tokens_out)
    return Result(c.reply["explanation"], c.reply["sources"], True, c.reason or "ok", c.tokens_in, c.tokens_out)
