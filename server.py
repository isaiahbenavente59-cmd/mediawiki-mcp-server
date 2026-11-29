import os
import io
import re
import json
import html
from difflib import SequenceMatcher
from urllib.parse import urlparse, urlunparse, urlencode, urljoin, unquote, quote
from curl_cffi import requests as cffi_requests
from bs4 import BeautifulSoup
from PIL import Image as PILImage
from ddgs import DDGS
from mcp.server.fastmcp import FastMCP, Image
from mcp.server.transport_security import TransportSecuritySettings

try:
    import pillow_avif  # noqa: F401
except Exception:
    pass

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
MOBILE_UA = {
    "User-Agent": (
        "Mozilla/5.0 (Linux; Android 14; Pixel 8) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Mobile Safari/537.36"
    )
}
API_UA = {"User-Agent": "OmniLoreMCP/5.0"}
SKIP_EXTS = (".svg", ".ogg", ".oga", ".ogv", ".mp3", ".mp4", ".wav", ".webm", ".pdf")

BLOCKED_PANEL_HOSTS = (
    "ytimg.com", "youtube.com", "youtu.be", "tiktok.com", "imdb.com",
    "rottentomatoes.com", "themoviedb.org", "letterboxd.com", "paramount",
    "amazon.", "ebay.", "walmart.", "target.", "aliexpress.", "etsy.",
    "redbubble.", "shutterstock.", "gettyimages.", "alamy.", "istockphoto.",
    "teacherspayteachers.", "worksheet", "pinterest.com/pin/create",
)
PREFERRED_PANEL_HOSTS = (
    "wikia.nocookie.net", "fandom.com", "batcave.biz", "comix.to",
    "readcomiconline", "readallcomics", "grabber.zone", "comicvine",
    "redd.it", "reddit.com", "previewsworld.com", "leagueofcomicgeeks",
    "idwpublishing", "imagecomics", "mangadex", "viz.com", "comick",
    "cbrimages",
)
NOISE_WORDS = (
    "movie", "trailer", "paramount", "live-action", "live action",
    "box office", "blu-ray", "gameplay", "walkthrough", "cosplay",
    "plush", "action figure", "funko", "soundtrack", "wallpaper",
    "worksheet", "lined paper", "notebook", "printable", "coloring page",
)
WIKI_CHROME_WORDS = (
    "site-logo", "wiki-wordmark", "favicon", "stub", "spoiler",
    "disambig", "icon", "badge", "button", "arrow", "discord",
    "twitter", "youtube", "navbox", "flag_of",
)
PAGE_IMG_JUNK = (
    "logo", "avatar", "favicon", "icon", "gravatar", "doubleclick",
    "googlesyndication", "adservice", "spinner", "loader", "loading",
    "placeholder", "emoji", "1x1", "pixel", "spacer", "banner",
    "button", "badge", "widget", "patreon", "ko-fi", "discord",
    "/uploads/posts/", "/thumbs/", "/poster", "share-image", "og-image",
)
STOP_WORDS = {
    "the", "a", "an", "of", "and", "or", "in", "on", "at", "to", "for",
    "with", "vs", "versus", "comic", "comics", "manga", "panel", "panels",
    "page", "pages", "issue", "chapter", "ch", "vol", "volume", "art",
    "scene", "fight", "book", "part", "read", "online", "free",
}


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


