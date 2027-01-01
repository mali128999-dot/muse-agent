"""Talks to the AI model. Cheap model first, stronger backup when stuck."""
import json
import re

import httpx

import config


def parse_json(text: str) -> dict:
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        return json.loads(text)
    except Exception:
        pass
    s, e = text.find("{"), text.rfind("}")
    if s != -1 and e > s:
        return json.loads(text[s:e + 1])
    raise ValueError("model did not return JSON")


class LLM:
    def __init__(self):
        self.http = httpx.AsyncClient(timeout=120)
        self.total_cost = 0.0

    def has_fallback(self):
        return bool(config.FALLBACK_API_KEY and config.FALLBACK_MODEL)

    async def _chat(self, base, key, model, p_in, p_out, messages):
        url = base.rstrip("/") + "/chat/completions"
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        body = {
            "model": model,
            "messages": messages,
            "temperature": 0.1,
            "max_tokens": 1500,
            "response_format": {"type": "json_object"},
        }
        r = await self.http.post(url, json=body, headers=headers)
        if r.status_code in (400, 422):          # some APIs don't support JSON mode
            body.pop("response_format")
            r = await self.http.post(url, json=body, headers=headers)
        if r.status_code >= 400:
            raise RuntimeError(f"{model} HTTP {r.status_code}: {r.text[:200]}")
        data = r.json()
        usage = data.get("usage") or {}
        self.total_cost += (usage.get("prompt_tokens", 0) / 1e6 * p_in
                            + usage.get("completion_tokens", 0) / 1e6 * p_out)
        return parse_json(data["choices"][0]["message"].get("content") or "")

    async def decide(self, messages, strong=False) -> dict:
        main = (config.LLM_BASE_URL, config.LLM_API_KEY, config.LLM_MODEL,
                config.PRICE_IN, config.PRICE_OUT)
        backup = (config.FALLBACK_BASE_URL, config.FALLBACK_API_KEY, config.FALLBACK_MODEL,
                  config.FALLBACK_PRICE_IN, config.FALLBACK_PRICE_OUT)
        if strong and self.has_fallback():
            order = [backup, main]
        else:
            order = [main] + ([backup] if self.has_fallback() else [])
        last = None
        for cfg in order:
            for _ in range(2):
                try:
                    return await self._chat(*cfg, messages)
                except Exception as e:
                    last = e
        raise last
