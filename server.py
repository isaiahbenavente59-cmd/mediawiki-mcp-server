import os
import io
import re
import json
import html
from difflib import SequenceMatcher
from urllib.parse import urlparse, urlunparse, urlencode, urljoin, unquote, parse_qs, quote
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

try:
    import nyora as nyora_sdk
except Exception:
    nyora_sdk = None

mcp = FastMCP(
    "OmniLore",
    host="0.0.0.0",
    port=int(os.environ.get("PORT", 10000)),
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)

PROXY_URL = os.environ.get("PROXY_URL", "").strip()
NYORA_ENDPOINTS = tuple(
    u.strip().rstrip("/")
    for u in (
        os.environ.get("NYORA_BASE_URL", ""),
        "https://api.nyora.xyz",
        "https://api.hasanraza.tech",
    )
    if u.strip()
)
INVIDIOUS_INSTANCES = (
    "https://inv.nadeko.net",
    "https://invidious.nerdvpn.de",
    "https://yewtu.be",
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
YT_HEADERS = {
    "Accept-Language": "en-US,en;q=0.9",
    "Cookie": "CONSENT=YES+cb.20230531-04-p0.en+FX+908",
}
SKIP_EXTS = (".svg", ".ogg", ".oga", ".ogv", ".mp3", ".mp4", ".wav", ".webm", ".pdf")

BLOCKED_PANEL_HOSTS = (
    "ytimg.com", "youtube.com", "youtu.be", "tiktok.com", "imdb.com",
    "rottentomatoes.com", "themoviedb.org", "letterboxd.com", "paramount",
    "amazon.", "ebay.", "walmart.", "target.", "aliexpress.", "etsy.",
    "redbubble.", "shutterstock.", "gettyimages.", "alamy.", "istockphoto.",
    "teacherspayteachers.", "worksheet", "pinterest.com/pin/create",
)
PREFERRED_PANEL_HOSTS = (
    "wikia.nocookie.net", "fandom.com", "ocecomic.com", "batcave.biz",
    "comix.to", "readcomiconline", "readallcomics", "grabber.zone",
    "comicvine", "redd.it", "reddit.com", "previewsworld.com",
    "leagueofcomicgeeks", "idwpublishing", "imagecomics", "mangadex",
    "viz.com", "comick", "cbrimages",
)
BLOCKED_SCREENSHOT_HOSTS = (
    "amazon.", "ebay.", "walmart.", "target.", "aliexpress.", "etsy.",
    "redbubble.", "shutterstock.", "gettyimages.", "alamy.", "istockphoto.",
    "teacherspayteachers.", "worksheet", "pinterest.com/pin/create",
    "bestbuy.", "gamestop.", "mercari.", "poshmark.", "teespring.",
    "zerochan.net", "safebooru.org", "danbooru.donmai.us", "gelbooru.com",
    "konachan.", "yande.re", "deviantart.com", "artstation.com",
    "imdb.com", "themoviedb.org", "rottentomatoes.com", "movieposterdb.",
    "posterspy.", "displate.", "wallpaperflare.", "wallpapercave.", "alphacoders.",
)
PREFERRED_SCREENSHOT_HOSTS = (
    "i.redd.it", "preview.redd.it", "reddit.com", "i.ytimg.com", "ytimg.com",
    "steamuserimages", "steamcommunity.com", "imgur.com", "gamesradar.com",
    "ign.com", "kotaku.com", "eurogamer.net", "mobygames.com", "gematsu.com",
    "nintendolife.com", "pushsquare.com", "polygon.com", "thegamer.com",
    "screenrant.com", "dexerto.com", "pcgamer.com", "gameinformer.com",
    "sonicstadium.org", "segabits.com", "destructoid.com", "gamespot.com",
    "rockpapershotgun.com", "dualshockers.com", "gamerant.com", "vgc.com",
)
NOISE_WORDS = (
    "movie", "trailer", "paramount", "live-action", "live action",
    "box office", "blu-ray", "gameplay", "walkthrough", "cosplay",
    "plush", "action figure", "funko", "soundtrack", "wallpaper",
    "worksheet", "lined paper", "notebook", "printable", "coloring page",
)
SCREENSHOT_NOISE_WORDS = (
    "plush", "action figure", "funko", "t-shirt", "hoodie", "cosplay",
    "merch", "keychain", "sticker", "mug", "coloring page", "worksheet",
    "lined paper", "notebook", "printable", "for sale", "pre-order",
    "poster", "key art", "box art", "cover art", "render", "fanart",
    "fan art", "movie", "paramount", "sonic 2", "sonic 3", "wallpaper",
    "logo", "icon",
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
    "readallcomics.com/wp-content/themes/", "grabber.zone/wp-content/themes/",
)
STOP_WORDS = {
    "the", "a", "an", "of", "and", "or", "in", "on", "at", "to", "for",
    "with", "vs", "versus", "comic", "comics", "manga", "panel", "panels",
    "page", "pages", "issue", "chapter", "ch", "vol", "volume", "art",
    "scene", "fight", "book", "part", "read", "online", "free", "from",
    "screenshot", "screenshots", "cutscene", "dialogue", "gameplay", "game",
    "video", "youtube", "reddit", "still", "stills", "image", "images",
    "in-game", "ingame", "pic", "pics", "picture", "pictures",
}
REDDIT_STRIP_WORDS = {
    "screenshot", "screenshots", "gameplay", "in-game", "ingame",
    "still", "stills", "image", "images", "pic", "pics", "picture", "pictures",
}
WIKI_IMG_LAYOUT_WORDS = {
    "thumb", "thumbnail", "frame", "framed", "frameless", "border",
    "left", "right", "center", "centre", "none", "baseline", "middle",
    "sub", "super", "text-top", "text-bottom", "top", "bottom",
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
    if PROXY_URL:
        kwargs["proxies"] = {"http": PROXY_URL, "https": PROXY_URL}
    return cffi_requests.get(url, **kwargs)


def _post(url, data=None, json_body=None, headers=None, timeout=20, impersonate="chrome"):
    h = dict(UA)
    if headers:
        h.update(headers)
    kwargs = {
        "data": data,
        "json": json_body,
        "headers": h,
        "timeout": timeout,
        "allow_redirects": True,
    }
    if impersonate:
        kwargs["impersonate"] = impersonate
    if PROXY_URL:
        kwargs["proxies"] = {"http": PROXY_URL, "https": PROXY_URL}
    return cffi_requests.post(url, **kwargs)


def _clean_wiki(wiki: str) -> str:
    w = wiki.strip().lower()
    w = re.sub(r"^https?://", "", w)
    w = w.split("/")[0]
    w = re.sub(r"\.fandom\.com$", "", w)
    return w


def _norm_title(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _norm_filename(name: str) -> str:
    fn = re.sub(r"^(?:file|image):", "", name.strip(), flags=re.I)
    return " ".join(fn.replace("_", " ").split()).lower()


def _clean_issue_num(raw: str) -> str:
    s = re.sub(r"^(?:ch(?:apter)?\.?|issue|ep(?:isode)?\.?|#|\s)+", "", str(raw).strip(), flags=re.I)
    if s.isdigit():
        return str(int(s))
    return s


def _issue_matches(clean_num: str, text: str) -> bool:
    if not clean_num or not text:
        return False
    low = text.lower()
    if re.fullmatch(r"\d+(?:\.\d+)?", clean_num):
        return bool(re.search(rf"(?<!\d)0*{re.escape(clean_num)}(?!\d)", low))
    return clean_num.lower() in low


def _title_similarity(query: str, candidate: str) -> float:
    nq = _norm_title(query)
    nt = _norm_title(candidate)
    if not nq or not nt:
        return 0.0
    if nq == nt:
        return 1.0
    score = SequenceMatcher(None, nq, nt).ratio()
    if len(nq) >= 5 and nt.startswith(nq + " "):
        score = max(score, 0.85)
    elif len(nq) >= 6 and f" {nq} " in f" {nt} " and (len(nq) / len(nt)) >= 0.45:
        score = max(score, 0.78)
    return score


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


def _pil_to_mcp_image(
    img: PILImage.Image,
    max_dim: int = 1024,
    upscale_min_w: int = 0,
) -> Image:
    if img.mode in ("RGBA", "P", "LA"):
        bg = PILImage.new("RGB", img.size, (255, 255, 255))
        if img.mode == "P":
            img = img.convert("RGBA")
        bg.paste(img, mask=img.split()[-1] if "A" in img.mode else None)
        img = bg
    elif img.mode != "RGB":
        img = img.convert("RGB")
    if upscale_min_w and 0 < img.width < upscale_min_w:
        scale = upscale_min_w / img.width
        img = img.resize((int(img.width * scale), int(img.height * scale)), PILImage.Resampling.LANCZOS)
    img.thumbnail((max_dim, max_dim))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return Image(data=buf.getvalue(), format="jpeg")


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
    return _pil_to_mcp_image(img, max_dim=max_dim)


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


def _download_page_batch(
    urls: list[str],
    page_start: int,
    count: int,
    referer: str = "",
    impersonate="chrome",
    min_dim: int = 280,
    extra_headers: dict | None = None,
) -> tuple[list[Image], list[str], int]:
    total = len(urls)
    if not total:
        return [], [], 0
    start_idx = min(max(0, page_start - 1), total - 1)
    hdrs = dict(extra_headers or UA)
    if referer:
        hdrs["Referer"] = referer
    hdrs.setdefault("Accept", "image/webp,image/apng,image/*,*/*")

    origin_ref = ""
    if referer:
        p = urlparse(referer)
        if p.scheme and p.netloc:
            origin_ref = f"{p.scheme}://{p.netloc}/"

    images = []
    loaded = []
    next_idx = start_idx
    attempts = 0
    for idx in range(start_idx, total):
        next_idx = idx + 1
        attempts += 1
        img = _download_image(
            urls[idx],
            headers=hdrs,
            max_dim=1400,
            min_dim=min_dim,
            reject_banners=True,
            impersonate=impersonate,
            timeout=18,
        )
        if not img and origin_ref and origin_ref != referer:
            alt_h = dict(hdrs)
            alt_h["Referer"] = origin_ref
            img = _download_image(
                urls[idx],
                headers=alt_h,
                max_dim=1400,
                min_dim=min_dim,
                reject_banners=True,
                impersonate=impersonate,
                timeout=15,
            )
        if img:
            images.append(img)
            loaded.append(str(idx + 1))
            if len(images) >= count:
                break
        if attempts >= 20:
            break
    return images, loaded, next_idx


# -------------------- DIRECT BING WEB & IMAGE SEARCH (CLOUD-FRIENDLY REPLACEMENT FOR DDGS) --------------------

def _bing_image_search(query: str, max_results: int = 30) -> list[dict]:
    results = []
    seen = set()
    try:
        r = _get(
            "https://www.bing.com/images/search",
            params={"q": query.strip(), "form": "HDRSC2", "first": 1},
            headers={"Accept-Language": "en-US,en;q=0.9", "Referer": "https://www.bing.com/"},
            timeout=15,
        )
        if r.status_code == 200 and not _is_cf_blocked(r):
            soup = BeautifulSoup(r.text, "html.parser")
            for a in soup.select("a.iusc[m]"):
                try:
                    meta = json.loads(a["m"])
                except Exception:
                    continue
                murl = (meta.get("murl") or "").strip()
                if not murl or murl in seen:
                    continue
                seen.add(murl)
                results.append({
                    "title": (meta.get("t") or meta.get("desc") or "").strip(),
                    "image": murl,
                    "thumbnail": (meta.get("turl") or "").strip(),
                    "url": (meta.get("purl") or murl).strip(),
                    "width": int(meta.get("mw") or 0),
                    "height": int(meta.get("mh") or 0),
                })
                if len(results) >= max_results:
                    break
    except Exception:
        pass
    return results


def _bing_web_search(query: str, max_results: int = 10) -> list[dict]:
    results = []
    seen = set()
    try:
        r = _get(
            "https://www.bing.com/search",
            params={"q": query.strip(), "count": max_results},
            headers={"Accept-Language": "en-US,en;q=0.9", "Referer": "https://www.bing.com/"},
            timeout=15,
        )
        if r.status_code == 200 and not _is_cf_blocked(r):
            soup = BeautifulSoup(r.text, "html.parser")
            for li in soup.select("li.b_algo"):
                a = li.select_one("h2 a[href]")
                if not a:
                    continue
                href = (a.get("href") or "").strip()
                title = " ".join(a.get_text(" ").split()).strip()
                if href.startswith("http") and href not in seen:
                    seen.add(href)
                    results.append({"title": title, "href": href})
                    if len(results) >= max_results:
                        break
    except Exception:
        pass
    return results


def _web_image_search(query: str, max_results: int = 30) -> list[dict]:
    """Bing Images primary (works reliably on Render), DDGS fallback."""
    items = _bing_image_search(query, max_results=max_results)
    if len(items) < 5:
        try:
            ddg_items = DDGS(timeout=12).images(query.strip(), safesearch="moderate", max_results=max_results) or []
            seen = {i.get("image") for i in items}
            for d in ddg_items:
                u = d.get("image") or ""
                if u and u not in seen:
                    seen.add(u)
                    items.append(d)
        except Exception:
            pass
    return items


def _web_text_search(query: str, max_results: int = 10) -> list[dict]:
    """Bing Web primary (works reliably on Render), DDGS fallback."""
    items = _bing_web_search(query, max_results=max_results)
    if len(items) < 3:
        try:
            ddg_items = DDGS(timeout=12).text(query.strip(), max_results=max_results) or []
            seen = {i.get("href") for i in items}
            for d in ddg_items:
                h = d.get("href") or ""
                if h and h not in seen:
                    seen.add(h)
                    items.append({"title": d.get("title", ""), "href": h})
        except Exception:
            pass
    return items


def _clean_wikitext_caption(raw: str) -> str:
    text = raw.strip()
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"\[\[[^|\]]+\|([^\]]+)\]\]", r"\1", text)
    text = re.sub(r"\[\[([^\]]+)\]\]", r"\1", text)
    text = re.sub(r"\{\{[^{}]*\}\}", "", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("'''", "").replace("''", "")
    return " ".join(text.split()).strip()[:220]


def _parse_wikitext_images(wikitext: str) -> dict[str, str]:
    captions: dict[str, str] = {}
    if not wikitext:
        return captions

    def record(raw_fn: str, raw_cap: str):
        key = _norm_filename(raw_fn)
        if not key or not re.search(r"\.(?:jpg|jpeg|png|webp)$", key):
            return
        if any(w in key for w in WIKI_CHROME_WORDS):
            return
        cap = _clean_wikitext_caption(raw_cap)
        if key not in captions or len(cap) > len(captions[key]):
            captions[key] = cap

    for g_body in re.findall(r"<gallery[^>]*>(.*?)</gallery>", wikitext, flags=re.S | re.I):
        for line in g_body.splitlines():
            line = line.strip()
            if not line or line.startswith("<!--"):
                continue
            parts = line.split("|")
            raw_fn = parts[0].strip()
            cap_parts = [
                p.strip() for p in parts[1:]
                if p.strip() and not re.match(r"^(?:alt|link|widths|heights)\s*=", p.strip(), flags=re.I)
            ]
            record(raw_fn, " ".join(cap_parts))

    idx = 0
    low_wt = wikitext.lower()
    n = len(wikitext)
    while idx < n:
        m = re.search(r"\[\[(?:file|image):", low_wt[idx:])
        if not m:
            break
        start = idx + m.start()
        pos = start + 2
        depth = 1
        while pos < n - 1 and depth > 0:
            pair = wikitext[pos : pos + 2]
            if pair == "[[":
                depth += 1
                pos += 2
            elif pair == "]]":
                depth -= 1
                pos += 2
            else:
                pos += 1
        if depth == 0:
            inner = wikitext[start + 2 : pos - 2]
            parts = []
            cur = []
            d = 0
            i = 0
            while i < len(inner):
                if inner[i : i + 2] in ("[[", "{{"):
                    d += 1
                    cur.append(inner[i : i + 2])
                    i += 2
                elif inner[i : i + 2] in ("]]", "}}"):
                    d = max(0, d - 1)
                    cur.append(inner[i : i + 2])
                    i += 2
                elif inner[i] == "|" and d == 0:
                    parts.append("".join(cur))
                    cur = []
                    i += 1
                else:
                    cur.append(inner[i])
                    i += 1
            parts.append("".join(cur))

            raw_fn = parts[0]
            cap_parts = []
            for p in parts[1:]:
                ps = p.strip()
                pl = ps.lower()
                if (
                    not ps
                    or pl in WIKI_IMG_LAYOUT_WORDS
                    or re.match(r"^\d*x?\d+px$", pl)
                    or re.match(r"^(?:upright|alt|link|class|lang|page)\b", pl)
                ):
                    continue
                cap_parts.append(ps)
            record(raw_fn, " ".join(cap_parts))
        idx = max(pos, start + 2)

    return captions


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

    best = 0.0
    for raw_t in all_titles:
        sc = _title_similarity(query, str(raw_t))
        if sc > best:
            best = sc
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


def _wiki_images_from_pages(
    sub: str,
    page_titles: list[str],
    tokens: list[str] | None = None,
    query_lower: str = "",
) -> list[dict]:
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

    captions_map: dict[str, str] = {}
    file_source_page: dict[str, str] = {}
    rev_resp = _get(
        api,
        params={
            "action": "query",
            "titles": "|".join(expanded[:6]),
            "prop": "revisions",
            "rvprop": "content",
            "rvslots": "main",
            "redirects": 1,
            "format": "json",
        },
    )
    rev_data = _safe_json(rev_resp, f"{sub}.fandom.com")
    for page in rev_data.get("query", {}).get("pages", {}).values():
        ptitle = page.get("title", "")
        revs = page.get("revisions") or []
        if not revs:
            continue
        slots = revs[0].get("slots", {})
        wikitext = (slots.get("main") or {}).get("*") or revs[0].get("*") or ""
        parsed = _parse_wikitext_images(wikitext)
        for fk, cap in parsed.items():
            if fk not in captions_map or len(cap) > len(captions_map[fk]):
                captions_map[fk] = cap
            if fk not in file_source_page:
                file_source_page[fk] = ptitle

    file_titles = []
    seen_norm = set()
    imgs_resp = _get(
        api,
        params={
            "action": "query",
            "titles": "|".join(expanded[:6]),
            "prop": "images",
            "imlimit": 60,
            "redirects": 1,
            "format": "json",
        },
    )
    imgs_data = _safe_json(imgs_resp, f"{sub}.fandom.com")
    for page in imgs_data.get("query", {}).get("pages", {}).values():
        ptitle = page.get("title", "")
        for im in page.get("images", []):
            ft = im.get("title", "")
            nf = _norm_filename(ft)
            if (
                ft
                and nf not in seen_norm
                and not ft.lower().endswith(SKIP_EXTS)
                and not any(w in nf for w in WIKI_CHROME_WORDS)
            ):
                seen_norm.add(nf)
                file_titles.append(ft)
                if nf not in file_source_page:
                    file_source_page[nf] = ptitle

    for fk in captions_map:
        if fk not in seen_norm:
            seen_norm.add(fk)
            file_titles.append(f"File:{fk}")

    if not file_titles:
        return []

    if tokens and len(file_titles) > 60:
        file_titles.sort(
            key=lambda ft: sum(
                (6 if tok.isdigit() else 4)
                for tok in tokens
                if _token_in_text(tok, f"{_norm_filename(ft)} {captions_map.get(_norm_filename(ft), '').lower()}")
            ),
            reverse=True,
        )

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
            if raw_u and (w >= 280 or w == 0) and (h >= 280 or h == 0):
                clean_u, _, _ = raw_u.partition("/revision/")
                if clean_u not in seen_urls and not clean_u.lower().endswith(SKIP_EXTS):
                    seen_urls.add(clean_u)
                    title_str = p.get("title", "Wiki Image")
                    nf = _norm_filename(title_str)
                    cap = captions_map.get(nf, "")
                    src_pg = file_source_page.get(nf, "")
                    results.append({
                        "title": title_str,
                        "caption": cap,
                        "source_page": src_pg,
                        "image": clean_u,
                        "url": f"https://{sub}.fandom.com/wiki/{title_str.replace(' ', '_')}",
                        "referer": f"https://{sub}.fandom.com/",
                    })

    if tokens:
        def score_wiki_item(r: dict) -> float:
            fn_low = r["title"].lower()
            cap_low = (r.get("caption") or "").lower()
            pg_low = (r.get("source_page") or "").lower()
            sc = 0.0
            for tok in tokens:
                w_num = 7 if tok.isdigit() else 4
                if _token_in_text(tok, fn_low):
                    sc += w_num
                if cap_low and _token_in_text(tok, cap_low):
                    sc += w_num + 1
                if pg_low and _token_in_text(tok, pg_low):
                    sc += 3 if tok.isdigit() else 1
            if cap_low:
                sc += 2.0
            if "idw" in query_lower and "archie" in f"{fn_low} {pg_low}":
                sc -= 12.0
            if "archie" in query_lower and "idw" in f"{fn_low} {pg_low}":
                sc -= 12.0
            if "cover" in fn_low and "cover" not in query_lower and len(tokens) >= 3:
                sc -= 2.0
            return sc

        results.sort(key=score_wiki_item, reverse=True)
    return results


def _wiki_panel_candidates(wiki: str, query: str, page_title: str = "") -> list[dict]:
    sub = _clean_wiki(wiki)
    tokens = _core_tokens(query)
    q_low = query.lower()
    if page_title.strip():
        return _wiki_images_from_pages(sub, [page_title.strip()], tokens=tokens, query_lower=q_low)

    api = f"https://{sub}.fandom.com/api.php"
    search_resp = _get(
        api,
        params={"action": "query", "list": "search", "srsearch": query, "srlimit": 8, "format": "json"},
    )
    search_data = _safe_json(search_resp, f"{sub}.fandom.com")
    hits = search_data.get("query", {}).get("search", [])

    scored_pages = []
    for rank_idx, hit in enumerate(hits):
        t = hit.get("title", "")
        t_low = t.lower()
        sc = 0.0
        for tok in tokens:
            if _token_in_text(tok, t_low):
                sc += 8 if tok.isdigit() else 4
        if "idw" in q_low and "archie" in t_low:
            sc -= 12
        if "archie" in q_low and "idw" in t_low:
            sc -= 12
        if any(k in q_low for k in ("issue", "comic", "idw", "archie")) and "zone" in t_low and "zone" not in q_low:
            sc -= 6
        sc -= rank_idx * 0.25
        scored_pages.append((sc, t))

    scored_pages.sort(key=lambda x: x[0], reverse=True)
    chosen_pages = []
    if scored_pages:
        top_sc = scored_pages[0][0]
        for sc, t in scored_pages[:2]:
            if sc >= top_sc - 2:
                chosen_pages.append(t)

    results = _wiki_images_from_pages(sub, chosen_pages, tokens=tokens, query_lower=q_low)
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
    fs_pages = sorted(
        fs_data.get("query", {}).get("pages", {}).values(),
        key=lambda p: p.get("index", 999),
    )
    for p in fs_pages:
        ii = next(iter(p.get("imageinfo", [])), {})
        raw_u = ii.get("url", "")
        w = int(ii.get("width") or 0)
        h = int(ii.get("height") or 0)
        title_str = p.get("title", "Wiki Image")
        t_low = title_str.lower()
        if "idw" in q_low and "archie" in t_low:
            continue
        if raw_u and (w >= 280 or w == 0) and (h >= 280 or h == 0):
            clean_u, _, _ = raw_u.partition("/revision/")
            if clean_u not in seen_urls and not clean_u.lower().endswith(SKIP_EXTS):
                seen_urls.add(clean_u)
                results.append({
                    "title": title_str,
                    "caption": "",
                    "source_page": "",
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


def _extract_html_image_urls(page_html: str, base_url: str, container_selectors: tuple[str, ...] = ()) -> list[str]:
    soup = BeautifulSoup(page_html, "html.parser")
    for tag in soup(["script", "style", "iframe"]):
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

    for sel in container_selectors:
        nodes = soup.select(sel)
        if nodes:
            found = []
            seen = set()
            for node in nodes:
                for u in collect(node):
                    if u not in seen:
                        seen.add(u)
                        found.append(u)
            if len(found) >= 2:
                return found

    body_soup = BeautifulSoup(str(soup), "html.parser")
    for tag in body_soup(["nav", "footer", "header", "aside"]):
        tag.decompose()

    urls = collect(body_soup)
    if len(urls) < 2:
        urls = collect(soup)
    return urls


# -------------------- REDDIT (VERIFIED ARCTIC SHIFT / PULLPUSH) + MAL (JIKAN) + YOUTUBE --------------------

def _parse_reddit_url_parts(url: str) -> tuple[str, str, str]:
    """Return (post_id, expected_subreddit, slug_text) from a Reddit URL."""
    parsed = urlparse(url)
    path = parsed.path
    m_sub = re.search(r"/r/([^/?#]+)", path, flags=re.I)
    expected_sub = m_sub.group(1) if m_sub else ""
    m_id = re.search(r"/comments/([a-z0-9]{5,9})(?:/([^/?#]+))?", path, flags=re.I)
    if m_id:
        post_id = m_id.group(1).lower()
        slug = unquote(m_id.group(2) or "").replace("_", " ").replace("-", " ").strip()
        return post_id, expected_sub, slug
    m_short = re.search(r"redd\.it/([a-z0-9]{5,9})", url, flags=re.I)
    return (m_short.group(1).lower() if m_short else ""), expected_sub, ""


def _extract_reddit_post_images(post: dict) -> list[str]:
    urls = []
    meta = post.get("media_metadata") or {}
    gallery = (post.get("gallery_data") or {}).get("items") or []
    for g in gallery:
        mid = g.get("media_id")
        item_u = (meta.get(mid, {}).get("s") or {}).get("u", "")
        if item_u:
            u = html.unescape(item_u)
            if u not in urls:
                urls.append(u)
    if not urls:
        direct = post.get("url_overridden_by_dest") or post.get("url") or ""
        if direct and any(d in direct.lower() for d in ("i.redd.it", "i.imgur.com", ".jpg", ".jpeg", ".png", ".webp")):
            u = html.unescape(direct)
            if u not in urls:
                urls.append(u)
    if not urls:
        for p_img in (post.get("preview") or {}).get("images", []):
            src_u = (p_img.get("source") or {}).get("url", "")
            if src_u:
                u = html.unescape(src_u)
                if u not in urls:
                    urls.append(u)
    return urls


def _flatten_arctic_comments(items, depth: int = 0, out: list[str] | None = None, limit: int = 35) -> list[str]:
    if out is None:
        out = []
    if not items or len(out) >= limit:
        return out
    for node in items:
        if len(out) >= limit:
            break
        data = node.get("data", node) if isinstance(node, dict) else {}
        if not isinstance(data, dict):
            continue
        body = (data.get("body") or "").strip()
        author = data.get("author") or "user"
        score = data.get("score")
        if body and body not in ("[deleted]", "[removed]"):
            indent = "  " * min(depth, 3)
            sc_str = f" ({score} pts)" if score is not None else ""
            out.append(f"{indent}- u/{author}{sc_str}: {body[:700]}")
        replies = data.get("replies")
        if isinstance(replies, dict):
            children = (replies.get("data") or {}).get("children") or []
            _flatten_arctic_comments(children, depth + 1, out, limit)
        elif isinstance(replies, list):
            _flatten_arctic_comments(replies, depth + 1, out, limit)
    return out


def _format_arctic_post_and_comments(post: dict, source_label: str = "Arctic Shift Reddit Archive") -> str:
    pid = post.get("id", "")
    lines = [
        f"[{source_label}] r/{post.get('subreddit', '?')} | u/{post.get('author', '?')} | id: {pid} | score: {post.get('score', '?')}",
        f"Title: {post.get('title', '')}",
    ]
    if post.get("permalink"):
        lines.append(f"Permalink: https://www.reddit.com{post['permalink']}")
    if post.get("url"):
        lines.append(f"Link/Media: {post['url']}")
    if post.get("selftext"):
        lines.append("\nPost Body:\n" + post["selftext"][:6000])
    if pid:
        try:
            cr = _get(
                "https://arctic-shift.photon-reddit.com/api/comments/tree",
                params={"link_id": pid, "limit": 40},
                headers=API_UA,
                impersonate=None,
                timeout=15,
            )
            if cr.status_code == 200 and cr.text.strip().startswith("{"):
                comments = _flatten_arctic_comments(cr.json().get("data") or [], limit=35)
                if comments:
                    lines.append("\nTop Comments:\n" + "\n".join(comments))
        except Exception:
            pass
    return "\n".join(lines)[:25000]


def _fetch_reddit_thread_text(url: str) -> str:
    parsed = urlparse(url)
    path = parsed.path.rstrip("/")
    json_path = path if path.endswith(".json") else path + ".json"

    # 1. Direct Reddit JSON (if not rate-limited)
    for host, hdrs, imp in (("www.reddit.com", API_UA, None), ("old.reddit.com", UA, "chrome")):
        try:
            r = _get(urlunparse(("https", host, json_path, "", "", "")), headers=hdrs, impersonate=imp, timeout=12)
            if r.status_code == 200 and r.text.strip().startswith(("[", "{")):
                return r.text[:25000]
        except Exception:
            continue

    post_id, expected_sub, slug_text = _parse_reddit_url_parts(url)
    mismatch_note = ""

    # 2. Arctic Shift Archive API by exact ID — with strict ID + subreddit verification
    if post_id:
        try:
            pr = _get(
                "https://arctic-shift.photon-reddit.com/api/posts/ids",
                params={"ids": post_id},
                headers=API_UA,
                impersonate=None,
                timeout=15,
            )
            if pr.status_code == 200 and pr.text.strip().startswith("{"):
                posts = pr.json().get("data") or []
                if posts:
                    p = posts[0]
                    got_id = str(p.get("id", "")).lower()
                    got_sub = str(p.get("subreddit", "")).lower()
                    if got_id == post_id and (not expected_sub or got_sub == expected_sub.lower()):
                        return _format_arctic_post_and_comments(p)
                    mismatch_note = (
                        f"Post ID '{post_id}' resolved to r/{p.get('subreddit', '?')} "
                        f"('{str(p.get('title', ''))[:80]}') instead of r/{expected_sub} from your URL."
                    )
        except Exception:
            pass

    # 3. If URL had subreddit + title slug (e.g. mistyped ID), recover the real thread via Arctic Shift title search
    if expected_sub and slug_text and len(slug_text) >= 4:
        try:
            sr = _get(
                "https://arctic-shift.photon-reddit.com/api/posts/search",
                params={"subreddit": expected_sub, "title": slug_text, "limit": 5, "sort": "desc"},
                headers=API_UA,
                impersonate=None,
                timeout=15,
            )
            if sr.status_code == 200 and sr.text.strip().startswith("{"):
                hits = sr.json().get("data") or []
                if hits:
                    hits.sort(key=lambda h: _title_similarity(slug_text, h.get("title", "")), reverse=True)
                    best = hits[0]
                    if _title_similarity(slug_text, best.get("title", "")) >= 0.45:
                        prefix = f"(Note: {mismatch_note} Recovered matching thread by slug.)\n" if mismatch_note else ""
                        return prefix + _format_arctic_post_and_comments(best, source_label="Arctic Shift Slug Recovery")
        except Exception:
            pass

    # 4. PullPush Archive API fallback (with subreddit verification)
    if post_id:
        try:
            pr = _get(
                "https://api.pullpush.io/reddit/search/submission/",
                params={"ids": post_id},
                headers=API_UA,
                impersonate=None,
                timeout=15,
            )
            if pr.status_code == 200 and pr.text.strip().startswith("{"):
                posts = pr.json().get("data") or []
                if posts:
                    p = posts[0]
                    got_sub = str(p.get("subreddit", "")).lower()
                    if not expected_sub or got_sub == expected_sub.lower():
                        lines = [
                            f"[PullPush Reddit Archive] r/{p.get('subreddit', '?')} | u/{p.get('author', '?')}",
                            f"Title: {p.get('title', '')}",
                        ]
                        if p.get("selftext"):
                            lines.append("\nPost Body:\n" + p["selftext"][:6000])
                        cr = _get(
                            "https://api.pullpush.io/reddit/search/comment/",
                            params={"link_id": f"t3_{post_id}", "size": 30},
                            headers=API_UA,
                            impersonate=None,
                            timeout=15,
                        )
                        if cr.status_code == 200 and cr.text.strip().startswith("{"):
                            c_lines = [
                                f"- u/{c.get('author', '?')}: {(c.get('body') or '')[:600]}"
                                for c in (cr.json().get("data") or [])
                                if c.get("body") and c.get("body") not in ("[deleted]", "[removed]")
                            ]
                            if c_lines:
                                lines.append("\nComments:\n" + "\n".join(c_lines))
                        return "\n".join(lines)[:25000]
        except Exception:
            pass

    if mismatch_note:
        return (
            f"Reddit ID mismatch: {mismatch_note} "
            f"Verify the exact Reddit post URL (include the full /r/<subreddit>/comments/<id>/<title_slug>/ path)."
        )
    return ""


def _fetch_mal_jikan_text(url: str) -> str:
    m = re.search(r"myanimelist\.net/(anime|manga|character|people)/(\d+)", url, flags=re.I)
    if not m:
        return ""
    kind = m.group(1).lower()
    item_id = m.group(2)
    endpoint_kind = "characters" if kind == "character" else kind
    try:
        r = _get(
            f"https://api.jikan.moe/v4/{endpoint_kind}/{item_id}/full",
            headers=API_UA,
            impersonate=None,
            timeout=15,
        )
        if r.status_code != 200 or not r.text.strip().startswith("{"):
            return ""
        d = r.json().get("data") or {}
        if not d:
            return ""
        lines = [f"[MyAnimeList via Jikan API v4] {d.get('url', url)}"]
        name = d.get("title") or d.get("name") or ""
        if name:
            lines.append(f"Title/Name: {name}")
        if d.get("title_english") and d.get("title_english") != name:
            lines.append(f"English Title: {d['title_english']}")
        if d.get("title_japanese") or d.get("name_kanji"):
            lines.append(f"Japanese: {d.get('title_japanese') or d.get('name_kanji')}")
        for k, label in (
            ("type", "Type"),
            ("episodes", "Episodes"),
            ("chapters", "Chapters"),
            ("volumes", "Volumes"),
            ("status", "Status"),
            ("score", "Score"),
            ("rank", "Rank"),
            ("rating", "Rating"),
        ):
            if d.get(k) is not None:
                lines.append(f"{label}: {d[k]}")
        genres = [g.get("name") for g in (d.get("genres") or []) if g.get("name")]
        if genres:
            lines.append("Genres: " + ", ".join(genres))
        if d.get("synopsis"):
            lines.append("\nSynopsis:\n" + d["synopsis"])
        if d.get("about"):
            lines.append("\nAbout:\n" + d["about"])
        if d.get("background"):
            lines.append("\nBackground:\n" + d["background"])
        return "\n".join(lines)[:25000]
    except Exception:
        return ""


def _fetch_reddit_url_images(url: str) -> list[str]:
    parsed = urlparse(url)
    path = parsed.path.rstrip("/")
    json_path = path if path.endswith(".json") else path + ".json"

    for host, hdrs, imp in (
        ("www.reddit.com", API_UA, None),
        ("old.reddit.com", UA, "chrome"),
    ):
        r_url = urlunparse(("https", host, json_path, "", "", ""))
        try:
            r = _get(r_url, headers=hdrs, impersonate=imp, timeout=12)
            if r.status_code == 200 and r.text.strip().startswith(("[", "{")):
                payload = r.json()
                post = payload[0]["data"]["children"][0]["data"] if isinstance(payload, list) else {}
                urls = _extract_reddit_post_images(post)
                if urls:
                    return urls
        except Exception:
            continue

    post_id, expected_sub, _ = _parse_reddit_url_parts(url)
    if post_id:
        try:
            pr = _get(
                "https://arctic-shift.photon-reddit.com/api/posts/ids",
                params={"ids": post_id},
                headers=API_UA,
                impersonate=None,
                timeout=15,
            )
            if pr.status_code == 200 and pr.text.strip().startswith("{"):
                posts = pr.json().get("data") or []
                if posts:
                    p = posts[0]
                    if not expected_sub or str(p.get("subreddit", "")).lower() == expected_sub.lower():
                        urls = _extract_reddit_post_images(p)
                        if urls:
                            return urls
        except Exception:
            pass
    return []


def _search_reddit_screenshots(query: str, subreddit: str = "") -> list[dict]:
    sub = re.sub(r"^/?r/", "", subreddit.strip(), flags=re.I).strip("/")
    results = []
    seen_imgs = set()

    # Strip media words ("screenshot", "gameplay") so Arctic Shift matches real Reddit titles
    clean_words = [w for w in query.strip().split() if w.lower() not in REDDIT_STRIP_WORDS]
    as_query = " ".join(clean_words) or query.strip()

    # 1. Arctic Shift API search (cloud-friendly, returns real Reddit posts with i.redd.it/gallery URLs)
    as_params = {"title": as_query, "limit": 25, "sort": "desc"}
    if sub:
        as_params["subreddit"] = sub
    try:
        ar = _get(
            "https://arctic-shift.photon-reddit.com/api/posts/search",
            params=as_params,
            headers=API_UA,
            impersonate=None,
            timeout=15,
        )
        if ar.status_code == 200 and ar.text.strip().startswith("{"):
            for post in ar.json().get("data") or []:
                if post.get("over_18"):
                    continue
                imgs = _extract_reddit_post_images(post)
                permalink = "https://www.reddit.com" + post.get("permalink", "")
                ptitle = post.get("title", "Reddit Post")
                sub_name = f"r/{post.get('subreddit', 'reddit')}"
                for idx, u in enumerate(imgs[:3]):
                    if u not in seen_imgs:
                        seen_imgs.add(u)
                        label = f"[{sub_name}] {ptitle}" + (f" (img {idx + 1}/{len(imgs)})" if len(imgs) > 1 else "")
                        results.append({
                            "title": label,
                            "image": u,
                            "url": permalink,
                            "referer": "https://www.reddit.com/",
                            "source_tag": "Reddit",
                        })
    except Exception:
        pass

    # 2. Bing Images site:reddit.com fallback (verified domain)
    if len(results) < 3:
        site_prefix = f"site:reddit.com/r/{sub}" if sub else "site:reddit.com"
        for item in _bing_image_search(f"{site_prefix} {as_query}", max_results=15):
            u = item.get("image") or ""
            src_u = item.get("url") or ""
            if not ("reddit.com" in src_u.lower() or "redd.it" in u.lower()):
                continue
            if u and u not in seen_imgs:
                seen_imgs.add(u)
                results.append({
                    "title": f"[Reddit] {item.get('title', 'Reddit Image')}",
                    "image": u,
                    "thumbnail": item.get("thumbnail", ""),
                    "url": src_u or u,
                    "width": item.get("width", 0),
                    "height": item.get("height", 0),
                    "referer": "https://www.reddit.com/",
                    "source_tag": "Reddit",
                })

    return results


def _score_screenshot_result(item: dict, query_lower: str, core_tokens: list[str]) -> int | None:
    img_url = (item.get("image") or "").lower()
    src_url = (item.get("url") or "").lower()
    title = (item.get("title") or "").lower()
    combined = f"{title} {src_url} {img_url}"

    if not img_url or img_url.split("?")[0].endswith(SKIP_EXTS):
        return None
    for host in BLOCKED_SCREENSHOT_HOSTS:
        if host in img_url or host in src_url:
            return None

    matches = sum(1 for tok in core_tokens if _token_in_text(tok, combined))
    if core_tokens:
        if len(core_tokens) <= 2:
            min_needed = len(core_tokens)
        else:
            min_needed = max(2, int((len(core_tokens) * 3 + 4) // 5))
        if matches < min_needed:
            return None

    score = matches * 8
    for host in PREFERRED_SCREENSHOT_HOSTS:
        if host in img_url or host in src_url:
            score += 6
            break

    for kw in ("screenshot", "cutscene", "dialogue", "hub", "gameplay", "in-game", "white space", "subtitles", "boss", "ending"):
        if kw in combined:
            score += 2

    for bad in SCREENSHOT_NOISE_WORDS:
        if bad in combined and bad not in query_lower:
            score -= 10

    w = int(item.get("width") or 0)
    h = int(item.get("height") or 0)
    if w and h:
        if w < 260 or h < 160:
            return None
        aspect = w / h
        if aspect > 3.2:
            return None
        if 1.25 <= aspect <= 2.15:
            score += 5
        elif aspect < 0.85:
            score -= 4

    return score if score > 0 else None


def _extract_youtube_id(text: str) -> str:
    s = text.strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", s):
        return s
    parsed = urlparse(s)
    host = parsed.netloc.lower()
    if "youtu.be" in host:
        vid = parsed.path.strip("/").split("/")[0]
        if re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
            return vid
    if "youtube.com" in host or "youtube-nocookie.com" in host:
        qs = parse_qs(parsed.query)
        if qs.get("v") and re.fullmatch(r"[A-Za-z0-9_-]{11}", qs["v"][0]):
            return qs["v"][0]
        m = re.search(r"/(?:shorts|embed|live)/([A-Za-z0-9_-]{11})", parsed.path)
        if m:
            return m.group(1)
    return ""


def _parse_timestamp_sec(ts: str) -> int | None:
    s = str(ts or "").strip()
    if not s:
        return None
    if re.fullmatch(r"\d+", s):
        return int(s)
    parts = s.split(":")
    if all(p.isdigit() for p in parts) and len(parts) in (2, 3):
        total = 0
        for p in parts:
            total = total * 60 + int(p)
        return total
    return None


def _fmt_sec(sec: float) -> str:
    s = max(0, int(round(sec)))
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _parse_yt_initial_data_videos(page_html: str, max_results: int = 8) -> list[dict]:
    videos = []
    seen = set()

    m = re.search(r"(?:var\s+ytInitialData|window\[\"ytInitialData\"\])\s*=\s*", page_html)
    if m:
        try:
            data, _ = json.JSONDecoder().raw_decode(page_html, m.end())
            stack = [data]
            while stack and len(videos) < max_results:
                node = stack.pop()
                if isinstance(node, dict):
                    vr = node.get("videoRenderer")
                    if isinstance(vr, dict):
                        vid = vr.get("videoId", "")
                        if re.fullmatch(r"[A-Za-z0-9_-]{11}", vid) and vid not in seen:
                            seen.add(vid)
                            t_obj = vr.get("title") or {}
                            runs = t_obj.get("runs") or []
                            title = "".join(r.get("text", "") for r in runs).strip() or t_obj.get("simpleText", "").strip()
                            dur = (vr.get("lengthText") or {}).get("simpleText", "")
                            videos.append({
                                "id": vid,
                                "title": title or f"YouTube Video ({vid})",
                                "url": f"https://www.youtube.com/watch?v={vid}",
                                "duration": dur,
                            })
                    else:
                        for v in reversed(list(node.values())):
                            if isinstance(v, (dict, list)):
                                stack.append(v)
                elif isinstance(node, list):
                    for item in reversed(node):
                        if isinstance(item, (dict, list)):
                            stack.append(item)
        except Exception:
            pass

    if not videos:
        for vid in re.findall(r'"videoRenderer"\s*:\s*\{\s*"videoId"\s*:\s*"([A-Za-z0-9_-]{11})"', page_html):
            if vid not in seen:
                seen.add(vid)
                videos.append({
                    "id": vid,
                    "title": f"YouTube Video ({vid})",
                    "url": f"https://www.youtube.com/watch?v={vid}",
                    "duration": "",
                })
                if len(videos) >= max_results:
                    break
    return videos


def _search_youtube_videos(query: str, max_results: int = 8) -> list[dict]:
    """Direct YouTube search HTML -> Invidious API -> Bing Web search (no DDGS dependency)."""
    videos = []
    seen = set()

    # 1. Direct YouTube search page (ytInitialData)
    try:
        r = _get(
            "https://www.youtube.com/results",
            params={"search_query": query.strip()},
            headers=YT_HEADERS,
            timeout=15,
        )
        if r.status_code == 200:
            for v in _parse_yt_initial_data_videos(r.text, max_results=max_results):
                if v["id"] not in seen:
                    seen.add(v["id"])
                    videos.append(v)
    except Exception:
        pass

    # 2. Public Invidious API fallback
    if len(videos) < 2:
        for base in INVIDIOUS_INSTANCES:
            try:
                ir = _get(
                    f"{base}/api/v1/search",
                    params={"q": query.strip(), "type": "video"},
                    headers=API_UA,
                    impersonate=None,
                    timeout=8,
                )
                if ir.status_code == 200 and ir.text.strip().startswith("["):
                    for item in ir.json():
                        vid = item.get("videoId", "")
                        if re.fullmatch(r"[A-Za-z0-9_-]{11}", vid) and vid not in seen:
                            seen.add(vid)
                            dur_s = item.get("lengthSeconds")
                            videos.append({
                                "id": vid,
                                "title": item.get("title") or f"YouTube Video ({vid})",
                                "url": f"https://www.youtube.com/watch?v={vid}",
                                "duration": _fmt_sec(dur_s) if dur_s else "",
                            })
                            if len(videos) >= max_results:
                                break
                    if videos:
                        break
            except Exception:
                continue

    # 3. Bing Web Search fallback
    if len(videos) < 2:
        for hit in _bing_web_search(f"site:youtube.com/watch {query.strip()}", max_results=max_results):
            vid = _extract_youtube_id(hit.get("href", ""))
            if vid and vid not in seen:
                seen.add(vid)
                videos.append({
                    "id": vid,
                    "title": hit.get("title") or f"YouTube Video ({vid})",
                    "url": f"https://www.youtube.com/watch?v={vid}",
                    "duration": "",
                })

    return videos[:max_results]


def _fetch_yt_player_meta(vid: str) -> dict:
    meta = {"title": "", "duration_sec": 0, "chapters": [], "storyboard_spec": ""}
    try:
        r = _get(
            f"https://www.youtube.com/watch?v={vid}",
            headers=YT_HEADERS,
            timeout=18,
        )
        if r.status_code != 200:
            return meta
        m = re.search(r"ytInitialPlayerResponse\s*=\s*", r.text)
        if not m:
            return meta
        player, _ = json.JSONDecoder().raw_decode(r.text, m.end())
        vd = player.get("videoDetails") or {}
        meta["title"] = vd.get("title") or ""
        try:
            meta["duration_sec"] = int(vd.get("lengthSeconds") or 0)
        except ValueError:
            meta["duration_sec"] = 0
        desc = vd.get("shortDescription") or ""
        for line in desc.splitlines():
            line_s = line.strip()
            if re.search(r"(?<!\d)\d{1,2}:\d{2}(?::\d{2})?(?!\d)", line_s):
                meta["chapters"].append(line_s[:100])
        meta["chapters"] = meta["chapters"][:12]
        meta["storyboard_spec"] = (
            player.get("storyboards", {})
            .get("playerStoryboardSpecRenderer", {})
            .get("spec", "")
        )
    except Exception:
        pass
    return meta


def _extract_yt_storyboard_frames(
    spec: str,
    duration_sec: int,
    target_sec: int | None,
    count: int,
) -> list[tuple[str, Image]]:
    if not spec or "|" not in spec:
        return []
    parts = spec.split("|")
    base_url = parts[0]
    levels = parts[1:]
    if not levels:
        return []

    chosen = None
    for idx in range(len(levels) - 1, -1, -1):
        fields = levels[idx].split("#")
        if len(fields) >= 8:
            try:
                w = int(fields[0])
                h = int(fields[1])
                total_frames = int(fields[2])
                cols = int(fields[3])
                rows = int(fields[4])
                interval_ms = int(fields[5])
                name_tpl = fields[6]
                sigh = fields[7]
                if w > 0 and h > 0 and total_frames > 0 and cols > 0 and rows > 0:
                    chosen = (idx, w, h, total_frames, cols, rows, interval_ms, name_tpl, sigh)
                    break
            except ValueError:
                continue

    if not chosen:
        return []

    level_idx, w, h, total_frames, cols, rows, interval_ms, name_tpl, sigh = chosen
    step_sec = (interval_ms / 1000.0) if interval_ms > 0 else (max(duration_sec, 1) / max(total_frames, 1))
    per_sheet = cols * rows

    if target_sec is not None:
        center = min(max(0, int(round(target_sec / max(step_sec, 0.1)))), total_frames - 1)
        offsets = [0] if count == 1 else list(range(-(count // 2), count - (count // 2)))
        frame_indices = []
        for off in offsets:
            fi = min(max(0, center + off), total_frames - 1)
            if fi not in frame_indices:
                frame_indices.append(fi)
    else:
        if count == 1:
            frame_indices = [total_frames // 2]
        else:
            start_f = max(0, int(total_frames * 0.15))
            end_f = max(start_f, int(total_frames * 0.85))
            step = max(1, (end_f - start_f) // max(count - 1, 1))
            frame_indices = sorted({min(total_frames - 1, start_f + i * step) for i in range(count)})

    sheet_cache: dict[int, PILImage.Image] = {}
    out: list[tuple[str, Image]] = []

    for fi in frame_indices[:count]:
        sheet_idx = fi // per_sheet
        if sheet_idx not in sheet_cache:
            sheet_name = name_tpl.replace("$M", str(sheet_idx))
            sheet_u = base_url.replace("$L", str(level_idx)).replace("$N", sheet_name)
            sep = "&" if "?" in sheet_u else "?"
            if sigh:
                sheet_u = f"{sheet_u}{sep}sigh={sigh}"
            try:
                r = _get(sheet_u, headers={"Referer": "https://www.youtube.com/"}, timeout=15)
                if r.status_code == 200 and r.content:
                    sheet_cache[sheet_idx] = PILImage.open(io.BytesIO(r.content))
            except Exception:
                continue

        sheet_img = sheet_cache.get(sheet_idx)
        if not sheet_img:
            continue

        pos = fi % per_sheet
        r_idx = pos // cols
        c_idx = pos % cols
        x0, y0 = c_idx * w, r_idx * h
        x1, y1 = min(sheet_img.width, x0 + w), min(sheet_img.height, y0 + h)
        if x1 > x0 and y1 > y0:
            crop = sheet_img.crop((x0, y0, x1, y1))
            mcp_img = _pil_to_mcp_image(crop, max_dim=1024, upscale_min_w=640)
            out.append((f"~{_fmt_sec(fi * step_sec)}", mcp_img))

    return out


def _fetch_yt_cdn_frames(vid: str, max_count: int = 4) -> list[tuple[str, Image]]:
    frames: list[tuple[str, Image]] = []
    for name in ("maxresdefault.jpg", "sddefault.jpg", "hqdefault.jpg"):
        img = _download_image(
            f"https://i.ytimg.com/vi/{vid}/{name}",
            headers={"Referer": "https://www.youtube.com/"},
            max_dim=1280,
            min_dim=180,
            timeout=12,
        )
        if img:
            frames.append((f"thumbnail ({name})", img))
            break

    for slot, pct in (("1", "~25%"), ("2", "~50%"), ("3", "~75%")):
        if len(frames) >= max_count:
            break
        for prefix in (f"maxres{slot}.jpg", f"sd{slot}.jpg", f"hq{slot}.jpg", f"mq{slot}.jpg"):
            img = _download_image(
                f"https://i.ytimg.com/vi/{vid}/{prefix}",
                headers={"Referer": "https://www.youtube.com/"},
                max_dim=1280,
                min_dim=160,
                timeout=12,
            )
            if img:
                frames.append((f"in-video frame {slot} ({pct})", img))
                break

    return frames


# -------------------- FULL-ISSUE WESTERN COMIC HELPERS --------------------

def _parse_ocecomic_links(page_html: str) -> list[tuple[str, str, str]]:
    """Extract (comic_id, title, overview_url) pairs from any OceComic HTML page."""
    soup = BeautifulSoup(page_html, "html.parser")
    found = []
    seen_cids = set()
    for a in soup.select("a[href*='/comic/']"):
        href = urljoin("https://ocecomic.com/", a.get("href", "")).split("#")[0].split("?")[0]
        m = re.search(r"https?://ocecomic\.com/comic/(\d+)(?:/([^/?#]+))?", href)
        if not m:
            continue
        cid = m.group(1)
        tail = m.group(2) or ""
        title = " ".join(a.get_text(" ").split()).strip()
        if not title:
            img = a.find("img")
            if img and img.get("alt"):
                title = img["alt"].strip()
        if not title:
            title = a.get("title", "").strip()
        if not title and tail and not re.fullmatch(r"\d+(?:\.\d+)?", tail):
            title = unquote(tail).replace("-", " ").strip()
        if cid not in seen_cids and title:
            seen_cids.add(cid)
            found.append((cid, title, href))
    return found


def _ocecomic_direct_search(series: str) -> list[tuple[float, str, str, str]]:
    """Search ocecomic.com directly via its on-site search form/endpoints (no DDGS needed)."""
    q = series.strip()
    q_low = q.lower()
    tokens = _core_tokens(q)
    base = "https://ocecomic.com"
    hdrs = {"Referer": f"{base}/"}

    candidates: list[tuple[float, str, str, str]] = []
    seen_cids: set[str] = set()

    def score_series(title: str, href: str) -> float:
        t_clean = re.sub(r"\s*[-|].*ocecomic.*$", "", title, flags=re.I).strip()
        sim = _title_similarity(q, t_clean)
        comb = f"{t_clean} {href}".lower()
        tok_hits = sum(1 for tok in tokens if _token_in_text(tok, comb))
        if tokens and tok_hits == 0:
            return 0.0
        sc = sim * 15.0 + tok_hits * 5.0
        if "idw" in q_low and "archie" in comb:
            sc -= 12.0
        if "archie" in q_low and "idw" in comb:
            sc -= 12.0
        return sc

    def harvest(page_html: str):
        for cid, title, href in _parse_ocecomic_links(page_html):
            if cid in seen_cids:
                continue
            sc = score_series(title, href)
            if sc > 0:
                seen_cids.add(cid)
                candidates.append((sc, cid, title, href))

    # 1. Inspect homepage <form> first to discover exact on-site search route/param
    probe_urls = [
        (f"{base}/search", {"q": q}),
        (f"{base}/search", {"keyword": q}),
        (f"{base}/search", {"s": q}),
        (f"{base}/", {"s": q}),
        (f"{base}/search/{quote(q)}", None),
    ]
    try:
        home = _get(base, headers=hdrs, timeout=12)
        if home.status_code == 200 and not _is_cf_blocked(home):
            hsoup = BeautifulSoup(home.text, "html.parser")
            for form in hsoup.find_all("form"):
                inp = form.find("input", attrs={"name": True, "type": re.compile(r"^(?:text|search)$", re.I)})
                if not inp:
                    inp = form.find("input", attrs={"name": re.compile(r"(?:q|s|search|key)", re.I)})
                if inp and inp.get("name"):
                    action = urljoin(base + "/", form.get("action") or "/")
                    entry = (action, {inp["name"]: q})
                    if entry not in probe_urls:
                        probe_urls.insert(0, entry)
                    break
    except Exception:
        pass

    for url, params in probe_urls:
        try:
            r = _get(url, params=params, headers=hdrs, timeout=14)
            if r.status_code == 200 and not _is_cf_blocked(r):
                before = len(candidates)
                harvest(r.text)
                if len(candidates) > before:
                    break
        except Exception:
            continue

    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates


def _ocecomic_fetch_issue_pages(series: str, clean_issue: str, series_url: str = "") -> tuple[str, str, list[str], str]:
    """Return (source_label, issue_url, page_urls, err_note) from ocecomic.com."""
    tokens = _core_tokens(series)
    s_low = series.lower()
    direct_issue_hits: list[tuple[float, str, str]] = []
    series_hits: list[tuple[float, str, str, str]] = []
    seen_cids: set[str] = set()

    # 0. Explicit series/issue URL passed by caller
    if series_url.strip() and "ocecomic.com/comic/" in series_url.lower():
        m = re.search(r"https?://ocecomic\.com/comic/(\d+)(?:/([^/?#]+))?", series_url.strip())
        if m:
            cid, tail = m.group(1), m.group(2) or ""
            seen_cids.add(cid)
            if tail and re.fullmatch(r"\d+(?:\.\d+)?", tail) and _issue_matches(clean_issue, tail):
                direct_issue_hits.append((200.0, f"{series} #{clean_issue}", f"https://ocecomic.com/comic/{cid}/{tail}"))
            series_hits.append((150.0, cid, series, series_url.strip()))

    # 1. Direct OceComic on-site search (zero DDGS dependency)
    if not series_hits:
        for sc, cid, title, href in _ocecomic_direct_search(series):
            if cid not in seen_cids:
                seen_cids.add(cid)
                series_hits.append((sc, cid, title, href))

    # 2. Bing Web Search + DDGS fallback if on-site search missed
    if not series_hits:
        def score_text(text: str) -> float:
            low = text.lower()
            sc = sum(6.0 for tok in tokens if _token_in_text(tok, low))
            if "idw" in s_low and "archie" in low:
                sc -= 12.0
            if "archie" in s_low and "idw" in low:
                sc -= 12.0
            return sc

        for q in (
            f"site:ocecomic.com/comic {series.strip()} {clean_issue}",
            f"site:ocecomic.com/comic {series.strip()}",
        ):
            for h in _web_text_search(q, max_results=10):
                href = (h.get("href") or "").strip()
                t = (h.get("title") or "").strip()
                m = re.search(r"https?://ocecomic\.com/comic/(\d+)/([^/?#]+)", href)
                if not m:
                    continue
                cid, tail = m.group(1), m.group(2)
                sc = score_text(f"{t} {href}")
                if sc <= 0:
                    continue
                if re.fullmatch(r"\d+(?:\.\d+)?", tail) and _issue_matches(clean_issue, tail):
                    direct_issue_hits.append((sc + 5.0, t or f"{series} #{clean_issue}", f"https://ocecomic.com/comic/{cid}/{tail}"))
                if cid not in seen_cids:
                    seen_cids.add(cid)
                    series_hits.append((sc, cid, t or series, f"https://ocecomic.com/comic/{cid}/{tail}"))
            if direct_issue_hits or len(series_hits) >= 3:
                break

    direct_issue_hits.sort(key=lambda x: x[0], reverse=True)
    series_hits.sort(key=lambda x: x[0], reverse=True)

    for _, label, iurl in direct_issue_hits[:2]:
        try:
            ir = _get(iurl, headers={"Referer": "https://ocecomic.com/"}, timeout=20)
            if ir.status_code == 200 and not _is_cf_blocked(ir):
                pages = _extract_html_image_urls(ir.text, ir.url or iurl)
                if len(pages) >= 3:
                    return f"OceComic ({label})", iurl, pages, ""
        except Exception:
            continue

    for _, cid, stitle, surl in series_hits[:3]:
        direct_u = f"https://ocecomic.com/comic/{cid}/{clean_issue}"
        try:
            ir = _get(direct_u, headers={"Referer": surl}, timeout=20)
            if ir.status_code == 200 and not _is_cf_blocked(ir):
                pages = _extract_html_image_urls(ir.text, ir.url or direct_u)
                if len(pages) >= 3:
                    return f"OceComic ({stitle} #{clean_issue})", direct_u, pages, ""
        except Exception:
            pass

        try:
            sr = _get(surl, headers={"Referer": "https://ocecomic.com/"}, timeout=18)
            if sr.status_code == 200 and not _is_cf_blocked(sr):
                ssoup = BeautifulSoup(sr.text, "html.parser")
                for a in ssoup.select(f"a[href*='/comic/{cid}/']"):
                    ihref = urljoin("https://ocecomic.com/", a.get("href", ""))
                    if ihref.rstrip("/") == surl.rstrip("/"):
                        continue
                    it = " ".join(a.get_text(" ").split()).strip()
                    tail = ihref.rstrip("/").rsplit("/", 1)[-1]
                    if _issue_matches(clean_issue, it) or _issue_matches(clean_issue, tail):
                        ir = _get(ihref, headers={"Referer": surl}, timeout=20)
                        if ir.status_code == 200 and not _is_cf_blocked(ir):
                            pages = _extract_html_image_urls(ir.text, ir.url or ihref)
                            if len(pages) >= 3:
                                return f"OceComic ({it or stitle})", ihref, pages, ""
                        break
        except Exception:
            continue

    return "", "", [], f"Could not find '{series}' #{clean_issue} on ocecomic.com"


def _grabber_fetch_issue_pages(series: str, clean_issue: str, series_url: str = "") -> tuple[str, str, list[str], str]:
    s_low = series.lower()
    series_candidates: list[tuple[float, str, str]] = []

    if series_url.strip() and "grabber.zone/comics/" in series_url.lower():
        u = series_url.strip().split("#")[0].split("?")[0].rstrip("/") + "/"
        series_candidates.append((200.0, series, u))

    if "sonic" in s_low and ("idw" in s_low or not any(k in s_low for k in ("archie", "fleetway", "universe", "scrapnik", "bad guys", "imposter", "tangle", "fang", "metal legion"))):
        if not any(u.rstrip("/").endswith("/comics/sonic-idw") for _, _, u in series_candidates):
            series_candidates.append((100.0, "IDW Sonic The Hedgehog", "https://grabber.zone/comics/sonic-idw/"))

    try:
        r = _get(
            "https://grabber.zone/",
            params={"s": series.strip(), "post_type": "wp-manga"},
            headers={"Referer": "https://grabber.zone/"},
            timeout=18,
        )
        if r.status_code == 200 and not _is_cf_blocked(r):
            soup = BeautifulSoup(r.text, "html.parser")
            tokens = _core_tokens(series)
            seen_u = {u.rstrip("/") for _, _, u in series_candidates}
            for a in soup.select(".post-title a, .tab-thumb a, h3 a, h4 a, a[href*='/comics/']"):
                href = urljoin("https://grabber.zone/", a.get("href", "")).split("#")[0].split("?")[0]
                if not re.fullmatch(r"https?://grabber\.zone/comics/[^/?#]+/?", href):
                    continue
                if href.rstrip("/") in seen_u:
                    continue
                t = " ".join(a.get_text(" ").split()).strip() or a.get("title", "").strip()
                if not t:
                    continue
                t_low = t.lower()
                sc = sum(4.0 for tok in tokens if _token_in_text(tok, t_low))
                if "idw" in s_low and "idw" in t_low:
                    sc += 8.0
                if "archie" in s_low and "archie" in t_low:
                    sc += 8.0
                if "idw" in s_low and "archie" in t_low:
                    sc -= 10.0
                if "archie" in s_low and "idw" in t_low:
                    sc -= 10.0
                if sc > 0:
                    seen_u.add(href.rstrip("/"))
                    series_candidates.append((sc, t, href.rstrip("/") + "/"))
    except Exception as e:
        if not series_candidates:
            return "", "", [], f"Grabber Zone search error: {e}"

    if not series_candidates:
        return "", "", [], f"No matching series found on grabber.zone for '{series}'."

    series_candidates.sort(key=lambda x: x[0], reverse=True)

    for _, s_title, s_url in series_candidates[:3]:
        s_base = s_url.rstrip("/")
        try:
            sr = _get(s_url, headers={"Referer": "https://grabber.zone/"}, timeout=18)
            if sr.status_code != 200 or _is_cf_blocked(sr):
                continue
            chapters = []
            seen_ch = set()

            def collect_chapters(html_text: str):
                csoup = BeautifulSoup(html_text, "html.parser")
                for a in csoup.select("li.wp-manga-chapter a, .listing-chapters_wrap a, a[href*='/comics/']"):
                    raw_href = urljoin(s_url, a.get("href", "")).split("#")[0].split("?")[0]
                    ch_clean = raw_href.rstrip("/")
                    if ch_clean == s_base or not ch_clean.startswith(s_base + "/"):
                        continue
                    rel = ch_clean[len(s_base) + 1 :]
                    if not rel or rel.startswith(("ajax", "feed", "page")):
                        continue
                    if ch_clean in seen_ch:
                        continue
                    ct = " ".join(a.get_text(" ").split()).strip()
                    seen_ch.add(ch_clean)
                    chapters.append((ct, ch_clean + "/"))

            collect_chapters(sr.text)
            if not chapters:
                ar = _post(
                    s_base + "/ajax/chapters/",
                    headers={"Referer": s_url, "X-Requested-With": "XMLHttpRequest"},
                    timeout=15,
                )
                if ar.status_code == 200:
                    collect_chapters(ar.text)

            candidate_issue_urls = []
            for ct, ch_href in chapters:
                slug = ch_href.rstrip("/").rsplit("/", 1)[-1]
                if _issue_matches(clean_issue, ct) or _issue_matches(clean_issue, slug):
                    candidate_issue_urls.append((ct or f"{s_title} #{clean_issue}", ch_href))

            if not candidate_issue_urls and s_base.endswith("/comics/sonic-idw") and clean_issue.isdigit():
                n_int = int(clean_issue)
                for slug in (f"sonic-the-hedgehog-{n_int:02d}", f"sonic-the-hedgehog-{n_int}", f"issue-{n_int:02d}"):
                    candidate_issue_urls.append((f"IDW Sonic #{n_int}", f"{s_base}/{slug}/"))

            for matched_title, matched_url in candidate_issue_urls[:3]:
                ir = _get(matched_url, headers={"Referer": s_url}, timeout=20)
                if ir.status_code == 200 and not _is_cf_blocked(ir):
                    pages = _extract_html_image_urls(
                        ir.text,
                        ir.url or matched_url,
                        container_selectors=(".reading-content", ".read-container", ".page-break"),
                    )
                    if pages:
                        return f"Grabber Zone ({matched_title})", matched_url, pages, ""
        except Exception:
            continue

    return "", "", [], f"Could not find issue #{clean_issue} for '{series}' on grabber.zone."


def _readallcomics_fetch_issue_pages(series: str, clean_issue: str) -> tuple[str, str, list[str], str]:
    tokens = _core_tokens(series)
    s_low = series.lower()
    category_urls: list[tuple[float, str, str]] = []
    direct_issue_urls: list[tuple[float, str, str]] = []

    def score_cat(title: str, href: str) -> float:
        comb = f"{title} {href}".lower()
        sc = sum(5.0 for tok in tokens if _token_in_text(tok, comb))
        if "idw" in s_low and "archie" in comb:
            sc -= 10.0
        if "archie" in s_low and "idw" in comb:
            sc -= 10.0
        return sc

    try:
        r = _get(
            "https://readallcomics.com/",
            params={"story": series.strip(), "s": "", "type": "comic"},
            headers={"Referer": "https://readallcomics.com/"},
            timeout=15,
        )
        if r.status_code == 200 and not _is_cf_blocked(r):
            soup = BeautifulSoup(r.text, "html.parser")
            seen_u = set()
            for a in soup.select("ul.list-story a, a[href*='/category/']"):
                href = urljoin("https://readallcomics.com/", a.get("href", ""))
                if "readallcomics.com/category/" not in href or href in seen_u:
                    continue
                t = " ".join(a.get_text(" ").split()).strip() or a.get("title", "").strip()
                sc = score_cat(t, href)
                if sc > 0:
                    seen_u.add(href)
                    category_urls.append((sc, t, href))
    except Exception:
        pass

    if not category_urls:
        seen_u = set()
        for h in _web_text_search(f"site:readallcomics.com {series.strip()} {clean_issue}", max_results=8):
            href = (h.get("href") or "").strip()
            t = (h.get("title") or "").strip()
            if "readallcomics.com/" not in href or href in seen_u:
                continue
            seen_u.add(href)
            if "/category/" in href:
                sc = score_cat(t, href)
                if sc > 0:
                    category_urls.append((sc, t, href))
            else:
                comb = f"{t} {href}".lower()
                if _issue_matches(clean_issue, comb):
                    sc = score_cat(t, href)
                    if sc > 0:
                        direct_issue_urls.append((sc, t, href))

    category_urls.sort(key=lambda x: x[0], reverse=True)
    direct_issue_urls.sort(key=lambda x: x[0], reverse=True)

    for _, ititle, iurl in direct_issue_urls[:2]:
        try:
            ir = _get(iurl, headers={"Referer": "https://readallcomics.com/"}, timeout=18)
            if ir.status_code == 200 and not _is_cf_blocked(ir):
                pages = _extract_html_image_urls(ir.text, ir.url or iurl, container_selectors=("center", ".entry-content", "article"))
                if len(pages) >= 3:
                    return f"ReadAllComics ({ititle})", iurl, pages, ""
        except Exception:
            continue

    for _, ctitle, curl in category_urls[:2]:
        try:
            cr = _get(curl, headers={"Referer": "https://readallcomics.com/"}, timeout=15)
            if cr.status_code != 200 or _is_cf_blocked(cr):
                continue
            csoup = BeautifulSoup(cr.text, "html.parser")
            for a in csoup.select("ul.list-story a, .list-story a"):
                ihref = urljoin("https://readallcomics.com/", a.get("href", ""))
                if "/category/" in ihref or "readallcomics.com/" not in ihref:
                    continue
                it = " ".join(a.get_text(" ").split()).strip()
                if _issue_matches(clean_issue, it) or _issue_matches(clean_issue, ihref.rstrip("/").rsplit("/", 1)[-1]):
                    ir = _get(ihref, headers={"Referer": curl}, timeout=18)
                    if ir.status_code == 200 and not _is_cf_blocked(ir):
                        pages = _extract_html_image_urls(ir.text, ir.url or ihref, container_selectors=("center", ".entry-content", "article"))
                        if pages:
                            return f"ReadAllComics ({it or ctitle})", ihref, pages, ""
                    break
        except Exception:
            continue

    return "", "", [], "ReadAllComics blocked or missing"


# -------------------- MULTI-SOURCE MANGA HELPERS --------------------

def _mangadex_fetch_chapter_urls(title: str, clean_ch: str, lang: str) -> tuple[str, list[str], str]:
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
        return "", [], "not found on MangaDex"

    scored = []
    for m in candidates:
        sc, disp = _score_manga_match(title, m)
        scored.append((sc, disp, m))
    scored.sort(key=lambda x: x[0], reverse=True)

    best_score = scored[0][0]
    if best_score < 0.70:
        return "", [], "no close title match on MangaDex"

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
        reason = "external publisher links only" if saw_external else "chapter not hosted on MangaDex"
        return "", [], reason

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
        return "", [], "MangaDex@Home returned empty file list"

    suffix = f" - {chap_title}" if chap_title else ""
    urls = [f"{base_url}/{quality_path}/{ch_hash}/{f}" for f in files]
    return f"{chosen_manga_title} Ch. {clean_ch}{suffix} [MangaDex]", urls, ""


def _nyora_fetch_chapter_urls(title: str, clean_ch: str) -> tuple[str, list[str], str, str]:
    if nyora_sdk is None:
        return "", [], "", "nyora package not installed"

    last_err = "no matching Nyora source returned pages"
    for endpoint in NYORA_ENDPOINTS:
        try:
            with nyora_sdk.Nyora(base_url=endpoint, timeout=22.0) as client:
                groups = client.manga.global_search(title.strip())
                scored_hits = []
                for grp in groups or []:
                    src = getattr(grp, "source", None)
                    src_id = getattr(src, "id", "") or ""
                    src_name = getattr(src, "name", src_id) or "Nyora"
                    if "mangadex" in src_id.lower():
                        continue
                    for entry in getattr(grp, "entries", []) or []:
                        etitle = getattr(entry, "title", "") or ""
                        eurl = getattr(entry, "url", "") or ""
                        sc = _title_similarity(title, etitle)
                        if sc >= 0.72 and eurl:
                            scored_hits.append((sc, src_id, src_name, etitle, eurl))

                scored_hits.sort(key=lambda x: x[0], reverse=True)
                for _, src_id, src_name, etitle, eurl in scored_hits[:4]:
                    try:
                        details = client.manga.details(src_id, eurl)
                        chapters = getattr(details, "chapters", []) or []
                        target_ch = None
                        for ch in chapters:
                            ch_num = getattr(ch, "number", None)
                            ch_title = str(getattr(ch, "title", "") or "")
                            if ch_num is not None:
                                ch_num_str = str(int(ch_num)) if float(ch_num).is_integer() else str(ch_num)
                                if ch_num_str == clean_ch:
                                    target_ch = ch
                                    break
                            if _issue_matches(clean_ch, ch_title):
                                target_ch = ch
                                break
                        if not target_ch:
                            continue
                        pages = client.manga.pages(
                            src_id,
                            getattr(target_ch, "url", ""),
                            branch=getattr(target_ch, "branch", None),
                        )
                        urls = [getattr(p, "url", "") for p in (pages or []) if getattr(p, "url", "")]
                        if urls:
                            referer = ""
                            first_p = pages[0]
                            headers_attr = getattr(first_p, "headers", None)
                            if isinstance(headers_attr, dict):
                                referer = headers_attr.get("Referer") or headers_attr.get("referer") or ""
                            return f"{etitle} Ch. {clean_ch} [Nyora/{src_name}]", urls, referer, ""
                    except Exception:
                        continue
        except Exception as e:
            last_err = f"Nyora ({endpoint}): {e}"
            continue

    return "", [], "", last_err


def _weebcentral_fetch_chapter_urls(title: str, clean_ch: str) -> tuple[str, list[str], str, str]:
    base = "https://weebcentral.com"
    try:
        sr = _get(
            f"{base}/search/data",
            params={
                "text": title.strip(),
                "sort": "Best Match",
                "order": "Descending",
                "official": "Any",
                "anime": "Any",
                "adult": "Any",
                "display_mode": "Full Display",
            },
            headers={"Referer": f"{base}/search", "HX-Request": "true"},
            timeout=18,
        )
        if sr.status_code != 200 or _is_cf_blocked(sr):
            return "", [], "", f"WeebCentral search returned HTTP {sr.status_code}"

        soup = BeautifulSoup(sr.text, "html.parser")
        candidates = []
        seen_ids = set()
        for a in soup.select("a[href*='/series/']"):
            href = urljoin(base, a.get("href", ""))
            m = re.search(r"/series/([^/?#]+)", href)
            if not m:
                continue
            sid = m.group(1)
            if sid in seen_ids:
                continue
            t = " ".join(a.get_text(" ").split()).strip()
            if not t:
                img = a.find("img")
                if img and img.get("alt"):
                    t = re.sub(r"\s*cover$", "", img["alt"].strip(), flags=re.I)
            if not t:
                continue
            sc = _title_similarity(title, t)
            if sc >= 0.72:
                seen_ids.add(sid)
                candidates.append((sc, sid, t, href))

        if not candidates:
            return "", [], "", f"No close title match on WeebCentral for '{title}'"

        candidates.sort(key=lambda x: x[0], reverse=True)
        for _, sid, mtitle, murl in candidates[:2]:
            cr = _get(
                f"{base}/series/{sid}/full-chapter-list",
                headers={"Referer": murl, "HX-Request": "true"},
                timeout=18,
            )
            if cr.status_code != 200 or _is_cf_blocked(cr):
                continue
            csoup = BeautifulSoup(cr.text, "html.parser")
            chap_id = ""
            chap_label = ""
            for a in csoup.select("a[href*='/chapters/']"):
                ch_href = urljoin(base, a.get("href", ""))
                cm = re.search(r"/chapters/([^/?#]+)", ch_href)
                if not cm:
                    continue
                ct = " ".join(a.get_text(" ").split()).strip()
                if _issue_matches(clean_ch, ct):
                    chap_id = cm.group(1)
                    chap_label = ct
                    break
            if not chap_id:
                continue

            ir = _get(
                f"{base}/chapters/{chap_id}/images",
                params={"is_prev": "False", "current_page": "1", "reading_style": "long_strip"},
                headers={"Referer": f"{base}/chapters/{chap_id}", "HX-Request": "true"},
                timeout=18,
            )
            if ir.status_code != 200 or _is_cf_blocked(ir):
                continue
            urls = _extract_html_image_urls(ir.text, f"{base}/chapters/{chap_id}")
            if urls:
                label = chap_label or f"Ch. {clean_ch}"
                return f"{mtitle} ({label}) [WeebCentral]", urls, f"{base}/chapters/{chap_id}", ""
    except Exception as e:
        return "", [], "", f"WeebCentral error: {e}"

    return "", [], "", f"Ch. {clean_ch} not found on WeebCentral for '{title}'"


# -------------------- MCP TOOLS --------------------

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
def fetch_webpage(url: str) -> str:
    """Fetch clean readable text from a public webpage URL. Uses subreddit-verified Arctic Shift + PullPush archive APIs for Reddit threads (with title-slug recovery), Jikan v4 API for MyAnimeList pages, and Wayback Machine fallback for other blocked pages."""
    target = url.strip()
    low = target.lower()

    if "reddit.com" in low or "redd.it/" in low:
        reddit_text = _fetch_reddit_thread_text(target)
        if reddit_text:
            return reddit_text

    if "myanimelist.net/" in low:
        mal_text = _fetch_mal_jikan_text(target)
        if mal_text:
            return mal_text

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

    return f"Could not retrieve {target} directly and no archive snapshot was found."


@mcp.tool()
def fetch_wiki_images(
    wiki: str,
    query: str = "",
    index: int = 0,
    count: int = 1,
    filename: str = "",
) -> list:
    """Search a Fandom wiki for official character renders, covers, or images and display them visually (ranked by filename relevance). Pass exact `filename` (e.g. 'IDW36Shadow&Rouge.jpg') to fetch a specific file directly, or browse results with `index` and `count` (1-3)."""
    sub = _clean_wiki(wiki)
    api = f"https://{sub}.fandom.com/api.php"
    num = min(max(1, count), 3)

    if filename.strip():
        fn = filename.strip()
        if not fn.lower().startswith("file:"):
            fn = f"File:{fn}"
        resp = _get(
            api,
            params={
                "action": "query",
                "titles": fn,
                "prop": "imageinfo",
                "iiprop": "url",
                "format": "json",
            },
        )
        data = _safe_json(resp, f"{sub}.fandom.com")
        if "error" in data:
            return [data["error"]]
        for p in data.get("query", {}).get("pages", {}).values():
            raw_u = next(iter(p.get("imageinfo", [])), {}).get("url", "")
            if raw_u:
                clean_u, _, _ = raw_u.partition("/revision/")
                img = _download_image(
                    clean_u,
                    headers={"Referer": f"https://{sub}.fandom.com/", "Accept": "image/*,*/*"},
                    max_dim=1400,
                )
                if img:
                    return [f"Fetched {p.get('title', fn)} from {sub}.fandom.com: {clean_u}", img]
                return [f"Found {clean_u} on {sub}.fandom.com, but image download failed."]
        return [f"File '{filename}' not found on {sub}.fandom.com."]

    resp = _get(
        api,
        params={
            "action": "query",
            "generator": "search",
            "gsrsearch": f"File:{query}",
            "gsrnamespace": 6,
            "gsrlimit": 15,
            "prop": "imageinfo",
            "iiprop": "url",
            "format": "json",
        },
    )
    data = _safe_json(resp, f"{sub}.fandom.com")
    if "error" in data:
        return [data["error"]]

    tokens = _core_tokens(query)
    raw_items = []
    for p in data.get("query", {}).get("pages", {}).values():
        first_ii = next(iter(p.get("imageinfo", [])), {})
        raw_u = first_ii.get("url", "")
        if raw_u:
            clean_u, _, _ = raw_u.partition("/revision/")
            if not clean_u.lower().endswith(SKIP_EXTS):
                t = p.get("title", "File:Unknown")
                t_low = t.lower()
                tok_score = sum((6 if tok.isdigit() else 4) for tok in tokens if _token_in_text(tok, t_low))
                mw_rank = int(p.get("index", 999))
                raw_items.append((tok_score, -mw_rank, t, clean_u))

    if not raw_items:
        return [f"No raster wiki images found for '{query}' on {sub}.fandom.com"]

    raw_items.sort(key=lambda x: (x[0], x[1]), reverse=True)
    items = [(t, u) for _, _, t, u in raw_items]

    start = min(max(0, index), len(items) - 1)
    images = []
    shown = []
    for idx in range(start, len(items)):
        t, u = items[idx]
        img = _download_image(
            u,
            headers={"Referer": f"https://{sub}.fandom.com/", "Accept": "image/*,*/*"},
            max_dim=1400,
        )
        if img:
            images.append(img)
            shown.append(f"[{idx}] {t}")
            if len(images) >= num:
                break

    listing = "\n".join(f"[{i}] {t} -> {u}" for i, (t, u) in enumerate(items[:10]))
    if not images:
        return [f"Wiki blocked image download. Ranked files:\n{listing}"]

    header = (
        f"Found {len(items)} wiki images on {sub}.fandom.com. Showing: {', '.join(shown)}\n"
        f"Ranked files (pass index=N or filename='...' to pick any):\n{listing}"
    )
    return [header, *images]


@mcp.tool()
def search_reference_images(query: str, index: int = 0) -> list:
    """Search AniList (both name orders + series media) and Safebooru for ANIME/MANGA character art & portraits. For Western comics or video game characters, prefer fetch_wiki_images or search_game_screenshots."""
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
def search_game_screenshots(
    query: str,
    source: str = "auto",
    subreddit: str = "",
    index: int = 0,
    count: int = 3,
) -> list:
    """Search for IN-GAME screenshots, boss fights, cutscene frames, dialogue boxes, and hubworld captures across direct YouTube search, Arctic Shift Reddit archive, and Bing Images with strict query-term filtering (excludes posters, renders, and boorus). `source` can be 'auto', 'reddit', 'youtube', or 'web'. Optionally set `subreddit` (e.g. 'SonicTheHedgehog')."""
    num = min(max(1, count), 4)
    src = source.strip().lower() or "auto"
    q_clean = query.strip()
    q_low = q_clean.lower()
    tokens = _core_tokens(q_clean)
    scored_pool: list[tuple[int, dict]] = []
    seen_imgs: set[str] = set()

    def score_and_add(item: dict, bonus: int = 0):
        u = item.get("image") or ""
        if not u or u in seen_imgs:
            return
        sc = _score_screenshot_result(item, q_low, tokens)
        if sc is not None:
            seen_imgs.add(u)
            scored_pool.append((sc + bonus, item))

    # 1. Reddit posts & galleries (via Arctic Shift + Bing site:reddit.com)
    if src in ("auto", "reddit") or subreddit.strip():
        for r_item in _search_reddit_screenshots(q_clean, subreddit=subreddit):
            score_and_add(r_item, bonus=3)

    # 2. Direct YouTube search thumbnails (cutscenes / boss fights / hub dialogue)
    if src in ("auto", "youtube"):
        yt_vids = _search_youtube_videos(q_clean, max_results=6)
        for v in yt_vids:
            vid = v["id"]
            score_and_add({
                "title": f"[YouTube] {v['title']}" + (f" ({v['duration']})" if v.get("duration") else ""),
                "image": f"https://i.ytimg.com/vi/{vid}/maxresdefault.jpg",
                "thumbnail": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                "url": v["url"],
                "width": 1280,
                "height": 720,
                "referer": "https://www.youtube.com/",
                "source_tag": "YouTube",
            }, bonus=2)

    # 3. Bing Images primary + DDGS fallback
    if src in ("auto", "web"):
        has_cap_word = any(k in q_low for k in ("screenshot", "cutscene", "dialogue", "gameplay", "still"))
        search_q = q_clean if has_cap_word else f"{q_clean} screenshot"
        for item in _web_image_search(search_q, max_results=30):
            score_and_add({
                "title": item.get("title", "Web Screenshot"),
                "image": item.get("image", ""),
                "thumbnail": item.get("thumbnail", ""),
                "url": item.get("url", item.get("image", "")),
                "width": item.get("width", 0),
                "height": item.get("height", 0),
                "source_tag": "Web",
            })

    scored_pool.sort(key=lambda x: x[0], reverse=True)
    candidates = [item for _, item in scored_pool]

    if not candidates:
        return [
            f"No high-confidence in-game screenshots matched '{query}' (source={src}). "
            f"Try fetch_youtube_frames with '{query}' to pull frames directly from cutscene/boss videos."
        ]

    start = min(max(0, index), len(candidates) - 1)
    images = []
    shown_meta = []
    next_idx = start

    for idx in range(start, len(candidates)):
        next_idx = idx + 1
        item = candidates[idx]
        hdrs = {"Referer": item["referer"], "Accept": "image/*,*/*"} if item.get("referer") else None
        img = _download_image(
            item.get("image", ""),
            headers=hdrs,
            max_dim=1400,
            min_dim=160,
            reject_banners=True,
            timeout=15,
        )
        used_u = item.get("image", "")
        if not img and item.get("thumbnail"):
            img = _download_image(
                item["thumbnail"],
                headers=hdrs,
                max_dim=1400,
                min_dim=160,
                reject_banners=True,
                timeout=15,
            )
            used_u = item["thumbnail"]
        if img:
            images.append(img)
            shown_meta.append(f"[{idx}] {item.get('title', 'Screenshot')} | source: {item.get('url', used_u)}")
            if len(images) >= num:
                break

    if not images:
        urls = [c.get("image", "") for c in candidates[:6] if c.get("image")]
        return [f"Found screenshot links for '{query}' but downloads failed. URLs: " + ", ".join(urls)]

    upcoming = [f"[{j}] {candidates[j].get('title', 'Screenshot')}" for j in range(next_idx, min(len(candidates), next_idx + 5))]
    remaining = len(candidates) - next_idx
    nav = f" Call again with index={next_idx} for more ({remaining} left)." if remaining > 0 else ""
    extra = ("\nMore matches:\n" + "\n".join(upcoming)) if upcoming else ""
    header = (
        f"Screenshots for '{query}' (source={src}, showing {len(images)}):{nav}\n"
        + "\n".join(shown_meta)
        + extra
        + "\nTip: pass any YouTube URL above to fetch_youtube_frames to scrub exact cutscene timestamps."
    )
    return [header, *images]


@mcp.tool()
def fetch_youtube_frames(
    query_or_url: str,
    timestamp: str = "",
    count: int = 4,
    video_index: int = 0,
) -> list:
    """Pull actual IN-VIDEO frames from a YouTube cutscene, boss fight, dialogue compilation, or gameplay video (accepts either a YouTube URL/ID OR a search query via direct YouTube search). Default mode returns the HD thumbnail + 3 in-video frames plus any timestamped chapter list from the video description. Pass `timestamp` (e.g. '4:12' or '252') to crop consecutive frames right around that exact moment via YouTube's storyboard sheet."""
    num = min(max(1, count), 4)
    vid = _extract_youtube_id(query_or_url)
    search_list = []

    if not vid:
        search_list = _search_youtube_videos(query_or_url, max_results=6)
        if not search_list:
            return [f"No YouTube videos found for '{query_or_url}'."]
        pick = search_list[min(max(0, video_index), len(search_list) - 1)]
        vid = pick["id"]
        fallback_title = pick["title"]
    else:
        fallback_title = f"YouTube Video ({vid})"

    meta = _fetch_yt_player_meta(vid)
    title = meta["title"] or fallback_title
    duration_str = _fmt_sec(meta["duration_sec"]) if meta["duration_sec"] else "unknown length"
    target_sec = _parse_timestamp_sec(timestamp)

    frames: list[tuple[str, Image]] = []
    mode_note = ""

    if target_sec is not None:
        frames = _extract_yt_storyboard_frames(
            meta["storyboard_spec"],
            meta["duration_sec"],
            target_sec=target_sec,
            count=num,
        )
        if frames:
            mode_note = f"Storyboard frames around {timestamp} ({_fmt_sec(target_sec)})"
        else:
            frames = _fetch_yt_cdn_frames(vid, max_count=num)
            mode_note = f"Storyboard unavailable for {vid}; showing CDN key frames instead"
    else:
        frames = _fetch_yt_cdn_frames(vid, max_count=num)
        mode_note = "Thumbnail + auto-generated in-video frames (~25%, ~50%, ~75%)"
        if len(frames) < 2 and meta["storyboard_spec"]:
            sb_frames = _extract_yt_storyboard_frames(
                meta["storyboard_spec"],
                meta["duration_sec"],
                target_sec=None,
                count=num,
            )
            if sb_frames:
                frames = sb_frames
                mode_note = "Evenly spaced storyboard frames"

    if not frames:
        return [f"Could not extract frames for YouTube video https://www.youtube.com/watch?v={vid}."]

    lines = [
        f"YouTube: {title} ({duration_str})",
        f"URL: https://www.youtube.com/watch?v={vid}",
        f"Frames ({mode_note}): " + ", ".join(lbl for lbl, _ in frames),
    ]
    if meta["chapters"]:
        lines.append("Timestamps/chapters in description (pass any to `timestamp` to inspect that moment):")
        lines.extend("  " + c for c in meta["chapters"])
    elif target_sec is None and meta["storyboard_spec"]:
        lines.append("Tip: pass `timestamp='1:30'` (or any M:SS) to scrub to a specific cutscene moment.")

    if search_list and len(search_list) > 1:
        lines.append("Other matching videos (pass `video_index=N` to switch):")
        for idx, v in enumerate(search_list):
            dur = f" ({v['duration']})" if v.get("duration") else ""
            lines.append(f"  [{idx}] {v['title']}{dur} -> {v['url']}")

    return ["\n".join(lines), *[img for _, img in frames]]


@mcp.tool()
def read_comic_issue(
    series: str,
    issue: str,
    page_start: int = 1,
    count: int = 4,
    source: str = "auto",
    series_url: str = "",
) -> list:
    """Read FULL consecutive pages of a Western comic book issue directly from real comic reader sites (OceComic direct on-site search for Image/Invincible/Marvel/DC/Archie; Grabber Zone for Sonic IDW/Archie/tie-ins; ReadAllComics fallback). Paginate with `page_start` (max 5 pages per call). `source` can be 'auto', 'ocecomic', 'grabber', or 'readallcomics'. Optionally pass `series_url` if you already know the OceComic or Grabber Zone series URL."""
    clean_num = _clean_issue_num(issue)
    num = min(max(1, count), 5)
    src = source.strip().lower() or "auto"
    s_low = series.lower()

    if series_url.strip():
        if "ocecomic.com" in series_url.lower():
            order = ["ocecomic"]
        elif "grabber.zone" in series_url.lower():
            order = ["grabber"]
        else:
            order = ["ocecomic", "grabber", "readallcomics"]
    elif src in ("ocecomic", "grabber", "readallcomics"):
        order = [src]
    else:
        order = ["grabber", "ocecomic", "readallcomics"] if "sonic" in s_low else ["ocecomic", "readallcomics", "grabber"]

    errors = []
    for backend in order:
        if backend == "grabber":
            label, issue_url, page_urls, err = _grabber_fetch_issue_pages(series, clean_num, series_url=series_url)
        elif backend == "ocecomic":
            label, issue_url, page_urls, err = _ocecomic_fetch_issue_pages(series, clean_num, series_url=series_url)
        else:
            label, issue_url, page_urls, err = _readallcomics_fetch_issue_pages(series, clean_num)

        if page_urls:
            images, loaded, next_idx = _download_page_batch(
                page_urls,
                page_start=page_start,
                count=num,
                referer=issue_url,
                min_dim=280,
            )
            if images:
                total = len(page_urls)
                next_hint = (
                    f" Call again with page_start={next_idx + 1} for the next pages."
                    if next_idx < total
                    else " (End of issue.)"
                )
                header = (
                    f"{label} | Source: {issue_url}\n"
                    f"Showing page(s) {', '.join(loaded)} of {total}.{next_hint}"
                )
                return [header, *images]
            errors.append(f"{label} found {len(page_urls)} pages at {issue_url} but image download failed")
        elif err:
            errors.append(err)

    return [
        f"Could not read '{series}' #{clean_num} directly ({'; '.join(errors)}). "
        f"If you find an ocecomic.com or reader URL via web search, pass it to fetch_page_images or read_comic_issue(series_url=...)."
    ]


@mcp.tool()
def fetch_manga_chapter_pages(
    title: str,
    chapter: str,
    page_start: int = 1,
    count: int = 4,
    language: str = "en",
) -> list:
    """Read FULL consecutive manga pages directly from a specific chapter using a 3-tier multi-source engine (MangaDex -> Nyora Cloud -> WeebCentral) covering both scanlations and licensed Shonen Jump/Viz/Webtoon titles. Uses strict title matching to avoid wrong series. Paginate with `page_start` (max 5 pages per call; Chapter 1 / volume rips often have 1-3 cover/credit pages at the start)."""
    clean_ch = _clean_issue_num(chapter)
    lang = language.strip().lower() or "en"
    num = min(max(1, count), 5)
    notes = []

    md_label, md_urls, md_err = _mangadex_fetch_chapter_urls(title, clean_ch, lang)
    if md_urls:
        images, loaded, next_idx = _download_page_batch(
            md_urls,
            page_start=page_start,
            count=num,
            impersonate=None,
            min_dim=200,
            extra_headers=API_UA,
        )
        if images:
            total = len(md_urls)
            next_hint = f" Call again with page_start={next_idx + 1} for the next pages." if next_idx < total else " (End of chapter.)"
            return [f"{md_label} | Showing page(s) {', '.join(loaded)} of {total}.{next_hint}", *images]
        notes.append("MangaDex page download failed")
    elif md_err:
        notes.append(f"MangaDex: {md_err}")

    ny_label, ny_urls, ny_ref, ny_err = _nyora_fetch_chapter_urls(title, clean_ch)
    if ny_urls:
        images, loaded, next_idx = _download_page_batch(
            ny_urls,
            page_start=page_start,
            count=num,
            referer=ny_ref,
            min_dim=200,
        )
        if images:
            total = len(ny_urls)
            next_hint = f" Call again with page_start={next_idx + 1} for the next pages." if next_idx < total else " (End of chapter.)"
            return [f"{ny_label} | Showing page(s) {', '.join(loaded)} of {total}.{next_hint}", *images]
        notes.append("Nyora found pages but image download failed")
    elif ny_err:
        notes.append(f"Nyora: {ny_err}")

    wc_label, wc_urls, wc_ref, wc_err = _weebcentral_fetch_chapter_urls(title, clean_ch)
    if wc_urls:
        images, loaded, next_idx = _download_page_batch(
            wc_urls,
            page_start=page_start,
            count=num,
            referer=wc_ref,
            min_dim=200,
        )
        if images:
            total = len(wc_urls)
            next_hint = f" Call again with page_start={next_idx + 1} for the next pages." if next_idx < total else " (End of chapter.)"
            return [f"{wc_label} | Showing page(s) {', '.join(loaded)} of {total}.{next_hint}", *images]
        notes.append("WeebCentral found pages but image download failed")
    elif wc_err:
        notes.append(f"WeebCentral: {wc_err}")

    return [
        f"Could not load '{title}' Ch. {clean_ch} across MangaDex, Nyora, or WeebCentral ({'; '.join(notes)}). "
        f"Try the official Japanese/English title, or find a chapter URL via web search and pass it to fetch_page_images."
    ]


@mcp.tool()
def fetch_page_images(url: str, page_start: int = 1, count: int = 4) -> list:
    """Extract and visually display consecutive images from ANY webpage URL (OceComic, Grabber Zone, Reddit posts/galleries via Arctic Shift, YouTube video URLs, gaming articles like GamesRadar/IGN, Fandom wiki pages, etc.)."""
    target = url.strip()
    num = min(max(1, count), 5)
    parsed = urlparse(target)
    host = parsed.netloc.lower()

    if "youtube.com" in host or "youtu.be" in host:
        return fetch_youtube_frames(target, count=min(num, 4))

    urls = []
    referer = target
    source_kind = host or "webpage"
    use_mobile = "batcave.biz" in host

    if "reddit.com" in host or "redd.it" in host:
        urls = _fetch_reddit_url_images(target)
        source_kind = "Reddit post/gallery"
        referer = "https://www.reddit.com/"

    elif host.endswith(".fandom.com") and "/wiki/" in parsed.path:
        sub = host.split(".")[0]
        raw_title = unquote(parsed.path.split("/wiki/", 1)[1]).split("#")[0].replace("_", " ").strip()
        wiki_items = _wiki_images_from_pages(sub, [raw_title])
        urls = [w["image"] for w in wiki_items]
        referer = f"https://{sub}.fandom.com/"
        source_kind = f"{sub}.fandom.com ({raw_title})"

    elif parsed.path.lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".avif")):
        urls = [target]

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
                    f"Could not load {target} (HTTP {r.status_code} or Cloudflare block on server IP). "
                    "Try read_comic_issue, search_game_screenshots, fetch_youtube_frames, or a non-Cloudflare URL."
                ]
            selectors = ()
            if "grabber.zone" in host:
                selectors = (".reading-content", ".read-container", ".page-break")
            elif "readallcomics.com" in host:
                selectors = ("center", ".entry-content", "article")
            script_urls = _extract_script_image_urls(r.text, r.url or target)
            html_urls = _extract_html_image_urls(r.text, r.url or target, container_selectors=selectors)
            if "batcave.biz" in host or (not selectors and len(script_urls) >= 3 and len(html_urls) < 3):
                urls = script_urls or html_urls
            else:
                urls = html_urls or script_urls
        except Exception as e:
            return [f"Failed to fetch {target}: {e}"]

    if not urls:
        return [f"No images found on {target}. Try search_game_screenshots or fetch_youtube_frames instead."]

    images, loaded, next_idx = _download_page_batch(
        urls,
        page_start=page_start,
        count=num,
        referer=referer,
        min_dim=200,
        extra_headers=(MOBILE_UA if use_mobile else UA),
    )

    if not images:
        return [
            f"Found {len(urls)} image URLs on {source_kind}, but none downloaded cleanly. Sample URLs: " + ", ".join(urls[:5])
        ]

    total = len(urls)
    next_hint = f" Call again with page_start={next_idx + 1} for the next images." if next_idx < total else " (Reached end of extracted images.)"
    header = f"Extracted from {source_kind} ({total} candidate images) | Showing item(s) {', '.join(loaded)}.{next_hint}"
    return [header, *images]


@mcp.tool()
def find_comic_panels(
    query: str,
    index: int = 0,
    count: int = 2,
    wiki: str = "",
    page_title: str = "",
) -> list:
    """Secondary panel search for single loose comic/manga panels via Bing Images or Fandom galleries. For full consecutive comic issues use read_comic_issue; for manga chapters use fetch_manga_chapter_pages; for game/cutscene screenshots use search_game_screenshots or fetch_youtube_frames."""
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
            else f"{_clean_wiki(wiki)}.fandom.com caption-matched panels"
        )
    else:
        tokens = _core_tokens(q_clean)
        has_media_word = any(k in q_low for k in ("comic", "manga", "panel", "page", "issue", "chapter"))
        search_q = q_clean if has_media_word else f"{q_clean} comic panel"
        raw_results = _web_image_search(search_q, max_results=30)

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
            f"Use read_comic_issue for Western comics, fetch_manga_chapter_pages for manga, or search_game_screenshots for game captures."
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
            cap = f" — {item['caption']}" if item.get("caption") else ""
            shown_meta.append(
                f"[{idx}] {item.get('title', 'Untitled')}{cap} | source: {item.get('url', used_url)}"
            )
            if len(images) >= num:
                break

    if not images:
        urls = [r.get("image", "") for r in candidates[:6] if r.get("image")]
        return [f"Found panel matches for '{query}' but image downloads were blocked. URLs: " + ", ".join(urls)]

    upcoming = []
    for j in range(next_idx, min(len(candidates), next_idx + 6)):
        c = candidates[j]
        cap = f" — {c['caption']}" if c.get("caption") else ""
        upcoming.append(f"[{j}] {c.get('title', 'Untitled')}{cap}")

    remaining = len(candidates) - next_idx
    nav_hint = f" Call again with index=N to jump directly ({remaining} left)." if remaining > 0 else ""
    extra = ("\nNext ranked panels:\n" + "\n".join(upcoming)) if upcoming else ""
    header = (
        f"Panel matches for '{query}' via {mode_label} (showing {len(images)}):{nav_hint}\n"
        + "\n".join(shown_meta)
        + extra
    )
    return [header, *images]


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