def _norm_title(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _core_tokens(query: str) -> list[str]:
    tokens = []
    for tok in re.findall(r"[a-z0-9]+", query.lower()):
        if tok.isdigit() or (len(tok) >= 2 and tok not in STOP_WORDS):
            if tok not in tokens:
                tokens.append(tok)
    return tokens


def _token_in_text(tok: str, text: str) -> bool:
    if tok.isdigit():
        return bool(re.search(rf"(?<!\d){re.escape(tok)}(?!\d)", text))
    return tok in text


def _is_cf_blocked(resp) -> bool:
    if resp.status_code in (403, 503):
        return True
    snippet = resp.text[:4000]
    return (
        "Just a moment..." in snippet
        or "Sorry, you have been blocked" in snippet
        or "Attention Required! | Cloudflare" in snippet
        or "cf-browser-verification" in snippet
    )


def _safe_json(resp, context: str) -> dict:
    try:
        return resp.json()
    except Exception:
        return {
            "error": f"{context} returned non-JSON (HTTP {resp.status_code})",
            "snippet": resp.text[:300],
        }


def _to_mcp_image(
    raw_bytes: bytes,
    max_dim: int = 1024,
    min_dim: int = 0,
    reject_banners: bool = False,
):
    img = PILImage.open(io.BytesIO(raw_bytes))
    w, h = img.size
    if min_dim and (w < min_dim or h < min_dim):
        return None
    if reject_banners and h > 0 and (w / h) > 3.2:
        return None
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
    min_dim: int = 0,
    reject_banners: bool = False,
    impersonate="chrome",
    timeout: int = 20,
):
    if not url or url.lower().split("?")[0].endswith(SKIP_EXTS):
        return None
    try:
        resp = _get(url, headers=headers, timeout=timeout, impersonate=impersonate)
        ctype = resp.headers.get("Content-Type", "").lower()
        if resp.status_code == 200 and "text/html" not in ctype and resp.content:
            return _to_mcp_image(
                resp.content,
                max_dim=max_dim,
                min_dim=min_dim,
                reject_banners=reject_banners,
            )
    except Exception:
        pass
    return None


def _extract_batcave_data(page_html: str) -> dict:
    m = re.search(r"window\.__DATA__\s*=\s*", page_html)
    if not m:
        return {}
    try:
        obj, _ = json.JSONDecoder().raw_decode(page_html, m.end())
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def _extract_script_image_urls(page_html: str, base_url: str) -> list[str]:
    urls = []
    seen = set()

    # 1. BatCave / DLE window.__DATA__ images array
    data_obj = _extract_batcave_data(page_html)
    raw_list = data_obj.get("images") or data_obj.get("pages") or []
    if isinstance(raw_list, list):
        for entry in raw_list:
            u = entry.get("url") or entry.get("image") or entry.get("src") if isinstance(entry, dict) else str(entry)
            if u and not u.startswith("data:"):
                full_u = urljoin(base_url, u.replace("\\/", "/").strip())
                if full_u not in seen and not full_u.lower().split("?")[0].endswith(SKIP_EXTS):
                    seen.add(full_u)
                    urls.append(full_u)
    if urls:
        return urls

    # 2. Scan <script> blocks for embedded reader page arrays (Next.js __next_f, JS image arrays, etc.)
    soup = BeautifulSoup(page_html, "html.parser")
    img_re = re.compile(
        r"https?://[^\"'\s<>\\]+?\.(?:jpg|jpeg|png|webp|avif)(?:\?[^\"'\s<>\\]*)?",
        re.I,
    )
    for sc in soup.find_all("script"):
        text = sc.string or sc.get_text() or ""
        if not text or len(text) < 40:
            continue
        cleaned = (
            text.replace("\\/", "/")
            .replace("\\u0026", "&")
            .replace('\\"', '"')
        )
        for match in img_re.findall(cleaned):
            u = html.unescape(match)
            low = u.lower()
            if any(j in low for j in PAGE_IMG_JUNK):
                continue
            if u not in seen:
                seen.add(u)
                urls.append(u)
    return urls


def _score_manga_match(query: str, manga_obj: dict) -> tuple[float, str]:
    attrs = manga_obj.get("attributes", {})
    titles_dict = attrs.get("title", {})
    display = titles_dict.get("en") or next(iter(titles_dict.values()), "Unknown")
    all_titles = list(titles_dict.values())
    for alt in attrs.get("altTitles", []):
        all_titles.extend(alt.values())

    nq = _norm_title(query)
    best = 0.0
    for raw_t in all_titles:
        nt = _norm_title(str(raw_t))
        if not nt:
            continue
        if nq == nt:
            return 1.0, display
        score = SequenceMatcher(None, nq, nt).ratio()
        if len(nq) >= 5 and nt.startswith(nq + " "):
            score = max(score, 0.85)
        elif len(nq) >= 6 and f" {nq} " in f" {nt} " and (len(nq) / len(nt)) >= 0.45:
            score = max(score, 0.78)
        if score > best:
            best = score
    return best, display


