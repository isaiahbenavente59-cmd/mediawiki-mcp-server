import os
import io
import re
from urllib.parse import urlparse, urlunparse, urlencode
from curl_cffi import requests as cffi_requests
from bs4 import BeautifulSoup
from PIL import Image as PILImage
from ddgs import DDGS
from mcp.server.fastmcp import FastMCP, Image
from mcp.server.transport_security import TransportSecuritySettings

mcp = FastMCP(
    "OmniLore",
    host="0.0.0.0",
    port=int(os.environ.get("PORT", 10000)),
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)

UA = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    )
}
API_UA = {"User-Agent": "OmniLoreMCP/5.0"}
SKIP_EXTS = (".svg", ".ogg", ".oga", ".ogv", ".mp3", ".mp4", ".wav", ".webm", ".pdf")


def _get(url, params=None, headers=None, timeout=20, impersonate="chrome"):
    h = dict(UA)
    if headers:
        h.update(headers)
    kwargs = {
        "params": params,
        "headers": h,
        "timeout": timeout,
        "allow_redirects": True,
    }
    if impersonate:
        kwargs["impersonate"] = impersonate
    return cffi_requests.get(url, **kwargs)


def _clean_wiki(wiki: str) -> str:
    w = wiki.strip().lower()
    w = re.sub(r"^https?://", "", w)
    w = w.split("/")[0]
    w = re.sub(r"\.fandom\.com$", "", w)
    return w


def _safe_json(resp, context: str) -> dict:
    try:
        return resp.json()
    except Exception:
        return {
            "error": f"{context} returned non-JSON (HTTP {resp.status_code})",
            "snippet": resp.text[:300],
        }


def _to_mcp_image(raw_bytes: bytes, max_dim: int = 1024) -> Image:
    img = PILImage.open(io.BytesIO(raw_bytes))
    if img.mode in ("RGBA", "P", "LA"):
        bg = PILImage.new("RGB", img.size, (255, 255, 255))
        if img.mode == "P":
            img = img.convert("RGBA")
        bg.paste(img, mask=img.split()[-1] if "A" in img.mode else None)
        img = bg
    elif img.mode != "RGB":
        img = img.convert("RGB")
    img.thumbnail((max_dim, max_dim))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return Image(data=buf.getvalue(), format="jpeg")


def _download_image(
    url: str,
    headers=None,
    max_dim: int = 1024,
    impersonate="chrome",
    timeout: int = 20,
):
    if not url or url.lower().split("?")[0].endswith(SKIP_EXTS):
        return None
    try:
        resp = _get(url, headers=headers, timeout=timeout, impersonate=impersonate)
        ctype = resp.headers.get("Content-Type", "").lower()
        if resp.status_code == 200 and "text/html" not in ctype and resp.content:
            return _to_mcp_image(resp.content, max_dim=max_dim)
    except Exception:
        pass
    return None


@mcp.tool()
def search_wiki(wiki: str, query: str, limit: int = 10) -> dict:
    """Search any Fandom wiki subdomain (e.g. 'sonic', 'dragonball', 'marvel') for pages."""
    sub = _clean_wiki(wiki)
    url = f"https://{sub}.fandom.com/api.php"
    resp = _get(
        url,
        params={
            "action": "query",
            "list": "search",
            "srsearch": query,
            "srlimit": limit,
            "format": "json",
        },
    )
    return _safe_json(resp, f"{sub}.fandom.com")


@mcp.tool()
def get_article(wiki: str, title: str) -> dict:
    """Fetch full wikitext content (infoboxes, dialogue, trivia) of a Fandom wiki page."""
    sub = _clean_wiki(wiki)
    url = f"https://{sub}.fandom.com/api.php"
    resp = _get(
        url,
        params={
            "action": "query",
            "prop": "revisions",
            "rvprop": "content",
            "rvslots": "main",
            "titles": title,
            "redirects": 1,
            "format": "json",
        },
    )
    return _safe_json(resp, f"{sub}.fandom.com")


@mcp.tool()
def list_category_members(wiki: str, category: str, limit: int = 25) -> dict:
    """List pages inside a Fandom wiki category."""
    sub = _clean_wiki(wiki)
    cat = category if category.startswith("Category:") else f"Category:{category}"
    url = f"https://{sub}.fandom.com/api.php"
    resp = _get(
        url,
        params={
            "action": "query",
            "list": "categorymembers",
            "cmtitle": cat,
            "cmlimit": limit,
            "format": "json",
        },
    )
    return _safe_json(resp, f"{sub}.fandom.com")


