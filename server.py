import os
import io
import re
import json
import html
from difflib import SequenceMatcher
from urllib.parse import urlparse, urlunparse, urlencode, urljoin, unquote, parse_qs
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
BLOCKED_SCREENSHOT_HOSTS = (
    "amazon.", "ebay.", "walmart.", "target.", "aliexpress.", "etsy.",
    "redbubble.", "shutterstock.", "gettyimages.", "alamy.", "istockphoto.",
    "teacherspayteachers.", "worksheet", "pinterest.com/pin/create",
    "bestbuy.", "gamestop.", "mercari.", "poshmark.", "teespring.",
)
PREFERRED_SCREENSHOT_HOSTS = (
    "i.redd.it", "preview.redd.it", "reddit.com", "i.ytimg.com", "ytimg.com",
    "steamuserimages", "steamcommunity.com", "imgur.com", "gamesradar.com",
    "ign.com", "kotaku.com", "eurogamer.net", "mobygames.com", "gematsu.com",
    "nintendolife.com", "pushsquare.com", "polygon.com", "thegamer.com",
    "screenrant.com", "dexerto.com", "pcgamer.com", "gameinformer.com",
    "fandom.com", "wikia.nocookie.net", "sonicstadium.org", "segabits.com",
    "destructoid.com", "gamespot.com", "rockpapershotgun.com",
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
        if img:
            images.append(img)
            loaded.append(str(idx + 1))
            if len(images) >= count:
                break
        if attempts >= 20:
            break
    return images, loaded, next_idx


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


# -------------------- REDDIT + YOUTUBE + GAME SCREENSHOT HELPERS --------------------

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
            r = _get(r_url, headers=hdrs, impersonate=imp, timeout=15)
            if r.status_code == 200 and r.text.strip().startswith(("[", "{")):
                payload = r.json()
                post = payload[0]["data"]["children"][0]["data"] if isinstance(payload, list) else {}
                urls = _extract_reddit_post_images(post)
                if urls:
                    return urls
        except Exception:
            continue

    # Last-resort HTML scan on old.reddit.com for i.redd.it / preview.redd.it
    try:
        r = _get(urlunparse(("https", "old.reddit.com", path, "", "", "")), timeout=15)
        if r.status_code == 200 and not _is_cf_blocked(r):
            found = []
            seen = set()
            for m in re.findall(r"https?://(?:i|preview)\.redd\.it/[^\"'\s<>]+", r.text):
                u = html.unescape(m)
                if u not in seen and not u.lower().endswith(".gif"):
                    seen.add(u)
                    found.append(u)
            return found
    except Exception:
        pass
    return []


def _search_reddit_screenshots(query: str, subreddit: str = "") -> list[dict]:
    sub = re.sub(r"^/?r/", "", subreddit.strip(), flags=re.I).strip("/")
    results = []
    seen_imgs = set()

    # 1. Direct Reddit JSON search (www + old)
    search_path = f"/r/{sub}/search.json" if sub else "/search.json"
    params = {"q": query.strip(), "sort": "relevance", "t": "all", "limit": 20, "raw_json": 1}
    if sub:
        params["restrict_sr"] = 1

    for host, hdrs, imp in (
        ("www.reddit.com", API_UA, None),
        ("old.reddit.com", UA, "chrome"),
    ):
        try:
            r = _get(f"https://{host}{search_path}", params=params, headers=hdrs, impersonate=imp, timeout=15)
            if r.status_code == 200 and r.text.strip().startswith("{"):
                children = r.json().get("data", {}).get("children", [])
                for ch in children:
                    post = ch.get("data") or {}
                    if post.get("over_18"):
                        continue
                    imgs = _extract_reddit_post_images(post)
                    permalink = "https://www.reddit.com" + post.get("permalink", "")
                    ptitle = post.get("title", "Reddit Post")
                    sub_name = post.get("subreddit_name_prefixed", "r/reddit")
                    for idx, u in enumerate(imgs[:4]):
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
                if results:
                    return results
        except Exception:
            continue

    # 2. DDGS site:reddit.com image search fallback (works even if Reddit rate-limits datacenter IPs)
    site_prefix = f"site:reddit.com/r/{sub}" if sub else "site:reddit.com"
    try:
        raw = DDGS(timeout=15).images(f"{site_prefix} {query.strip()}", safesearch="moderate", max_results=20) or []
        for item in raw:
            u = item.get("image") or ""
            if u and u not in seen_imgs:
                seen_imgs.add(u)
                results.append({
                    "title": f"[Reddit] {item.get('title', 'Reddit Image')}",
                    "image": u,
                    "thumbnail": item.get("thumbnail", ""),
                    "url": item.get("url", u),
                    "width": item.get("width", 0),
                    "height": item.get("height", 0),
                    "referer": "https://www.reddit.com/",
                    "source_tag": "Reddit",
                })
    except Exception:
        pass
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
    min_needed = 1 if len(core_tokens) <= 2 else max(2, len(core_tokens) // 2)
    if core_tokens and matches < min_needed:
        return None

    score = matches * 6
    for host in PREFERRED_SCREENSHOT_HOSTS:
        if host in img_url or host in src_url:
            score += 6
            break

    for kw in ("screenshot", "cutscene", "dialogue", "hub", "gameplay", "in-game", "white space", "subtitles"):
        if kw in combined:
            score += 2

    for bad in SCREENSHOT_NOISE_WORDS:
        if bad in combined and bad not in query_lower:
            score -= 8

    w = int(item.get("width") or 0)
    h = int(item.get("height") or 0)
    if w and h:
        if w < 260 or h < 160:
            return None
        aspect = w / h
        if aspect > 3.2:
            return None
        if 1.25 <= aspect <= 2.15:
            score += 5  # 16:9 / 4:3 in-game capture or cutscene
        elif 0.75 <= aspect < 1.25:
            score += 1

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


def _search_youtube_videos(query: str, max_results: int = 8) -> list[dict]:
    videos = []
    seen = set()

    try:
        raw = DDGS(timeout=15).videos(query.strip(), safesearch="moderate", max_results=max_results * 2) or []
        for item in raw:
            url = item.get("content") or item.get("href") or item.get("url") or ""
            vid = _extract_youtube_id(url)
            if vid and vid not in seen:
                seen.add(vid)
                videos.append({
                    "id": vid,
                    "title": item.get("title") or f"YouTube Video ({vid})",
                    "url": f"https://www.youtube.com/watch?v={vid}",
                    "duration": item.get("duration") or "",
                })
    except Exception:
        pass

    if len(videos) < 3:
        try:
            raw_t = DDGS(timeout=15).text(f"site:youtube.com/watch {query.strip()}", max_results=max_results) or []
            for item in raw_t:
                url = item.get("href") or ""
                vid = _extract_youtube_id(url)
                if vid and vid not in seen:
                    seen.add(vid)
                    videos.append({
                        "id": vid,
                        "title": item.get("title") or f"YouTube Video ({vid})",
                        "url": f"https://www.youtube.com/watch?v={vid}",
                        "duration": "",
                    })
        except Exception:
            pass

    return videos[:max_results]


def _fetch_yt_player_meta(vid: str) -> dict:
    meta = {"title": "", "duration_sec": 0, "chapters": [], "storyboard_spec": ""}
    try:
        r = _get(
            f"https://www.youtube.com/watch?v={vid}",
            headers={"Accept-Language": "en-US,en;q=0.9"},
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

    # Pick highest-resolution level (last valid entry)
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
        # Evenly spaced across 15%..85% of the video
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
    # 1. Cover / main thumbnail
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

    # 2. Auto-generated in-video frames at ~25%, ~50%, ~75% of video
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

def _grabber_fetch_issue_pages(series: str, clean_issue: str) -> tuple[str, str, list[str], str]:
    s_low = series.lower()
    series_candidates: list[tuple[float, str, str]] = []

    if "sonic" in s_low and ("idw" in s_low or not any(k in s_low for k in ("archie", "fleetway", "universe", "scrapnik", "bad guys", "imposter", "tangle", "fang", "metal legion"))):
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
            seen_u = {u for _, _, u in series_candidates}
            for a in soup.select(".post-title a, .tab-thumb a, h3 a, h4 a, a[href*='/comics/']"):
                href = urljoin("https://grabber.zone/", a.get("href", ""))
                if not re.fullmatch(r"https?://grabber\.zone/comics/[^/?#]+/?", href):
                    continue
                if href in seen_u:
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
                    seen_u.add(href)
                    series_candidates.append((sc, t, href))
    except Exception as e:
        if not series_candidates:
            return "", "", [], f"Grabber Zone search error: {e}"

    if not series_candidates:
        return "", "", [], f"No matching series found on grabber.zone for '{series}'."

    series_candidates.sort(key=lambda x: x[0], reverse=True)

    for _, s_title, s_url in series_candidates[:3]:
        try:
            sr = _get(s_url, headers={"Referer": "https://grabber.zone/"}, timeout=18)
            if sr.status_code != 200 or _is_cf_blocked(sr):
                continue
            chapters = []
            seen_ch = set()

            def collect_chapters(html_text: str):
                csoup = BeautifulSoup(html_text, "html.parser")
                for a in csoup.select("li.wp-manga-chapter a, .listing-chapters_wrap a, a[href*='/comics/']"):
                    ch_href = urljoin(s_url, a.get("href", ""))
                    if not ch_href.startswith(s_url.rstrip("/") + "/"):
                        continue
                    if ch_href in seen_ch:
                        continue
                    ct = " ".join(a.get_text(" ").split()).strip()
                    seen_ch.add(ch_href)
                    chapters.append((ct, ch_href))

            collect_chapters(sr.text)
            if not chapters:
                ajax_url = s_url.rstrip("/") + "/ajax/chapters/"
                ar = _post(
                    ajax_url,
                    headers={"Referer": s_url, "X-Requested-With": "XMLHttpRequest"},
                    timeout=15,
                )
                if ar.status_code == 200:
                    collect_chapters(ar.text)

            matched_url = ""
            matched_title = ""
            for ct, ch_href in chapters:
                if _issue_matches(clean_issue, ct) or _issue_matches(clean_issue, ch_href.rstrip("/").rsplit("/", 1)[-1]):
                    matched_url = ch_href
                    matched_title = ct or f"{s_title} #{clean_issue}"
                    break

            if matched_url:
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
            timeout=18,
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
        try:
            hits = DDGS(timeout=15).text(
                f"site:readallcomics.com {series.strip()} {clean_issue}",
                max_results=10,
            ) or []
            seen_u = set()
            for h in hits:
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
        except Exception:
            pass

    category_urls.sort(key=lambda x: x[0], reverse=True)
    direct_issue_urls.sort(key=lambda x: x[0], reverse=True)

    for _, ititle, iurl in direct_issue_urls[:2]:
        try:
            ir = _get(iurl, headers={"Referer": "https://readallcomics.com/"}, timeout=20)
            if ir.status_code == 200 and not _is_cf_blocked(ir):
                pages = _extract_html_image_urls(ir.text, ir.url or iurl, container_selectors=("center", ".entry-content", "article"))
                if len(pages) >= 3:
                    return f"ReadAllComics ({ititle})", iurl, pages, ""
        except Exception:
            continue

    for _, ctitle, curl in category_urls[:3]:
        try:
            cr = _get(curl, headers={"Referer": "https://readallcomics.com/"}, timeout=18)
            if cr.status_code != 200 or _is_cf_blocked(cr):
                continue
            csoup = BeautifulSoup(cr.text, "html.parser")
            issue_candidates = []
            seen_i = set()
            for a in csoup.select("ul.list-story a, .list-story a, main a[href]"):
                ihref = urljoin("https://readallcomics.com/", a.get("href", ""))
                if (
                    "readallcomics.com/" not in ihref
                    or "/category/" in ihref
                    or "/page/" in ihref
                    or ihref.rstrip("/") == "https://readallcomics.com"
                    or ihref in seen_i
                ):
                    continue
                it = " ".join(a.get_text(" ").split()).strip() or a.get("title", "").strip()
                if _issue_matches(clean_issue, it) or _issue_matches(clean_issue, ihref.rstrip("/").rsplit("/", 1)[-1]):
                    seen_i.add(ihref)
                    penalty = 0
                    it_low = it.lower()
                    if any(w in it_low for w in ("annual", "tpb", "omnibus", "vol.")) and not any(w in s_low for w in ("annual", "tpb", "omnibus")):
                        penalty = -5
                    issue_candidates.append((penalty, it, ihref))

            issue_candidates.sort(key=lambda x: x[0], reverse=True)
            for _, it, ihref in issue_candidates[:2]:
                ir = _get(ihref, headers={"Referer": curl}, timeout=20)
                if ir.status_code == 200 and not _is_cf_blocked(ir):
                    pages = _extract_html_image_urls(ir.text, ir.url or ihref, container_selectors=("center", ".entry-content", "article"))
                    if pages:
                        return f"ReadAllComics ({it or ctitle})", ihref, pages, ""
        except Exception:
            continue

    return "", "", [], f"Could not load '{series}' #{clean_issue} from readallcomics.com (missing or Cloudflare-challenged)."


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
    """Fetch clean readable text from a public webpage URL, with Reddit JSON and Internet Archive Wayback Machine fallback."""
    target = url.strip()
    if "reddit.com" in target:
        parsed = urlparse(target)
        path = parsed.path.rstrip("/")
        if not path.endswith(".json"):
            path += ".json"
        for host, hdrs, imp in (("www.reddit.com", API_UA, None), ("old.reddit.com", UA, "chrome")):
            r_url = urlunparse(("https", host, path, "", "", ""))
            try:
                r = _get(r_url, headers=hdrs, impersonate=imp)
                if r.status_code == 200 and r.text.strip().startswith(("{", "[")):
                    return r.text[:25000]
            except Exception:
                continue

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

    return f"Could not retrieve {target} directly and no Wayback Machine snapshot is cached."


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
    """Search for IN-GAME screenshots, cutscene frames, dialogue boxes, hubworld captures, and TV/movie/anime stills across Reddit, YouTube thumbnails, Steam Community, and gaming sites. Use this instead of find_comic_panels or fetch_wiki_images whenever you need visual game/video screenshots. `source` can be 'auto' (Reddit + Web + YouTube), 'reddit', 'youtube', or 'web'. Optionally set `subreddit` (e.g. 'SonicTheHedgehog') to narrow Reddit results."""
    num = min(max(1, count), 4)
    src = source.strip().lower() or "auto"
    q_clean = query.strip()
    q_low = q_clean.lower()
    tokens = _core_tokens(q_clean)
    candidates: list[dict] = []
    seen_imgs: set[str] = set()

    def add_item(item: dict):
        u = item.get("image") or ""
        if u and u not in seen_imgs:
            seen_imgs.add(u)
            candidates.append(item)

    # 1. Reddit posts & galleries
    if src in ("auto", "reddit") or subreddit.strip():
        for r_item in _search_reddit_screenshots(q_clean, subreddit=subreddit):
            add_item(r_item)

    # 2. YouTube video thumbnails (fast visual hits for cutscenes / hub dialogue)
    if src in ("auto", "youtube"):
        yt_vids = _search_youtube_videos(q_clean, max_results=6)
        for v in yt_vids:
            vid = v["id"]
            add_item({
                "title": f"[YouTube] {v['title']}" + (f" ({v['duration']})" if v.get("duration") else ""),
                "image": f"https://i.ytimg.com/vi/{vid}/maxresdefault.jpg",
                "thumbnail": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                "url": v["url"],
                "referer": "https://www.youtube.com/",
                "source_tag": "YouTube",
            })

    # 3. General web gaming/media screenshot search (Steam, GamesRadar, IGN, Imgur, etc.)
    if src in ("auto", "web"):
        has_cap_word = any(k in q_low for k in ("screenshot", "cutscene", "dialogue", "gameplay", "still"))
        search_q = q_clean if has_cap_word else f"{q_clean} screenshot"
        try:
            raw_web = DDGS(timeout=15).images(search_q, safesearch="moderate", max_results=30) or []
            ranked_web = []
            for item in raw_web:
                sc = _score_screenshot_result(item, q_low, tokens)
                if sc is not None:
                    ranked_web.append((sc, item))
            ranked_web.sort(key=lambda x: x[0], reverse=True)
            for _, item in ranked_web:
                add_item({
                    "title": item.get("title", "Web Screenshot"),
                    "image": item.get("image", ""),
                    "thumbnail": item.get("thumbnail", ""),
                    "url": item.get("url", item.get("image", "")),
                    "source_tag": "Web",
                })
        except Exception:
            pass

    if not candidates:
        return [
            f"No game/media screenshots found for '{query}' (source={src}). "
            f"Try fetch_youtube_frames with '{query}' to pull frames directly from cutscene videos."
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
        + "\nTip: pass any YouTube URL above to fetch_youtube_frames to pull in-video cutscene frames (or jump to a timestamp)."
    )
    return [header, *images]


@mcp.tool()
def fetch_youtube_frames(
    query_or_url: str,
    timestamp: str = "",
    count: int = 4,
    video_index: int = 0,
) -> list:
    """Pull actual IN-VIDEO frames from a YouTube cutscene, dialogue compilation, or gameplay video (accepts either a YouTube URL/ID OR a search query like 'Shadow Generations Rouge White Space dialogue'). Default mode returns the HD thumbnail + 3 in-video frames plus any timestamped chapter list from the video description. Pass `timestamp` (e.g. '4:12' or '252') to crop consecutive frames right around that exact moment via YouTube's storyboard sheet."""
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
) -> list:
    """Read FULL consecutive pages of a Western comic book issue directly from actual comic reader sites (Grabber Zone for Sonic IDW/Archie/tie-ins; ReadAllComics for Marvel, DC, Image/Invincible, Star Wars, etc.). Use this instead of wiki searches whenever you need real sequential comic pages, dialogue, and character dynamics. Paginate with `page_start` (max 5 pages per call). `source` can be 'auto', 'grabber', or 'readallcomics'."""
    clean_num = _clean_issue_num(issue)
    num = min(max(1, count), 5)
    src = source.strip().lower() or "auto"
    s_low = series.lower()

    if src == "grabber":
        order = ["grabber"]
    elif src == "readallcomics":
        order = ["readallcomics"]
    else:
        order = ["grabber", "readallcomics"] if "sonic" in s_low else ["readallcomics", "grabber"]

    errors = []
    for backend in order:
        if backend == "grabber":
            label, issue_url, page_urls, err = _grabber_fetch_issue_pages(series, clean_num)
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
        f"If you find a direct reader URL via web search, pass it to fetch_page_images."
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
    """Extract and visually display consecutive images from ANY webpage URL (Reddit posts/galleries, YouTube video URLs, gaming articles like GamesRadar/IGN, Grabber Zone, ReadAllComics, Fandom wiki pages, etc.)."""
    target = url.strip()
    num = min(max(1, count), 5)
    parsed = urlparse(target)
    host = parsed.netloc.lower()

    # Route YouTube links directly to frame extractor
    if "youtube.com" in host or "youtu.be" in host:
        return fetch_youtube_frames(target, count=min(num, 4))

    urls = []
    referer = target
    source_kind = host or "webpage"
    use_mobile = "batcave.biz" in host

    if "reddit.com" in host:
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
                    "Try search_game_screenshots, fetch_youtube_frames, read_comic_issue, or a non-Cloudflare URL."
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
    """Secondary panel search for single loose comic/manga panels via web search or Fandom galleries. For full consecutive comic issues use read_comic_issue; for manga chapters use fetch_manga_chapter_pages; for game/cutscene screenshots use search_game_screenshots or fetch_youtube_frames."""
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
