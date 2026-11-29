import os
import io
import re
from difflib import SequenceMatcher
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

BLOCKED_PANEL_HOSTS = (
    "ytimg.com", "youtube.com", "youtu.be", "tiktok.com", "imdb.com",
    "rottentomatoes.com", "themoviedb.org", "letterboxd.com", "paramount",
    "amazon.", "ebay.", "walmart.", "target.", "aliexpress.", "etsy.",
    "redbubble.", "shutterstock.", "gettyimages.", "alamy.", "istockphoto.",
)
PREFERRED_PANEL_HOSTS = (
    "wikia.nocookie.net", "fandom.com", "readcomiconline", "comicvine",
    "redd.it", "reddit.com", "imgur.com", "tumblr.com", "blogspot.com",
    "previewsworld.com", "leagueofcomicgeeks", "idwpublishing",
    "imagecomics", "mangadex", "viz.com", "comick",
)
NOISE_WORDS = (
    "movie", "trailer", "paramount", "live-action", "live action",
    "box office", "blu-ray", "gameplay", "walkthrough", "cosplay",
    "plush", "action figure", "funko", "soundtrack", "wallpaper",
    "sonic 2", "sonic 3", "sonic movie", "knuckles series",
)
WIKI_CHROME_WORDS = (
    "site-logo", "wiki-wordmark", "favicon", "stub", "spoiler",
    "disambig", "icon", "badge", "button", "arrow", "discord",
    "twitter", "youtube", "navbox", "flag_of",
)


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


def _score_panel_result(item: dict, query_lower: str) -> int | None:
    img_url = (item.get("image") or "").lower()
    src_url = (item.get("url") or "").lower()
    title = (item.get("title") or "").lower()
    combined = f"{img_url} {src_url} {title}"

    if not img_url or img_url.split("?")[0].endswith(SKIP_EXTS):
        return None
    for host in BLOCKED_PANEL_HOSTS:
        if host in img_url or host in src_url:
            return None

    score = 0
    for host in PREFERRED_PANEL_HOSTS:
        if host in img_url or host in src_url:
            score += 6
            break

    for kw in ("panel", "comic", "issue", "page", "manga", "chapter", "idw", "archie", "scan"):
        if kw in combined:
            score += 2

    for bad in NOISE_WORDS:
        if bad in combined and bad not in query_lower:
            score -= 6

    w = int(item.get("width") or 0)
    h = int(item.get("height") or 0)
    if w and h:
        if w < 250 or h < 250:
            score -= 5
        aspect = w / h
        if 0.45 <= aspect <= 0.92:
            score += 5  # portrait comic/manga page
        elif 0.92 < aspect <= 1.55:
            score += 2  # single panel or double-page spread
        elif aspect >= 1.65:
            # 16:9 widescreen is usually a movie still or game screenshot
            score -= 1 if any(k in combined for k in ("panel", "comic", "manga")) else 5

    return score