@mcp.tool()
def search_any_mediawiki(base_url: str, query: str = "", title: str = "") -> dict:
    """Query non-Fandom MediaWiki sites (e.g. 'https://en.wikipedia.org', 'https://terraria.wiki.gg')."""
    base = base_url.strip().rstrip("/")
    if not base.startswith(("http://", "https://")):
        base = "https://" + base

    candidates = [base] if base.endswith("api.php") else [f"{base}/w/api.php", f"{base}/api.php"]

    if title:
        params = {
            "action": "query",
            "prop": "revisions",
            "rvprop": "content",
            "rvslots": "main",
            "titles": title,
            "redirects": 1,
            "format": "json",
        }
    else:
        params = {
            "action": "query",
            "list": "search",
            "srsearch": query,
            "srlimit": 10,
            "format": "json",
        }

    last_err = None
    for api in candidates:
        try:
            resp = _get(api, params=params, headers=API_UA)
            if resp.status_code == 200 and resp.text.strip().startswith("{"):
                return resp.json()
            last_err = f"{api} returned HTTP {resp.status_code}"
        except Exception as e:
            last_err = str(e)
    return {"error": f"Could not reach MediaWiki API at {base_url}: {last_err}"}


@mcp.tool()
def fetch_stealth_page(url: str) -> str:
    """Bypass anti-bot protections using Chrome TLS impersonation, Reddit JSON API, and Wayback fallback."""
    target = url.strip()
    if "reddit.com" in target:
        parsed = urlparse(target)
        path = parsed.path.rstrip("/")
        if not path.endswith(".json"):
            path += ".json"
        r_url = urlunparse(("https", "www.reddit.com", path, "", "", ""))
        try:
            r = _get(r_url, headers=API_UA, impersonate=None)
            if r.status_code == 200 and r.text.strip().startswith(("{", "[")):
                return r.text[:25000]
        except Exception:
            pass

    try:
        r = _get(target)
        if r.status_code == 200 and len(r.text) > 300 and "Just a moment..." not in r.text:
            soup = BeautifulSoup(r.text, "html.parser")
            for tag in soup(["script", "style", "nav", "footer", "header", "aside"]):
                tag.decompose()
            text = "\n".join(line.strip() for line in soup.get_text("\n").splitlines() if line.strip())
            if len(text) > 250:
                return text[:25000]
    except Exception:
        pass

    try:
        wb = _get(
            "https://archive.org/wayback/available",
            params={"url": target},
            headers=API_UA,
            impersonate=None,
            timeout=15,
        )
        if wb.status_code == 200 and wb.text.strip().startswith("{"):
            snap = wb.json().get("archived_snapshots", {}).get("closest", {}).get("url")
            if snap:
                soup = BeautifulSoup(_get(snap).text, "html.parser")
                for tag in soup(["script", "style", "nav", "footer", "header"]):
                    tag.decompose()
                body = "\n".join(line.strip() for line in soup.get_text("\n").splitlines() if line.strip())
                return f"[Wayback: {snap}]\n" + body[:24000]
    except Exception:
        pass

    return f"Target site blocked datacenter IP and no Wayback snapshot is cached for {target}."


@mcp.tool()
def fetch_wiki_images(wiki: str, query: str, index: int = 0) -> list:
    """Search a Fandom wiki for official character renders, covers, or panels and return the image visually."""
    sub = _clean_wiki(wiki)
    url = f"https://{sub}.fandom.com/api.php"
    resp = _get(
        url,
        params={
            "action": "query",
            "generator": "search",
            "gsrsearch": f"File:{query}",
            "gsrnamespace": 6,
            "gsrlimit": 10,
            "prop": "imageinfo",
            "iiprop": "url",
            "format": "json",
        },
    )
    data = _safe_json(resp, f"{sub}.fandom.com")
    if "error" in data:
        return [data["error"]]

    urls = []
    for p in data.get("query", {}).get("pages", {}).values():
        first_ii = next(iter(p.get("imageinfo", [])), {})
        raw_u = first_ii.get("url", "")
        if raw_u:
            clean_u, _, _ = raw_u.partition("/revision/")
            if not clean_u.lower().endswith(SKIP_EXTS):
                urls.append(clean_u)

    if not urls:
        return [f"No raster wiki images found for '{query}' on {sub}.fandom.com"]

    start = min(max(0, index), len(urls) - 1)
    ordered = urls[start:] + urls[:start]
    for pick in ordered:
        img = _download_image(
            pick,
            headers={"Referer": f"https://{sub}.fandom.com/", "Accept": "image/*,*/*"},
        )
        if img:
            return [
                f"Found {len(urls)} wiki images on {sub}.fandom.com. Showing: {pick}\nAll URLs: " + ", ".join(urls),
                img,
            ]

    return ["Wiki blocked image download. URLs: " + ", ".join(urls)]


