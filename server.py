import os, io, re, json
from curl_cffi import requests as cffi_requests
from bs4 import BeautifulSoup
from PIL import Image as PILImage
from mcp.server.fastmcp import FastMCP, Image
from mcp.server.transport_security import TransportSecuritySettings

mcp = FastMCP("OmniLore", host="0.0.0.0", port=int(os.environ.get("PORT", 10000)), transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"}
API_UA = {"User-Agent": "OmniLoreMCP/2.0 (personal research connector)"}

def _get(url, params=None, headers=None, timeout=20, impersonate="chrome"):
    h = dict(UA)
    if headers: h.update(headers)
    if impersonate:
        return cffi_requests.get(url, params=params, headers=h, impersonate=impersonate, timeout=timeout, allow_redirects=True)
    return cffi_requests.get(url, params=params, headers=h, timeout=timeout, allow_redirects=True)

def _to_mcp_image(raw_bytes):
    img = PILImage.open(io.BytesIO(raw_bytes))
    if img.mode in ("RGBA", "P", "LA"):
        bg = PILImage.new("RGB", img.size, (255, 255, 255))
        if img.mode == "P": img = img.convert("RGBA")
        bg.paste(img, mask=img.split()[-1] if "A" in img.mode else None)
        img = bg
    elif img.mode != "RGB":
        img = img.convert("RGB")
    img.thumbnail((1024, 1024))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return Image(data=buf.getvalue(), format="jpeg")

@mcp.tool()
def search_wiki(wiki: str, query: str, limit: int = 10) -> dict:
    """Search any Fandom wiki subdomain (e.g. 'sonic', 'dragonball', 'marvel') for pages."""
    return _get(f"https://{wiki}://", params={"action": "query", "list": "search", "srsearch": query, "srlimit": limit, "format": "json"}).json()

@mcp.tool()
def get_article(wiki: str, title: str) -> dict:
    """Fetch full wikitext content (infoboxes, dialogue, trivia) of a Fandom wiki page."""
    return _get(f"https://{wiki}://", params={"action": "query", "prop": "revisions", "rvprop": "content", "rvslots": "main", "titles": title, "redirects": 1, "format": "json"}).json()

@mcp.tool()
def list_category_members(wiki: str, category: str, limit: int = 25) -> dict:
    """List pages inside a Fandom wiki category."""
    cat = category if category.startswith("Category:") else f"Category:{category}"
    return _get(f"https://{wiki}://", params={"action": "query", "list": "categorymembers", "cmtitle": cat, "cmlimit": limit, "format": "json"}).json()

@mcp.tool()
def search_any_mediawiki(base_url: str, query: str, title: str = "") -> dict:
    """Query non-Fandom MediaWiki sites (e.g. 'https://wikipedia.org')."""
    api = base_url if base_url.endswith("api.php") else base_url.rstrip("/") + "/api.php"
    if title:
        return _get(api, params={"action": "query", "prop": "revisions", "rvprop": "content", "rvslots": "main", "titles": title, "redirects": 1, "format": "json"}).json()
    return _get(api, params={"action": "query", "list": "search", "srsearch": query, "srlimit": 10, "format": "json"}).json()

@mcp.tool()
def fetch_stealth_page(url: str) -> str:
    """Bypass anti-bot protections using Chrome TLS impersonation, Reddit API, and Wayback fallback."""
    target = url.strip()
    if "reddit.com" in target:
        r_url = re.sub(r"https?://(www\.|old\.|new\.)?reddit\.com", "https://reddit.com", target).rstrip("/")
        if not r_url.endswith(".json"): r_url += ".json"
        r = _get(r_url, headers=API_UA, impersonate=None, timeout=20)
        if r.status_code == 200 and len(r.text) > 100: return r.text[:25000]
    try:
        r = _get(target, timeout=20)
        if r.status_code == 200 and len(r.text) > 300 and "Just a moment..." not in r.text:
            soup = BeautifulSoup(r.text, "html.parser")
            for tag in soup(["script", "style", "nav", "footer", "header", "aside"]): tag.decompose()
            text = "\n".join(line.strip() for line in soup.get_text("\n").splitlines() if line.strip())
            if len(text) > 250: return text[:25000]
    except Exception: pass
    wb = _get("https://archive.org", params={"url": target}, headers=API_UA, impersonate=None, timeout=15).json()
    snap = wb.get("archived_snapshots", {}).get("closest", {}).get("url")
    if snap:
        r2 = _get(snap, timeout=20)
        soup = BeautifulSoup(r2.text, "html.parser")
        for tag in soup(["script", "style", "nav", "footer", "header"]): tag.decompose()
        return f"[Wayback: {snap}]\n" + "\n".join(line.strip() for line in soup.get_text("\n").splitlines() if line.strip())[:24000]
    return "Blocked by target site and no Wayback snapshot available."

@mcp.tool()
def fetch_wiki_images(wiki: str, query: str, index: int = 0) -> list:
    """Search a Fandom wiki for official character renders, covers, or panels and return the image visually."""
    ref = f"https://{wiki}://"
    data = _get(f"https://{wiki}://", params={"action": "query", "generator": "search", "gsrsearch": f"File:{query}", "gsrnamespace": 6, "gsrlimit": 10, "prop": "imageinfo", "iiprop": "url", "format": "json"}).json()
    pages = list(data.get("query", {}).get("pages", {}).values())
    urls = [p["imageinfo"][0]["url"].split("/revision/")[0] for p in pages if "imageinfo" in p]
    if not urls: return [f"No wiki files found for '{query}' on {wiki}.fandom.com"]
    idx = min(max(0, index), len(urls) - 1)
    pick = urls[idx]
    resp = _get(pick, headers={"Referer": ref, "Accept": "image/*,*/*"}, timeout=20)
    if resp.status_code != 200 or "text/html" in resp.headers.get("Content-Type", ""):
        return [f"Wiki blocked image download ({resp.status_code}). URLs: " + ", ".join(urls)]
    return [f"Found {len(urls)} wiki images. Showing [{idx}]: {pick}\nAll URLs: " + ", ".join(urls), _to_mcp_image(resp.content)]

@mcp.tool()
def search_reference_images(query: str, index: int = 0) -> list:
    """Search Bing Images via Chrome TLS impersonation for anime/comic panels or character art and return the image visually."""
    r = _get("https://bing.com", params={"q": query, "form": "HDRSC2", "first": 1}, timeout=20)
    urls = re.findall(r'murl&quot;:&quot;(https?://[^&]+?)&quot;', r.text) or re.findall(r'"murl":"(https?://[^"]+?)"', r.text)
    if not urls: return [f"No image URLs matched for '{query}'."]
    start = min(max(0, index), len(urls) - 1)
    for i in range(start, min(start + 5, len(urls))):
        try:
            resp = _get(urls[i], headers={"Referer": "https://bing.com", "Accept": "image/*,*/*"}, timeout=12)
            if resp.status_code == 200 and "image" in resp.headers.get("Content-Type", ""):
                return [f"Showing result [{i}] for '{query}': {urls[i]}\nOther URLs: " + ", ".join(urls[:5]), _to_mcp_image(resp.content)]
        except Exception: continue
    return [f"Found URLs for '{query}' but downloads failed: " + ", ".join(urls[:5])]

@mcp.tool()
def search_manga_panels(manga_title: str, chapter_num: str = "1", page_index: int = 0) -> list:
    """Search MangaDex for a manga series and fetch a clean full-page manga panel visually for reference."""
    r_m = _get("https://mangadex.org", params={"title": manga_title, "limit": 5}, headers=API_UA, impersonate=None, timeout=20)
    if r_m.status_code != 200 or not r_m.text.strip(): return [f"MangaDex search failed ({r_m.status_code})"]
    m = r_m.json()
    if not m.get("data"): return [f"Manga '{manga_title}' not found on MangaDex."]
    mid = m["data"][0]["id"]
    found_title = next(iter(m["data"][0]["attributes"]["title"].values()), manga_title)
    r_ch = _get(f"https://mangadex.org/{mid}/feed", params={"chapter": chapter_num, "translatedLanguage[]": ["en"], "limit": 5, "order[chapter]": "asc"}, headers=API_UA, impersonate=None, timeout=20)
    ch = r_ch.json() if r_ch.status_code == 200 and r_ch.text.strip() else {}
    if not ch.get("data"): return [f"Found '{found_title}', but Chapter {chapter_num} in English is unavailable on MangaDex."]
    cid = ch["data"][0]["id"]
    at_home = _get(f"https://mangadex.org/at-home/server/{cid}", headers=API_UA, impersonate=None, timeout=20).json()
    base, h = at_home["baseUrl"], at_home["chapter"]["hash"]
    files = at_home["chapter"].get("dataSaver") or at_home["chapter"]["data"]
    folder = "data-saver" if at_home["chapter"].get("dataSaver") else "data"
    idx = min(max(0, page_index), len(files) - 1)
    page_url = f"{base}/{folder}/{h}/{files[idx]}"
    raw = _get(page_url, headers=API_UA, impersonate=None, timeout=20).content
    return [f"MangaDex '{found_title}' Ch.{chapter_num} Page {idx+1}/{len(files)}: {page_url}", _to_mcp_image(raw)]

if __name__ == "__main__":
    mcp.run(transport="streamable-http")
