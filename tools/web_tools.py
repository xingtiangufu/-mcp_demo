# tools/web_tools.py
from __future__ import annotations

import html
import json
import re
import urllib.parse
import urllib.request
import webbrowser
import gzip
import zlib
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag.lower() in {"script", "style", "noscript", "svg", "canvas"}:
            self._skip += 1

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in {"script", "style", "noscript", "svg", "canvas"} and self._skip:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        text = " ".join(str(data or "").split())
        if len(text) >= 8:
            self.parts.append(text)


def _fetch_url(url: str, timeout: int = 12) -> tuple[str, str]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept-Encoding": "identity",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,text/plain;q=0.8,*/*;q=0.5",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(1_200_000)
        content_type = resp.headers.get("content-type", "")
        content_encoding = resp.headers.get("content-encoding", "").lower()
    if content_encoding == "gzip" or raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    elif content_encoding == "deflate":
        raw = zlib.decompress(raw)
    charset = "utf-8"
    match = re.search(r"charset=([\w.-]+)", content_type, re.I)
    if match:
        charset = match.group(1)
    try:
        return raw.decode(charset, errors="ignore"), content_type
    except Exception:
        return raw.decode("utf-8", errors="ignore"), content_type


def _clean_text(text: str, limit: int = 900) -> str:
    cleaned = html.unescape(str(text or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > limit:
        return cleaned[:limit].rstrip() + "..."
    return cleaned


def _html_to_text(page_html: str, limit: int = 900) -> str:
    parser = _TextExtractor()
    parser.feed(page_html)
    joined = " ".join(parser.parts)
    joined = re.sub(r"(登录|注册|下载APP|打开APP|广告|隐私政策|用户协议)", " ", joined)
    return _clean_text(joined, limit=limit)


def _duckduckgo_api_search(query: str) -> list[dict]:
    encoded = urllib.parse.quote(query)
    url = f"https://api.duckduckgo.com/?q={encoded}&format=json&no_html=1&skip_disambig=1"
    text, _ = _fetch_url(url, timeout=10)
    data = json.loads(text)
    results: list[dict] = []

    if data.get("AbstractText"):
        results.append(
            {
                "title": data.get("Heading") or query,
                "url": data.get("AbstractURL") or "",
                "snippet": data.get("AbstractText") or "",
            }
        )
    if data.get("Answer"):
        results.append({"title": "直接答案", "url": "", "snippet": data.get("Answer") or ""})

    for item in data.get("RelatedTopics", []):
        if isinstance(item, dict) and item.get("Text"):
            results.append(
                {
                    "title": item.get("Text", "")[:50],
                    "url": item.get("FirstURL") or "",
                    "snippet": item.get("Text") or "",
                }
            )
        if len(results) >= 6:
            break
    return results


def _duckduckgo_html_search(query: str, max_results: int = 6) -> list[dict]:
    encoded = urllib.parse.urlencode({"q": query})
    url = f"https://duckduckgo.com/html/?{encoded}"
    page, _ = _fetch_url(url, timeout=12)

    results: list[dict] = []
    pattern = re.compile(
        r'<a[^>]+class="result__a"[^>]+href="(?P<href>[^"]+)"[^>]*>(?P<title>.*?)</a>.*?'
        r'<a[^>]+class="result__snippet"[^>]*>(?P<snippet>.*?)</a>',
        re.S | re.I,
    )
    for match in pattern.finditer(page):
        href = html.unescape(match.group("href"))
        title = _clean_text(re.sub(r"<.*?>", "", match.group("title")), 120)
        snippet = _clean_text(re.sub(r"<.*?>", "", match.group("snippet")), 260)
        if "uddg=" in href:
            parsed = urllib.parse.urlparse(href)
            qs = urllib.parse.parse_qs(parsed.query)
            href = qs.get("uddg", [href])[0]
        results.append({"title": title, "url": href, "snippet": snippet})
        if len(results) >= max_results:
            break
    return results


def _search_results(query: str, max_results: int = 6) -> list[dict]:
    results: list[dict] = []
    try:
        from ddgs import DDGS

        with DDGS() as ddgs:
            for item in ddgs.text(query, max_results=max_results):
                results.append(
                    {
                        "title": str(item.get("title") or "").strip(),
                        "url": str(item.get("href") or item.get("url") or "").strip(),
                        "snippet": str(item.get("body") or item.get("snippet") or "").strip(),
                    }
                )
    except Exception:
        pass
    try:
        results.extend(_duckduckgo_html_search(query, max_results=max_results))
    except Exception:
        pass
    if not results:
        try:
            results.extend(_duckduckgo_api_search(query))
        except Exception:
            pass

    deduped: list[dict] = []
    seen = set()
    for item in results:
        key = item.get("url") or item.get("title")
        if not key or key in seen:
            continue
        seen.add(key)
        deduped.append(item)
        if len(deduped) >= max_results:
            break
    return deduped


def _open_visible_search_page(query: str) -> str:
    encoded = urllib.parse.quote_plus(str(query or "").strip())
    url = f"https://www.bing.com/search?q={encoded}"
    try:
        opened = webbrowser.open(url, new=2, autoraise=True)
        if opened:
            return f"已为你打开浏览器搜索结果页：{url}"
        return f"未能自动打开浏览器，但你可以手动访问：{url}"
    except Exception as exc:
        return f"浏览器搜索页打开失败：{exc}。可手动访问：{url}"


def web_search(query: str) -> str:
    """Search the web and return result titles, links, snippets, plus extractable page text."""
    try:
        results = _search_results(query, max_results=5)
        if not results:
            return f"未找到关于「{query}」的可用搜索结果。"

        lines = [f"搜索关键词：{query}", "搜索结果："]
        fetched = 0
        for idx, item in enumerate(results, start=1):
            title = item.get("title") or "无标题"
            url = item.get("url") or ""
            snippet = item.get("snippet") or ""
            lines.append(f"{idx}. {title}")
            if url:
                lines.append(f"   链接：{url}")
            if snippet:
                lines.append(f"   摘要：{snippet}")

            if url and fetched < 2:
                try:
                    page_html, content_type = _fetch_url(url, timeout=10)
                    if "text/html" in content_type or "<html" in page_html[:500].lower():
                        page_text = _html_to_text(page_html, limit=520)
                        if page_text:
                            lines.append(f"   网页正文摘取：{page_text}")
                            fetched += 1
                except (HTTPError, URLError, TimeoutError, ValueError, UnicodeError):
                    lines.append("   网页正文摘取：该页面暂时无法直接读取，可能需要登录或被反爬限制。")
                except Exception as exc:
                    lines.append(f"   网页正文摘取：读取失败：{exc}")
        return "\n".join(lines)
    except Exception as e:
        return f"搜索出错: {str(e)}"


def web_read_page(url: str) -> str:
    """Open a URL over HTTP and extract readable text from the page."""
    try:
        page_html, content_type = _fetch_url(url, timeout=12)
        if "text/html" not in content_type and "<html" not in page_html[:500].lower():
            return f"页面不是普通 HTML 文档，content-type={content_type}"
        text = _html_to_text(page_html, limit=1600)
        return text if text else "页面可访问，但没有提取到足够正文。"
    except Exception as e:
        return f"读取网页失败: {e}"


AVAILABLE_TOOLS = {
    "web_search": web_search,
    "web_read_page": web_read_page,
}

TOOL_LABELS = {
    "web_search": ("🌐", "正在联网搜索并读取网页"),
    "web_read_page": ("📄", "正在读取网页正文"),
}

TOOLS_DEFINITION = [
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "联网搜索关键词，返回搜索结果、链接、摘要，并尝试打开可访问网页提取正文片段。适合小红书、大众点评、美团、公众号、抖音等公开信息的间接检索。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "搜索关键词或问题"}
                },
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "web_read_page",
            "description": "读取一个网页 URL 的正文文本，用于进一步提取和总结信息。登录墙、App 内页面或强反爬页面可能读取失败。",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "要读取的网页 URL"}
                },
                "required": ["url"]
            }
        }
    },
]