@mcp.tool()
def search_reference_images(query: str, index: int = 0) -> list:
    """Search AniList (both name orders + series media) and Safebooru for anime/manga character art & panels."""
    urls = []
    parts = query.strip().split()
    variants = [query.strip()]
    if len(parts) == 2:
        variants.append(f"{parts[1]} {parts[0]}")

    for qv in variants:
        try:
            gql = {
                "query": "query($s:String){Page(perPage:5){characters(search:$s){image{large}} media(search:$s){coverImage{extraLarge}}}}",
                "variables": {"s": qv},
            }
            al = cffi_requests.post("https://graphql.anilist.co", json=gql, headers=API_UA, timeout=15)
            if al.status_code == 200:
                pg = al.json().get("data", {}).get("Page", {})
                for c in pg.get("characters", []):
                    u = c.get("image", {}).get("large")
                    if u and u not in urls:
                        urls.append(u)
                for m in pg.get("media", []):
                    u = m.get("coverImage", {}).get("extraLarge")
                    if u and u not in urls:
                        urls.append(u)
        except Exception:
            pass

    for qv in variants:
        try:
            tag = qv.lower().replace(" ", "_")
            sb = _get(
                "https://safebooru.org/index.php",
                params={"page": "dapi", "s": "post", "q": "index", "json": 1, "limit": 6, "tags": tag},
                headers=API_UA,
                impersonate=None,
                timeout=15,
            )
            if sb.status_code == 200 and sb.text.strip().startswith("["):
                for post in sb.json():
                    u = post.get("sample_url") or post.get("file_url")
                    if not u and post.get("directory") and post.get("image"):
                        u = f"https://safebooru.org/images/{post['directory']}/{post['image']}"
                    if u:
                        full_u = u if u.startswith("http") else "https:" + u
                        if full_u not in urls and not full_u.lower().endswith(SKIP_EXTS):
                            urls.append(full_u)
        except Exception:
            pass

    if not urls:
        return [f"No reference images matched '{query}'. Try searching the series title or use fetch_wiki_images."]

    start = min(max(0, index), len(urls) - 1)
    ordered = urls[start:] + urls[:start]
    for pick in ordered:
        img = _download_image(pick, headers=API_UA)
        if img:
            return [
                f"Showing reference for '{query}': {pick}\nAll URLs: " + ", ".join(urls[:6]),
                img,
            ]

    return [f"Found URLs for '{query}' but image download failed. URLs: " + ", ".join(urls[:6])]


