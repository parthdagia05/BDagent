"""Web search providers (website discovery / independent existence evidence). Normalised to {title,url,snippet,date}."""
from __future__ import annotations
from .base import AuthError, ProviderError, QuotaExceeded, RateLimitError, TransientProviderError, classify_http_error, http_request

def _raise_search_error(name: str, r) -> None:
    kind = classify_http_error(r.status_code, r.text)
    msg = f"{name} HTTP {r.status_code}"
    if kind == "auth":
        raise AuthError(msg)
    if kind == "daily_quota":
        raise QuotaExceeded(msg)
    if kind == "rate_limit":
        raise RateLimitError(msg)
    if kind == "transient":
        raise TransientProviderError(msg)
    raise ProviderError(msg)

class Serper:
    name = "serper"
    def __init__(self, s): self.s = s
    def available(self): return bool(self.s.serper_key)
    def search(self, query, num=5):
        r = http_request("POST", "https://google.serper.dev/search", headers={"X-API-KEY": self.s.serper_key},
                         json={"q": query, "num": num, "gl": "in"}, timeout=self.s.http_timeout)
        if r.status_code != 200:
            _raise_search_error("serper", r)
        return [{"title": o.get("title"), "url": o.get("link"), "snippet": o.get("snippet"), "date": o.get("date")}
                for o in r.json().get("organic", [])]

class Tavily:
    name = "tavily"
    def __init__(self, s): self.s = s
    def available(self): return bool(self.s.tavily_key)
    def search(self, query, num=5):
        r = http_request("POST", "https://api.tavily.com/search",
                         headers={"Authorization": f"Bearer {self.s.tavily_key}"},
                         json={"query": query, "max_results": num, "country": "india"}, timeout=self.s.http_timeout)
        if r.status_code != 200:
            _raise_search_error("tavily", r)
        return [{"title": o.get("title"), "url": o.get("url"), "snippet": o.get("content"),
                 "date": o.get("published_date")} for o in r.json().get("results", [])]

class Brave:
    name = "brave"
    def __init__(self, s): self.s = s
    def available(self): return bool(self.s.brave_key)
    def search(self, query, num=5):
        r = http_request("GET", "https://api.search.brave.com/res/v1/web/search",
                         headers={"X-Subscription-Token": self.s.brave_key, "Accept": "application/json"},
                         params={"q": query, "count": num, "country": "IN"}, timeout=self.s.http_timeout)
        if r.status_code != 200:
            _raise_search_error("brave", r)
        return [{"title": o.get("title"), "url": o.get("url"), "snippet": o.get("description"),
                 "date": o.get("page_age")} for o in r.json().get("web", {}).get("results", [])]

def search_providers(settings):
    return [p for p in (Serper(settings), Tavily(settings), Brave(settings)) if p.available()]
