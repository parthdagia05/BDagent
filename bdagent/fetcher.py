"""Polite page fetcher: robots.txt respected, timeouts, size cap, blocked-domain list, HTML->text."""
from __future__ import annotations
import re, urllib.robotparser, threading
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse
import httpx
from bs4 import BeautifulSoup
from .normalize import domain_of, may_fetch

_robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
_lock = threading.Lock()
MAX_BYTES = 1_500_000

@dataclass
class Page:
    url: str
    status: int
    text: str
    title: str
    links: list
    last_modified: str | None
    ok: bool = True
    error: str | None = None

def allowed(url: str, ua: str) -> bool:
    d = domain_of(url)
    if not may_fetch(d):
        return False
    host = f"{urlparse(url).scheme}://{urlparse(url).netloc}"
    with _lock:
        rp = _robots.get(host, "unset")
    if rp == "unset":
        rp = urllib.robotparser.RobotFileParser()
        try:
            r = httpx.get(host + "/robots.txt", timeout=8, follow_redirects=True, headers={"User-Agent": ua})
            if r.status_code == 200:
                rp.parse(r.text.splitlines())
            else:
                rp = None            # no robots.txt => allowed
        except httpx.HTTPError:
            rp = None
        with _lock:
            _robots[host] = rp
    return True if rp is None else rp.can_fetch(ua, url)

def fetch(url: str, ua: str, timeout: float = 15) -> Page:
    if not url.startswith("http"):
        url = "https://" + url
    if not allowed(url, ua):
        return Page(url, 0, "", "", [], None, ok=False, error="blocked by robots.txt or policy")
    try:
        with httpx.stream("GET", url, timeout=timeout, follow_redirects=True, headers={"User-Agent": ua}) as r:
            buf = b""
            for chunk in r.iter_bytes():
                buf += chunk
                if len(buf) > MAX_BYTES:
                    break
            ctype = r.headers.get("content-type", "")
            if r.status_code >= 400 or "html" not in ctype.lower():
                return Page(str(r.url), r.status_code, "", "", [], None, ok=False, error=f"HTTP {r.status_code} {ctype[:30]}")
            html = buf.decode(r.encoding or "utf-8", errors="replace")
            lm = r.headers.get("last-modified")
            final = str(r.url)
    except httpx.HTTPError as e:
        return Page(url, 0, "", "", [], None, ok=False, error=type(e).__name__)
    soup = BeautifulSoup(html, "html.parser")
    links = [(a.get_text(" ", strip=True), urljoin(final, a["href"])) for a in soup.find_all("a", href=True)]
    for t in soup(["script", "style", "noscript"]):
        t.decompose()
    text = re.sub(r"[ \t\r\f\v]+", " ", soup.get_text("\n", strip=True))
    text = re.sub(r"\n{2,}", "\n", text)
    title = (soup.title.string or "").strip() if soup.title and soup.title.string else ""
    return Page(final, 200, text[:60000], title, links, lm)