@mcp.tool()
def fetch_manga_chapter_pages(
    title: str,
    chapter: str,
    page_start: int = 1,
    count: int = 3,
    language: str = "en",
) -> list:
    """Read consecutive manga pages directly from a specific chapter via MangaDex so you can inspect panels, dialogue, and character dynamics first-hand. Paginate with page_start (max 4 pages per call)."""
    clean_ch = re.sub(r"^(ch(?:apter)?\.?\s*|#)", "", str(chapter).strip(), flags=re.I)
    if clean_ch.isdigit():
        clean_ch = str(int(clean_ch))
    lang = language.strip().lower() or "en"
    num = min(max(1, count), 4)

    manga_qs = urlencode([
        ("title", title.strip()),
        ("limit", "5"),
        ("order[relevance]", "desc"),
        ("contentRating[]", "safe"),
        ("contentRating[]", "suggestive"),
        ("contentRating[]", "erotica"),
    ])
    m_resp = _get(f"https://api.mangadex.org/manga?{manga_qs}", headers=API_UA, impersonate=None, timeout=15)
    m_data = _safe_json(m_resp, "MangaDex /manga")
    candidates = m_data.get("data", [])
    if not candidates:
        return [f"No manga found on MangaDex for '{title}'. Try find_comic_panels instead."]

    chosen_manga_title = title
    chosen_chap = None
    saw_external = False

    for m in candidates:
        m_id = m.get("id")
        titles = m.get("attributes", {}).get("title", {})
        m_title = titles.get("en") or next(iter(titles.values()), title)
        ch_qs = urlencode([
            ("manga", m_id),
            ("chapter", clean_ch),
            ("translatedLanguage[]", lang),
            ("limit", "20"),
            ("order[readableAt]", "desc"),
            ("contentRating[]", "safe"),
            ("contentRating[]", "suggestive"),
            ("contentRating[]", "erotica"),
        ])
        c_resp = _get(f"https://api.mangadex.org/chapter?{ch_qs}", headers=API_UA, impersonate=None, timeout=15)
        c_data = _safe_json(c_resp, "MangaDex /chapter")
        for ch in c_data.get("data", []):
            attrs = ch.get("attributes", {})
            if attrs.get("externalUrl"):
                saw_external = True
                continue
            if attrs.get("pages", 0) > 0:
                chosen_manga_title = m_title
                chosen_chap = ch
                break
        if chosen_chap:
            break

    if not chosen_chap:
        reason = "only external publisher links exist" if saw_external else "chapter is not hosted on MangaDex"
        return [
            f"Could not load '{title}' Ch. {clean_ch} ({lang}) from MangaDex ({reason}). "
            f"Use find_comic_panels with a query like '{title} chapter {clean_ch} manga panel' instead."
        ]

    chap_id = chosen_chap["id"]
    chap_title = chosen_chap.get("attributes", {}).get("title") or ""
    ah_resp = _get(f"https://api.mangadex.org/at-home/server/{chap_id}", headers=API_UA, impersonate=None, timeout=15)
    ah_data = _safe_json(ah_resp, "MangaDex /at-home")
    base_url = ah_data.get("baseUrl", "").rstrip("/")
    ch_obj = ah_data.get("chapter", {})
    ch_hash = ch_obj.get("hash", "")
    files = ch_obj.get("dataSaver") or ch_obj.get("data") or []
    quality_path = "data-saver" if ch_obj.get("dataSaver") else "data"

    if not base_url or not ch_hash or not files:
        return [f"MangaDex returned no page files for '{chosen_manga_title}' Ch. {clean_ch}. Try find_comic_panels."]

    total = len(files)
    start_idx = min(max(0, page_start - 1), total - 1)
    end_idx = min(start_idx + num, total)

    images = []
    loaded_nums = []
    for i in range(start_idx, end_idx):
        page_url = f"{base_url}/{quality_path}/{ch_hash}/{files[i]}"
        img = _download_image(page_url, headers=API_UA, max_dim=1400, impersonate=None, timeout=20)
        if img:
            images.append(img)
            loaded_nums.append(str(i + 1))

    if not images:
        return [f"Failed to download pages from MangaDex@Home for '{chosen_manga_title}' Ch. {clean_ch}. Retry or use find_comic_panels."]

    title_suffix = f" - {chap_title}" if chap_title else ""
    next_hint = (
        f" Call again with page_start={end_idx + 1} for the next pages."
        if end_idx < total
        else " (End of chapter.)"
    )
    header = (
        f"{chosen_manga_title} Ch. {clean_ch}{title_suffix} | "
        f"Showing page(s) {', '.join(loaded_nums)} of {total}.{next_hint}"
    )
    return [header, *images]


@mcp.tool()
def find_comic_panels(query: str, index: int = 0, count: int = 2) -> list:
    """Search the web for specific manga or Western comic book panels/pages (e.g. 'Invincible #12 Omni-Man panel', 'Chainsaw Man chapter 81 manga page', 'Sonic IDW issue 50 panel') and return them visually."""
    num = min(max(1, count), 3)
    try:
        raw_results = DDGS(timeout=15).images(
            query.strip(),
            safesearch="moderate",
            max_results=15,
        ) or []
    except Exception as e:
        return [f"Panel search failed for '{query}': {e}"]

    if not raw_results:
        return [f"No comic/manga panels found for '{query}'. Try adding the issue/chapter number, character name, or 'comic page'/'manga panel'."]

    start = min(max(0, index), len(raw_results) - 1)
    shown_meta = []
    images = []
    next_idx = start

    for idx in range(start, len(raw_results)):
        next_idx = idx + 1
        item = raw_results[idx]
        img = _download_image(item.get("image", ""), max_dim=1400, timeout=15)
        used_url = item.get("image", "")
        if not img and item.get("thumbnail"):
            img = _download_image(item["thumbnail"], max_dim=1400, timeout=15)
            used_url = item["thumbnail"]
        if img:
            images.append(img)
            shown_meta.append(
                f"[{idx}] {item.get('title', 'Untitled')} | source: {item.get('url', used_url)}"
            )
            if len(images) >= num:
                break

    if not images:
        urls = [r.get("image", "") for r in raw_results[:6] if r.get("image")]
        return [f"Found panel matches for '{query}' but image downloads were blocked. URLs: " + ", ".join(urls)]

    remaining = len(raw_results) - next_idx
    nav_hint = f" Call again with index={next_idx} to browse more ({remaining} left)." if remaining > 0 else ""
    header = f"Panel matches for '{query}' (showing {len(images)}):{nav_hint}\n" + "\n".join(shown_meta)
    return [header, *images]


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
