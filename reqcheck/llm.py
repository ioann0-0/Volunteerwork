"""LLM client on the standard library: Gemini, any OpenAI-compatible API, Ollama, or a mock.

Provider is picked from the environment (see .env.example). Every answer is cached on disk by a
hash of (provider, model, prompt): a second run of the same document is free, instant and
gives the same report, and the raw answers stay next to the report for audit.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path


class LLMError(RuntimeError):
    pass


@dataclass
class LLMConfig:
    provider: str
    model: str
    api_key: str = ""
    base_url: str = ""
    timeout: float = 180.0
    cache_dir: str = ".cache/llm"
    use_cache: bool = True
    min_interval: float = 4.5   # seconds between calls: Gemini free tier allows ~10-15 requests/min

    @classmethod
    def from_env(cls, provider: str | None = None, model: str | None = None) -> "LLMConfig":
        e = os.environ
        p = (provider or e.get("LLM_PROVIDER") or "").lower()
        if not p:
            p = ("gemini" if e.get("GEMINI_API_KEY") else "openai" if e.get("OPENAI_API_KEY")
                 else "ollama" if e.get("OLLAMA_BASE_URL") or e.get("OLLAMA_MODEL") else "")
        if p == "gemini":
            return cls("gemini", model or e.get("GEMINI_MODEL", "gemini-2.5-flash"), e.get("GEMINI_API_KEY", ""))
        if p == "openai":
            return cls("openai", model or e.get("OPENAI_MODEL", "gpt-4o-mini"), e.get("OPENAI_API_KEY", ""),
                       e.get("OPENAI_BASE_URL", "https://api.openai.com/v1"))
        if p == "ollama":
            return cls("ollama", model or e.get("OLLAMA_MODEL", "qwen2.5:7b"), "",
                       e.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434"), min_interval=0)
        if p == "mock":
            return cls("mock", "mock", min_interval=0)
        raise LLMError("Модель не настроена: положите GEMINI_API_KEY (или OPENAI_API_KEY / OLLAMA_BASE_URL) "
                       "в файл .env — см. .env.example и README.")


class LLM:
    def __init__(self, cfg: LLMConfig, log_dir: Path | None = None):
        self.cfg = cfg
        self.log_dir = log_dir
        self.calls = 0
        self.cached = 0
        self._last = 0.0

    @property
    def name(self) -> str:
        return f"{self.cfg.provider}:{self.cfg.model}"

    # ---------------------------------------------------------------- public
    def json(self, system: str, user: str, tag: str) -> dict:
        key = hashlib.sha256(f"{self.name}\n{system}\n{user}".encode()).hexdigest()[:24]
        cache = Path(self.cfg.cache_dir) / f"{key}.json"
        if self.cfg.use_cache and cache.exists():
            self.cached += 1
            return json.loads(cache.read_text(encoding="utf-8"))
        last_err: Exception | None = None
        for attempt in range(2):
            raw = self._call(system, user if attempt == 0 else
                             user + "\n\nПредыдущий ответ не был корректным JSON. Верни только JSON.")
            try:
                data = parse_json(raw)
                break
            except ValueError as e:
                last_err = e
        else:
            raise LLMError(f"Модель вернула не JSON ({tag}): {last_err}")
        if self.log_dir:
            self.log_dir.mkdir(parents=True, exist_ok=True)
            (self.log_dir / f"{tag}.json").write_text(raw, encoding="utf-8")
        if self.cfg.use_cache:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return data

    # ---------------------------------------------------------------- transport
    def _call(self, system: str, user: str) -> str:
        if self.cfg.provider == "mock":
            return '{"results": [], "findings": []}'
        wait = self.cfg.min_interval - (time.time() - self._last)
        if wait > 0:
            time.sleep(wait)
        for attempt in range(6):
            try:
                self._last = time.time()
                self.calls += 1
                return getattr(self, f"_{self.cfg.provider}")(system, user)
            except urllib.error.HTTPError as e:
                body = e.read().decode("utf-8", "replace")[:500]
                if e.code in (429, 500, 502, 503, 504) and attempt < 5:
                    m = re.search(r'"retryDelay":\s*"(\d+)', body)
                    delay = int(m.group(1)) + 1 if m else min(60, 5 * 2 ** attempt)
                    print(f"  модель: HTTP {e.code}, повтор через {delay} с")
                    time.sleep(delay)
                    continue
                raise LLMError(f"HTTP {e.code} от {self.cfg.provider}: {body}") from None
            except (urllib.error.URLError, TimeoutError) as e:
                if attempt < 3:
                    time.sleep(5)
                    continue
                raise LLMError(f"Нет связи с {self.cfg.provider}: {e}") from None
        raise LLMError("Модель не ответила после повторов")

    def _post(self, url: str, payload: dict, headers: dict | None = None) -> dict:
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/json", **(headers or {})})
        with urllib.request.urlopen(req, timeout=self.cfg.timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    def _gemini(self, system: str, user: str) -> str:
        url = (f"https://generativelanguage.googleapis.com/v1beta/models/{self.cfg.model}:generateContent")
        data = self._post(url, {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json"},
        }, {"x-goog-api-key": self.cfg.api_key})
        try:
            return "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
        except (KeyError, IndexError):
            raise LLMError(f"Пустой ответ Gemini: {json.dumps(data)[:300]}") from None

    def _openai(self, system: str, user: str) -> str:
        data = self._post(self.cfg.base_url.rstrip("/") + "/chat/completions", {
            "model": self.cfg.model, "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }, {"Authorization": f"Bearer {self.cfg.api_key}"})
        return data["choices"][0]["message"]["content"]

    def _ollama(self, system: str, user: str) -> str:
        data = self._post(self.cfg.base_url.rstrip("/") + "/api/chat", {
            "model": self.cfg.model, "stream": False, "think": False, "format": "json",
            "options": {"temperature": 0, "num_ctx": 32768},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        })
        return data["message"]["content"]


def parse_json(raw: str) -> dict:
    s = raw.strip()
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s)
    try:
        v = json.loads(s)
    except json.JSONDecodeError:
        a, b = s.find("{"), s.rfind("}")
        if a < 0 or b <= a:
            raise ValueError("нет JSON-объекта")
        try:
            v = json.loads(s[a:b + 1])
        except json.JSONDecodeError as e:
            raise ValueError(str(e)) from None
    if isinstance(v, list):
        v = {"findings": v}
    if not isinstance(v, dict):
        raise ValueError("ожидался JSON-объект")
    return v