def _wiki_panel_candidates(wiki: str, query: str) -> list[dict]:
    sub = _clean_wiki(wiki)
    api = f"https://{sub}.fandom.com/api.php"
    file_titles = []

    search_resp = _get(
        api,
        params={"action": "query", "list": "search", "srsearch": query, "srlimit": 3, "format": "json"},
    )
    search_data = _safe_json(search_resp, f"{sub}.fandom.com")
    page_titles = []
    for hit in search_data.get("query", {}).get("search", [])[:2]:
        t = hit.get("title")
        if t:
            page_titles.extend([t, f"{t}/Gallery"])

    if page_titles:
        imgs_resp = _get(
            api,
            params={
                "action": "query",
                "titles": "|".join(page_titles),
                "prop": "images",
                "imlimit": 40,
                "format": "json",
            },
        )
        imgs_data = _safe_json(imgs_resp, f"{sub}.fandom.com")
        for page in imgs_data.get("query", {}).get("pages", {}).values():
            for im in page.get("images", []):
                ft = im.get("title", "")
                low = ft.lower()
                if ft and ft not in file_titles and not low.endswith(SKIP_EXTS) and not any(w in low for w in WIKI_CHROME_WORDS):
                    file_titles.append(ft)

    results = []
    seen_urls = set()

    if file_titles:
        info_resp = _get(
            api,
            params={
                "action": "query",
                "titles": "|".join(file_titles[:30]),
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
            if raw_u and w >= 300 and h >= 300:
                clean_u, _, _ = raw_u.partition("/revision/")
                if clean_u not in seen_urls and not clean_u.lower().endswith(SKIP_EXTS):
                    seen_urls.add(clean_u)
                    results.append({
                        "title": p.get("title", "Wiki Image"),
                        "image": clean_u,
                        "url": f"https://{sub}.fandom.com/wiki/{p.get('title', '').replace(' ', '_')}",
                        "referer": f"https://{sub}.fandom.com/",
                    })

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
        if raw_u and (w >= 300 or w == 0) and (h >= 300 or h == 0):
            clean_u, _, _ = raw_u.partition("/revision/")
            if clean_u not in seen_urls and not clean_u.lower().endswith(SKIP_EXTS):
                seen_urls.add(clean_u)
                results.append({
                    "title": p.get("title", "Wiki Image"),
                    "image": clean_u,
                    "url": f"https://{sub}.fandom.com/wiki/{p.get('title', '').replace(' ', '_')}",
                    "referer": f"https://{sub}.fandom.com/",
                })

    return results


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
        return [f"No manga found on MangaDex for '{title}'. Try find_comic_panels instead."]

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
            f"Refusing to pull an unrelated series. Try the exact official/Japanese title or use find_comic_panels."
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
            f"Use find_comic_panels with '{chosen_manga_title} chapter {clean_ch} manga panel' instead."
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
def find_comic_panels(query: str, index: int = 0, count: int = 2, wiki: str = "") -> list:
    """Find specific manga or Western comic book panels/pages and return them visually. Filters out movie stills, trailers, and merch noise. For franchises with big movies/games (like Sonic IDW, Marvel, DC, TMNT), pass the Fandom wiki subdomain in `wiki` (e.g. wiki='sonic', query='IDW Issue 50') to pull official issue/gallery panels directly with zero SEO noise."""
    num = min(max(1, count), 3)
    candidates = []
    mode_label = "web panel search"

    if wiki.strip():
        candidates = _wiki_panel_candidates(wiki, query.strip())
        mode_label = f"{_clean_wiki(wiki)}.fandom.com issue/gallery panels"

    if not candidates:
        q_clean = query.strip()
        q_low = q_clean.lower()
        negatives = [f"-{w}" for w in ("movie", "trailer", "gameplay", "cosplay") if w not in q_low]
        search_q = f"{q_clean} {' '.join(negatives)}".strip()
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
            sc = _score_panel_result(item, q_low)
            if sc is not None:
                ranked.append((sc, item))
        ranked.sort(key=lambda x: x[0], reverse=True)
        candidates = [item for _, item in ranked] or raw_results

    if not candidates:
        return [f"No comic/manga panels found for '{query}'. Try adding the issue/chapter number or passing a Fandom wiki name in `wiki`."]

    start = min(max(0, index), len(candidates) - 1)
    shown_meta = []
    images = []
    next_idx = start

    for idx in range(start, len(candidates)):
        next_idx = idx + 1
        item = candidates[idx]
        hdrs = {"Referer": item["referer"], "Accept": "image/*,*/*"} if item.get("referer") else None
        img = _download_image(item.get("image", ""), headers=hdrs, max_dim=1400, timeout=15)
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
        urls = [r.get("image", "") for r in candidates[:6] if r.get("image")]
        return [f"Found panel matches for '{query}' but image downloads were blocked. URLs: " + ", ".join(urls)]

    remaining = len(candidates) - next_idx
    nav_hint = f" Call again with index={next_idx} to browse more ({remaining} left)." if remaining > 0 else ""
    header = f"Panel matches for '{query}' via {mode_label} (showing {len(images)}):{nav_hint}\n" + "\n".join(shown_meta)
    return [header, *images]


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
