"""LLM adapters (provider-neutral). Only *public* website text and non-sensitive business facts may be sent.
Gemini's free tier may use prompts to improve Google products: configure a paid key or use another provider if that matters."""
from __future__ import annotations
from .base import ProviderError, http_request

class Anthropic:
    name = "anthropic"
    def __init__(self, s): self.s, self.model = s, (s.llm_model or "claude-haiku-5-5")
    def available(self): return bool(self.s.anthropic_key)
    def complete(self, system, user, max_tokens=1200):
        r = http_request("POST", "https://api.anthropic.com/v1/messages",
                         headers={"x-api-key": self.s.anthropic_key, "anthropic-version": "2023-06-01"},
                         json={"model": self.model, "max_tokens": max_tokens, "system": system,
                               "messages": [{"role": "user", "content": user}]}, timeout=60)
        if r.status_code != 200:
            raise ProviderError(f"anthropic HTTP {r.status_code}")
        return "".join(b.get("text", "") for b in r.json().get("content", []))

class Gemini:
    name = "gemini"
    def __init__(self, s): self.s, self.model = s, (s.llm_model or "gemini-2.5-flash-lite")
    def available(self): return bool(self.s.gemini_key)
    def complete(self, system, user, max_tokens=1200):
        r = http_request("POST", f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent",
                         headers={"x-goog-api-key": self.s.gemini_key},
                         json={"systemInstruction": {"parts": [{"text": system}]},
                               "contents": [{"role": "user", "parts": [{"text": user}]}],
                               "generationConfig": {"maxOutputTokens": max_tokens}}, timeout=60)
        if r.status_code != 200:
            raise ProviderError(f"gemini HTTP {r.status_code}")
        c = r.json().get("candidates", [{}])[0].get("content", {}).get("parts", [])
        return "".join(p.get("text", "") for p in c)

class OpenRouter:
    name = "openrouter"
    def __init__(self, s): self.s, self.model = s, (s.llm_model or "meta-llama/llama-3.3-70b-instruct:free")
    def available(self): return bool(self.s.openrouter_key)
    def complete(self, system, user, max_tokens=1200):
        r = http_request("POST", "https://openrouter.ai/api/v1/chat/completions",
                         headers={"Authorization": f"Bearer {self.s.openrouter_key}"},
                         json={"model": self.model, "max_tokens": max_tokens,
                               "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]},
                         timeout=60)
        if r.status_code != 200:
            raise ProviderError(f"openrouter HTTP {r.status_code}")
        return r.json()["choices"][0]["message"]["content"]

def get_llm(settings):
    n = settings.llm_name()
    return {"anthropic": Anthropic, "gemini": Gemini, "openrouter": OpenRouter}[n](settings) if n else None