def _score_panel_result(item: dict, query_lower: str, core_tokens: list[str]) -> int | None:
    img_url = (item.get("image") or "").lower()
    src_url = (item.get("url") or "").lower()
    title = (item.get("title") or "").lower()
    combined = f"{title} {src_url} {img_url}"

    if not img_url or img_url.split("?")[0].endswith(SKIP_EXTS):
        return None
    for host in BLOCKED_PANEL_HOSTS:
        if host in img_url or host in src_url:
            return None

    matches = sum(1 for tok in core_tokens if _token_in_text(tok, combined))
    min_needed = 1 if len(core_tokens) <= 2 else max(2, (len(core_tokens) + 1) // 2)
    if core_tokens and matches < min_needed:
        return None

    score = matches * 6

    for tok in core_tokens:
        if tok.isdigit() and _token_in_text(tok, combined):
            score += 4

    for host in PREFERRED_PANEL_HOSTS:
        if host in img_url or host in src_url:
            score += 6
            break

    for kw in ("panel", "comic", "issue", "manga", "chapter", "idw", "archie", "scan"):
        if kw in combined:
            score += 2

    for bad in NOISE_WORDS:
        if bad in combined and bad not in query_lower:
            score -= 8

    w = int(item.get("width") or 0)
    h = int(item.get("height") or 0)
    if w and h:
        if w < 280 or h < 280:
            return None
        aspect = w / h
        if aspect > 3.2:
            return None
        if 0.45 <= aspect <= 0.92:
            score += 3
        elif 0.92 < aspect <= 1.55:
            score += 2
        elif aspect >= 1.65:
            score -= 1 if any(k in combined for k in ("panel", "comic", "manga")) else 5

    return score if score > 0 else None


def _wiki_images_from_pages(sub: str, page_titles: list[str], tokens: list[str] | None = None) -> list[dict]:
    api = f"https://{sub}.fandom.com/api.php"
    expanded = []
    for t in page_titles:
        t = t.strip()
        if not t:
            continue
        if t not in expanded:
            expanded.append(t)
        if not t.lower().endswith("/gallery") and f"{t}/Gallery" not in expanded:
            expanded.append(f"{t}/Gallery")

    if not expanded:
        return []

    file_titles = []
    imgs_resp = _get(
        api,
        params={
            "action": "query",
            "titles": "|".join(expanded[:10]),
            "prop": "images",
            "imlimit": 50,
            "format": "json",
        },
    )
    imgs_data = _safe_json(imgs_resp, f"{sub}.fandom.com")
    for page in imgs_data.get("query", {}).get("pages", {}).values():
        for im in page.get("images", []):
            ft = im.get("title", "")
            low = ft.lower()
            if (
                ft
                and ft not in file_titles
                and not low.endswith(SKIP_EXTS)
                and not any(w in low for w in WIKI_CHROME_WORDS)
            ):
                file_titles.append(ft)

    if not file_titles:
        return []

    results = []
    seen_urls = set()
    for i in range(0, min(len(file_titles), 60), 30):
        chunk = file_titles[i : i + 30]
        info_resp = _get(
            api,
            params={
                "action": "query",
                "titles": "|".join(chunk),
                "prop": "imageinfo",
                "iiprop": "url|size",
                "format": "json",
            },
        )
        info_data = _safe_json(info_resp, f"{sub}.fandom.com")
        for p in info_data.get("query", {}).get("pages", {}).values():
            ii = next(iter(p.get("imageinfo", [])), {})
            raw_u = ii.get("url", "")
            w = int(ii.get("width") or 0)
            h = int(ii.get("height") or 0)
            if raw_u and (w >= 300 or w == 0) and (h >= 300 or h == 0):
                clean_u, _, _ = raw_u.partition("/revision/")
                if clean_u not in seen_urls and not clean_u.lower().endswith(SKIP_EXTS):
                    seen_urls.add(clean_u)
                    title_str = p.get("title", "Wiki Image")
                    results.append({
                        "title": title_str,
                        "image": clean_u,
                        "url": f"https://{sub}.fandom.com/wiki/{title_str.replace(' ', '_')}",
                        "referer": f"https://{sub}.fandom.com/",
                    })

    if tokens:
        results.sort(
            key=lambda r: sum(1 for tok in tokens if _token_in_text(tok, r["title"].lower())),
            reverse=True,
        )
    return results


def _wiki_panel_candidates(wiki: str, query: str, page_title: str = "") -> list[dict]:
    sub = _clean_wiki(wiki)
    tokens = _core_tokens(query)
    if page_title.strip():
        return _wiki_images_from_pages(sub, [page_title.strip()], tokens=tokens)

    api = f"https://{sub}.fandom.com/api.php"
    search_resp = _get(
        api,
        params={"action": "query", "list": "search", "srsearch": query, "srlimit": 8, "format": "json"},
    )
    search_data = _safe_json(search_resp, f"{sub}.fandom.com")
    hits = search_data.get("query", {}).get("search", [])

    q_low = query.lower()
    scored_pages = []
    for rank_idx, hit in enumerate(hits):
        t = hit.get("title", "")
        t_low = t.lower()
        sc = 0
        for tok in tokens:
            if _token_in_text(tok, t_low):
                sc += 6 if tok.isdigit() else 4
        if "idw" in q_low and "archie" in t_low:
            sc -= 10
        if "archie" in q_low and "idw" in t_low:
            sc -= 10
        if any(k in q_low for k in ("issue", "comic", "idw", "archie")) and "zone" in t_low and "zone" not in q_low:
            sc -= 6
        sc -= rank_idx * 0.2
        scored_pages.append((sc, t))

    scored_pages.sort(key=lambda x: x[0], reverse=True)
    chosen_pages = []
    if scored_pages:
        top_sc = scored_pages[0][0]
        for sc, t in scored_pages[:2]:
            if sc >= top_sc - 2:
                chosen_pages.append(t)

    results = _wiki_images_from_pages(sub, chosen_pages, tokens=tokens)
    seen_urls = {r["image"] for r in results}

    file_search = _get(
        api,
        params={
            "action": "query",
            "generator": "search",
            "gsrsearch": f"File:{query}",
            "gsrnamespace": 6,
            "gsrlimit": 12,
            "prop": "imageinfo",
            "iiprop": "url|size",
            "format": "json",
        },
    )
    fs_data = _safe_json(file_search, f"{sub}.fandom.com")
    for p in fs_data.get("query", {}).get("pages", {}).values():
        ii = next(iter(p.get("imageinfo", [])), {})
        raw_u = ii.get("url", "")
        w = int(ii.get("width") or 0)
        h = int(ii.get("height") or 0)
        title_str = p.get("title", "Wiki Image")
        t_low = title_str.lower()
        if "idw" in q_low and "archie" in t_low:
            continue
        if raw_u and (w >= 300 or w == 0) and (h >= 300 or h == 0):
            clean_u, _, _ = raw_u.partition("/revision/")
            if clean_u not in seen_urls and not clean_u.lower().endswith(SKIP_EXTS):
                seen_urls.add(clean_u)
                results.append({
                    "title": title_str,
                    "image": clean_u,
                    "url": f"https://{sub}.fandom.com/wiki/{title_str.replace(' ', '_')}",
                    "referer": f"https://{sub}.fandom.com/",
                })

    return results


def _best_srcset_url(srcset: str) -> str:
    best_u = ""
    best_w = -1
    for part in srcset.split(","):
        pieces = part.strip().split()
        if not pieces:
            continue
        u = pieces[0]
        w = 0
        if len(pieces) > 1 and pieces[1].endswith(("w", "x")):
            try:
                w = int(float(pieces[1][:-1]))
            except ValueError:
                w = 0
        if w >= best_w:
            best_w = w
            best_u = u
    return best_u


def _extract_html_image_urls(page_html: str, base_url: str) -> list[str]:
    soup = BeautifulSoup(page_html, "html.parser")
    for tag in soup(["script", "style", "iframe"]):
        tag.decompose()

    body_soup = BeautifulSoup(str(soup), "html.parser")
    for tag in body_soup(["nav", "footer", "header", "aside"]):
        tag.decompose()

    def collect(root):
        found = []
        seen = set()
        for img in root.find_all("img"):
            raw = ""
            for attr in (
                "data-src",
                "data-lazy-src",
                "data-original",
                "data-full-url",
                "data-url",
                "data-img",
                "src",
            ):
                val = (img.get(attr) or "").strip()
                if val and not val.startswith("data:"):
                    raw = val
                    break
            if not raw and img.get("srcset"):
                raw = _best_srcset_url(img["srcset"])
            if not raw or raw.startswith("data:"):
                continue

            full_u = urljoin(base_url, html.unescape(raw))
            low = full_u.lower()
            path_low = low.split("?")[0]
            if path_low.endswith(SKIP_EXTS) or path_low.endswith(".gif"):
                continue
            if any(j in low for j in PAGE_IMG_JUNK):
                continue

            try:
                aw = int(str(img.get("width", "0")).replace("px", "").strip() or 0)
                ah = int(str(img.get("height", "0")).replace("px", "").strip() or 0)
                if (aw and aw < 200) or (ah and ah < 200):
                    continue
            except ValueError:
                pass

            if full_u not in seen:
                seen.add(full_u)
                found.append(full_u)
        return found

    urls = collect(body_soup)
    if len(urls) < 2:
        urls = collect(soup)
    return urls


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
    """Bypass anti-bot protections using Chrome TLS impersonation, Reddit JSON API, and Wayback fallback to extract page TEXT."""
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
        if r.status_code == 200 and len(r.text) > 300 and not _is_cf_blocked(r):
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
    """Search AniList (both name orders + series media) and Safebooru for ANIME/MANGA character art & portraits. For Western comics or video game characters, prefer fetch_wiki_images."""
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
    count: int = 4,
    language: str = "en",
) -> list:
    """Read consecutive manga pages directly from a specific chapter via MangaDex so you can inspect panels, dialogue, and character dynamics first-hand. Uses strict title matching to avoid wrong series. Paginate with page_start (max 5 pages per call; Chapter 1 / volume rips often have 1-3 cover/credit pages at the start)."""
    clean_ch = re.sub(r"^(ch(?:apter)?\.?\s*|#)", "", str(chapter).strip(), flags=re.I)
    if clean_ch.isdigit():
        clean_ch = str(int(clean_ch))
    lang = language.strip().lower() or "en"
    num = min(max(1, count), 5)

    manga_qs = urlencode([
        ("title", title.strip()),
        ("limit", "10"),
        ("order[relevance]", "desc"),
        ("contentRating[]", "safe"),
        ("contentRating[]", "suggestive"),
        ("contentRating[]", "erotica"),
    ])
    m_resp = _get(f"https://api.mangadex.org/manga?{manga_qs}", headers=API_UA, impersonate=None, timeout=15)
    m_data = _safe_json(m_resp, "MangaDex /manga")
    candidates = m_data.get("data", [])
    if not candidates:
        return [f"No manga found on MangaDex for '{title}'. Try find_comic_panels or fetch_page_images instead."]

    scored = []
    for m in candidates:
        sc, disp = _score_manga_match(title, m)
        scored.append((sc, disp, m))
    scored.sort(key=lambda x: x[0], reverse=True)

    best_score = scored[0][0]
    if best_score < 0.70:
        close = ", ".join(f"'{d}'" for _, d, _ in scored[:3])
        return [
            f"No close title match on MangaDex for '{title}' (closest results were: {close}). "
            f"Refusing to pull an unrelated series. Try the exact official/Japanese title, or find a chapter URL via web search and pass it to fetch_page_images."
        ]

    matched_only = [item for item in scored if item[0] >= max(0.70, best_score - 0.15)]

    chosen_manga_title = matched_only[0][1]
    chosen_chap = None
    saw_external = False

    for _, disp, m in matched_only:
        ch_qs = urlencode([
            ("manga", m.get("id")),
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
                chosen_manga_title = disp
                chosen_chap = ch
                break
        if chosen_chap:
            break

    if not chosen_chap:
        reason = "only external publisher links exist (e.g. MangaPlus/Viz/Webtoon)" if saw_external else "chapter is not hosted directly on MangaDex"
        return [
            f"Matched '{chosen_manga_title}' on MangaDex, but Ch. {clean_ch} ({lang}) could not be loaded ({reason}). "
            f"Find a chapter/issue URL via web search and pass it to fetch_page_images, or use find_comic_panels."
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
        return [f"MangaDex returned no page files for '{chosen_manga_title}' Ch. {clean_ch}. Try fetch_page_images."]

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
        return [f"Failed to download pages from MangaDex@Home for '{chosen_manga_title}' Ch. {clean_ch}. Retry or use fetch_page_images."]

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
def search_batcave_comics(query: str, issue: str = "") -> dict:
    """Search BatCave.biz for Western comic series (IDW, Marvel, DC, Image, etc.) and locate exact issue reader URLs (/reader/{comic_id}/{chapter_id}) to pass into fetch_page_images."""
    q = query.strip()
    search_url = f"https://batcave.biz/search/{quote(q)}/"
    bat_headers = {**MOBILE_UA, "Referer": "https://batcave.biz/"}
    try:
        r = _get(search_url, headers=bat_headers, timeout=20)
    except Exception as e:
        return {"error": f"Failed to reach batcave.biz: {e}"}

    if _is_cf_blocked(r):
        return {
            "error": (
                f"batcave.biz blocked Render's datacenter IP (HTTP {r.status_code} / Cloudflare challenge). "
                "Use web search to find a Grabber Zone, ReadAllComics, Reddit, or Fandom gallery URL and pass it to fetch_page_images."
            )
        }

    soup = BeautifulSoup(r.text, "html.parser")
    series_list = []
    seen = set()
    for a in soup.find_all("a", href=True):
        href = urljoin("https://batcave.biz/", a["href"])
        if re.search(r"batcave\.biz/\d+-[^/?#]+\.html$", href):
            title = " ".join(a.get_text(" ").split()).strip()
            if not title:
                img = a.find("img")
                if img and img.get("alt"):
                    title = img["alt"].strip()
            if href not in seen and title:
                seen.add(href)
                series_list.append({"title": title, "url": href})

    if not series_list:
        return {
            "query": q,
            "series": [],
            "note": f"No BatCave series links parsed from {search_url} (HTTP {r.status_code}). Try a shorter title like 'Sonic the Hedgehog'.",
        }

    tokens = _core_tokens(q)
    series_list.sort(
        key=lambda s: sum(1 for tok in tokens if _token_in_text(tok, s["title"].lower())),
        reverse=True,
    )

    result = {"query": q, "series": series_list[:8]}

    # Inspect the top matching series page to pull direct /reader/ links
    top_url = series_list[0]["url"]
    try:
        sr = _get(top_url, headers=bat_headers, timeout=20)
        if sr.status_code == 200 and not _is_cf_blocked(sr):
            chapters = []
            data_obj = _extract_batcave_data(sr.text)
            news_id = data_obj.get("news_id")
            if not news_id:
                m_id = re.search(r"batcave\.biz/(\d+)-", top_url)
                news_id = m_id.group(1) if m_id else ""

            for ch in data_obj.get("chapters") or []:
                cid = ch.get("id")
                ctitle = ch.get("title") or f"Issue {ch.get('posi', '')}"
                if cid and news_id:
                    chapters.append({
                        "title": str(ctitle).strip(),
                        "reader_url": f"https://batcave.biz/reader/{news_id}/{cid}",
                    })

            if not chapters:
                ssoup = BeautifulSoup(sr.text, "html.parser")
                seen_ch = set()
                for a in ssoup.find_all("a", href=True):
                    ch_href = urljoin("https://batcave.biz/", a["href"])
                    if re.search(r"/reader/\d+/\d+", ch_href) and ch_href not in seen_ch:
                        seen_ch.add(ch_href)
                        ctitle = " ".join(a.get_text(" ").split()).strip() or ch_href.rsplit("/", 1)[-1]
                        chapters.append({"title": ctitle, "reader_url": ch_href})

            result["top_series"] = series_list[0]["title"]
            result["total_issues_found"] = len(chapters)

            if issue.strip() and chapters:
                clean_num = re.sub(r"^(issue|ch(?:apter)?\.?|#|\s)+", "", issue.strip(), flags=re.I)
                matched = [
                    c for c in chapters
                    if _token_in_text(clean_num.lower(), c["title"].lower())
                ]
                result["matched_issues"] = matched[:10]
                if not matched:
                    result["sample_issues"] = chapters[:10]
            else:
                result["sample_issues"] = chapters[:12]
    except Exception as e:
        result["series_fetch_warning"] = str(e)

    return result


@mcp.tool()
def fetch_page_images(url: str, page_start: int = 1, count: int = 4) -> list:
    """Extract and visually display consecutive comic/manga pages or panel galleries directly from ANY webpage URL (BatCave.biz reader URLs, Comix.to chapter URLs, Grabber Zone, ReadAllComics, Reddit panel posts/galleries, Fandom wiki issue pages, etc.). Best combo: find the exact comic issue URL via search_batcave_comics or web search, then pass it here to read the pages in order."""
    target = url.strip()
    num = min(max(1, count), 5)
    parsed = urlparse(target)
    host = parsed.netloc.lower()
    urls = []
    referer = target
    source_kind = host or "webpage"
    use_mobile = "batcave.biz" in host

    # 1. Reddit post / gallery JSON
    if "reddit.com" in host:
        path = parsed.path.rstrip("/")
        if not path.endswith(".json"):
            path += ".json"
        r_url = urlunparse(("https", "www.reddit.com", path, "", "", ""))
        try:
            r = _get(r_url, headers=API_UA, impersonate=None, timeout=15)
            if r.status_code == 200 and r.text.strip().startswith(("[", "{")):
                payload = r.json()
                post = payload[0]["data"]["children"][0]["data"] if isinstance(payload, list) else {}
                meta = post.get("media_metadata") or {}
                gallery = (post.get("gallery_data") or {}).get("items") or []
                for g in gallery:
                    mid = g.get("media_id")
                    item_u = (meta.get(mid, {}).get("s") or {}).get("u", "")
                    if item_u:
                        urls.append(html.unescape(item_u))
                if not urls:
                    direct = post.get("url_overridden_by_dest", "")
                    if direct and any(d in direct.lower() for d in ("i.redd.it", "i.imgur.com", ".jpg", ".jpeg", ".png", ".webp")):
                        urls.append(html.unescape(direct))
                if not urls:
                    for p_img in (post.get("preview") or {}).get("images", []):
                        src_u = (p_img.get("source") or {}).get("url", "")
                        if src_u:
                            urls.append(html.unescape(src_u))
                source_kind = "Reddit post/gallery"
                referer = "https://www.reddit.com/"
        except Exception:
            pass

    # 2. Fandom wiki page / gallery URL
    elif host.endswith(".fandom.com") and "/wiki/" in parsed.path:
        sub = host.split(".")[0]
        raw_title = unquote(parsed.path.split("/wiki/", 1)[1]).split("#")[0].replace("_", " ").strip()
        wiki_items = _wiki_images_from_pages(sub, [raw_title])
        urls = [w["image"] for w in wiki_items]
        referer = f"https://{sub}.fandom.com/"
        source_kind = f"{sub}.fandom.com ({raw_title})"

    # 3. Direct image URL
    elif parsed.path.lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".avif")):
        urls = [target]

    # 4. BatCave / Comix / Generic comic & manga reader pages
    if not urls:
        req_headers = dict(MOBILE_UA if use_mobile else UA)
        if "batcave.biz" in host:
            referer = "https://batcave.biz/"
            req_headers["Referer"] = referer
        elif "comix.to" in host:
            referer = "https://comix.to/"
            req_headers["Referer"] = referer

        try:
            r = _get(target, headers=req_headers, timeout=20)
            if _is_cf_blocked(r) or r.status_code != 200:
                return [
                    f"Could not load {target} (HTTP {r.status_code} or Cloudflare anti-bot block on Render's datacenter IP). "
                    "Try a different reader mirror, Reddit post, or wiki gallery URL."
                ]
            # First check JS/JSON embedded reader arrays (BatCave window.__DATA__, Comix __next_f, etc.)
            script_urls = _extract_script_image_urls(r.text, r.url or target)
            html_urls = _extract_html_image_urls(r.text, r.url or target)
            if "batcave.biz" in host or len(script_urls) >= 3:
                urls = script_urls or html_urls
            else:
                urls = html_urls or script_urls
        except Exception as e:
            return [f"Failed to fetch {target}: {e}"]

    if not urls:
        extra = (
            " (Note: comix.to loads chapter pages through an encrypted JS API that requires a full headless browser; try fetch_manga_chapter_pages or a non-encrypted reader URL.)"
            if "comix.to" in host
            else " The site may load pages dynamically via JavaScript—try a different reader URL or Reddit/wiki link."
        )
        return [f"No comic/gallery images found on {target}.{extra}"]

    total = len(urls)
    start_idx = min(max(0, page_start - 1), total - 1)
    images = []
    loaded_slots = []
    next_idx = start_idx
    attempts = 0
    img_headers = {**(MOBILE_UA if use_mobile else UA), "Referer": referer, "Accept": "image/webp,image/apng,image/*,*/*"}

    for idx in range(start_idx, total):
        next_idx = idx + 1
        attempts += 1
        img = _download_image(
            urls[idx],
            headers=img_headers,
            max_dim=1400,
            min_dim=280,
            reject_banners=True,
            timeout=15,
        )
        if img:
            images.append(img)
            loaded_slots.append(str(idx + 1))
            if len(images) >= num:
                break
        if attempts >= 20:
            break

    if not images:
        return [
            f"Found {total} image URLs on {source_kind}, but none downloaded cleanly as full panels "
            f"(host may block datacenter IPs or serve AVIF without pillow-avif-plugin). Sample URLs: " + ", ".join(urls[:5])
        ]

    next_hint = (
        f" Call again with page_start={next_idx + 1} for the next pages."
        if next_idx < total
        else " (Reached end of extracted images.)"
    )
    header = (
        f"Extracted from {source_kind} ({total} candidate images) | "
        f"Showing item(s) {', '.join(loaded_slots)}.{next_hint}"
    )
    return [header, *images]


@mcp.tool()
def find_comic_panels(
    query: str,
    index: int = 0,
    count: int = 2,
    wiki: str = "",
    page_title: str = "",
) -> list:
    """Find specific manga or Western comic book panels/pages visually. For full consecutive issue pages from a real comic site, prefer search_batcave_comics + fetch_page_images, or find a reader/Reddit URL via web search and call fetch_page_images. When targeting a Fandom wiki, pass `wiki` (e.g. 'sonic') and optionally the exact `page_title` (e.g. 'Sonic the Hedgehog Issue 36 (IDW)') to avoid cross-matching Archie/game pages."""
    num = min(max(1, count), 3)
    candidates = []
    mode_label = "web panel search"
    q_clean = query.strip()
    q_low = q_clean.lower()

    if wiki.strip():
        candidates = _wiki_panel_candidates(wiki, q_clean, page_title=page_title)
        mode_label = (
            f"{_clean_wiki(wiki)}.fandom.com ({page_title})"
            if page_title.strip()
            else f"{_clean_wiki(wiki)}.fandom.com issue/gallery panels"
        )
    else:
        tokens = _core_tokens(q_clean)
        has_media_word = any(k in q_low for k in ("comic", "manga", "panel", "page", "issue", "chapter"))
        search_q = q_clean if has_media_word else f"{q_clean} comic panel"
        try:
            raw_results = DDGS(timeout=15).images(
                search_q,
                safesearch="moderate",
                max_results=30,
            ) or []
        except Exception as e:
            return [f"Panel search failed for '{query}': {e}"]

        ranked = []
        for item in raw_results:
            sc = _score_panel_result(item, q_low, tokens)
            if sc is not None:
                ranked.append((sc, item))
        ranked.sort(key=lambda x: x[0], reverse=True)
        candidates = [item for _, item in ranked]

    if not candidates:
        return [
            f"No high-confidence comic/manga panels matched '{query}'. "
            f"Best move: use search_batcave_comics, or find a comic reader / Reddit / wiki URL via web search and pass it to fetch_page_images."
        ]

    start = min(max(0, index), len(candidates) - 1)
    shown_meta = []
    images = []
    next_idx = start

    for idx in range(start, len(candidates)):
        next_idx = idx + 1
        item = candidates[idx]
        hdrs = {"Referer": item["referer"], "Accept": "image/*,*/*"} if item.get("referer") else None
        img = _download_image(
            item.get("image", ""),
            headers=hdrs,
            max_dim=1400,
            min_dim=280,
            reject_banners=True,
            timeout=15,
        )
        used_url = item.get("image", "")
        if not img and item.get("thumbnail"):
            img = _download_image(
                item["thumbnail"],
                max_dim=1400,
                min_dim=250,
                reject_banners=True,
                timeout=15,
            )
            used_url = item["thumbnail"]
        if img:
            images.append(img)
            shown_meta.append(
                f"[{idx}] {item.get('title', 'Untitled')} | source: {item.get('url', used_url)}"
            )
            if len(images) >= num:
                break

    if not images:
        urls = [r.get("image", "") for r in candidates[:6] if r.get("image")]
        return [f"Found panel matches for '{query}' but image downloads were blocked. URLs: " + ", ".join(urls)]

    remaining = len(candidates) - next_idx
    nav_hint = f" Call again with index={next_idx} to browse more ({remaining} left)." if remaining > 0 else ""
    header = f"Panel matches for '{query}' via {mode_label} (showing {len(images)}):{nav_hint}\n" + "\n".join(shown_meta)
    return [header, *images]


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