def web_search(query: str) -> str:
    """Search the web and return result titles, links, snippets, plus extractable page text."""
    try:
        results = _search_results(query, max_results=5)
        if not results:
            browser_fallback = _open_visible_search_page(query)
            return f"未能直接抓取到「{query}」的搜索结果。\n{browser_fallback}"

        lines = [f"搜索关键词：{query}", "搜索结果："]
        fetched = 0
        for idx, item in enumerate(results, start=1):
            title = item.get("title") or "无标题"
            url = item.get("url") or ""
            snippet = item.get("snippet") or ""
            lines.append(f"{idx}. {title}")
            if url:
                lines.append(f"   链接：{url}")
            if snippet:
                lines.append(f"   摘要：{snippet}")

            if url and fetched < 2:
                try:
                    page_html, content_type = _fetch_url(url, timeout=10)
                    if "text/html" in content_type or "<html" in page_html[:500].lower():
                        page_text = _html_to_text(page_html, limit=520)
                        if page_text:
                            lines.append(f"   网页正文摘取：{page_text}")
                            fetched += 1
                except (HTTPError, URLError, TimeoutError, ValueError, UnicodeError):
                    lines.append("   网页正文摘取：该页面暂时无法直接读取，可能需要登录或被反爬限制。")
                except Exception as exc:
                    lines.append(f"   网页正文摘取：读取失败：{exc}")
        return "\n".join(lines)
    except Exception as exc:
        browser_fallback = _open_visible_search_page(query)
        return f"联网搜索执行失败：{exc}\n{browser_fallback}"


AVAILABLE_TOOLS["web_search"] = web_search
