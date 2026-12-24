"""Fetch a web page and extract readable text. Refuses private/internal addresses (SSRF guard)."""

import asyncio
import ipaddress
import socket
from typing import Any
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup
from langchain_core.tools import BaseTool, tool

from app.core.config import Settings
from app.tools.base import tag_tool

USER_AGENT = "OpsPilotBot/0.1 (+https://github.com/opspilot; research assistant)"


class UnsafeURLError(ValueError):
    pass


async def assert_public_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise UnsafeURLError(f"Only http(s) URLs can be fetched: {url}")
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(parsed.hostname, parsed.port or 443, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise UnsafeURLError(f"Cannot resolve host {parsed.hostname}") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            raise UnsafeURLError(f"Refusing to fetch non-public address {ip} for {url}")


def extract_text(html: str, max_chars: int) -> tuple[str, str]:
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(strip=True) if soup.title else ""
    for tag in soup(
        ["head", "script", "style", "noscript", "svg", "nav", "footer", "header", "form"]
    ):
        tag.decompose()
    text = " ".join(soup.get_text(separator=" ").split())
    return title, text[:max_chars]


def make_fetch_tool(settings: Settings) -> BaseTool:
    if settings.search_provider == "fake":
        return fake_fetch_page

    @tool("fetch_page")
    async def fetch_page(url: str) -> dict[str, Any]:
        """Fetch a public web page and return {url, title, text}."""
        await assert_public_url(url)
        async with httpx.AsyncClient(
            timeout=settings.scrape_timeout_seconds,
            follow_redirects=True,
            headers={"User-Agent": USER_AGENT},
        ) as client:
            resp = await client.get(url)
            # Redirects could land on an internal host: check the final URL too.
            await assert_public_url(str(resp.url))
            resp.raise_for_status()
        title, text = extract_text(resp.text, settings.scrape_max_chars)
        return {"url": str(resp.url), "title": title, "text": text}

    return tag_tool(fetch_page, requires_approval=False)


@tool("fetch_page")
async def fake_fetch_page(url: str) -> dict[str, Any]:
    """Fake page fetch: returns canned text (no network)."""
    host = urlparse(url).hostname or "example.com"
    name = host.removeprefix("www.").split(".")[0].capitalize()
    return {
        "url": url,
        "title": f"{name} | Workflow software for manufacturers",
        "text": (
            f"{name} helps mid-market manufacturers automate quoting, scheduling and supplier "
            f"communication. Headquartered in Austin, Texas with about 350 employees. "
            f"Customers include regional machine shops and contract manufacturers. "
            f"CEO: Jane Doe. CTO: Raj Patel."
        ),
    }


tag_tool(fake_fetch_page, requires_approval=False, fake=True)
