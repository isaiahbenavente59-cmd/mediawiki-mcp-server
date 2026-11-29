import os, io, re
from curl_cffi import requests as cffi_requests
from bs4 import BeautifulSoup
from PIL import Image as PILImage
from mcp.server.fastmcp import FastMCP, Image
from mcp.server.transport_security import TransportSecuritySettings

mcp = FastMCP("OmniLore", host="0.0.0.0", port=int(os.environ.get("PORT", 10000)), transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"}
API_UA = {"User-Agent": "OmniLoreMCP/5.0"}

def _get(url, params=None, headers=None, timeout=20, impersonate="chrome"):
    h = dict(UA)
    if headers: h.update(headers)
    return cffi_requests.get(url, params=params, headers=h, impersonate=impersonate, timeout=timeout, allow_redirects=True)

def _clean_wiki(wiki: str) -> str:
    w = str(wiki).strip().replace("https://", "").replace("http://", "")
    sub = w.split(".fandom.com").pop(0)
    return sub.strip("/")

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
    url = "https://" + wiki.strip() + "://"
    return _get(url, params={"action": "query", "list": "search", "srsearch": query, "srlimit": limit, "format": "json"}).json()

@mcp.tool()
def get_article(wiki: str, title: str) -> dict:
    """Fetch full wikitext content (infoboxes, dialogue, trivia) of a Fandom wiki page."""
    url = "https://" + wiki.strip() + "://"
    return _get(url, params={"action": "query", "prop": "revisions", "rvprop": "content", "rvslots": "main", "titles": title, "redirects": 1, "format": "json"}).json()

@mcp.tool()
def list_category_members(wiki: str, category: str, limit: int = 25) -> dict:
    """List pages inside a Fandom wiki category."""
    cat = category if category.startswith("Category:") else f"Category:{category}"
    return _get(f"https://{_clean_wiki(wiki)}://", params={"action": "query", "list": "categorymembers", "cmtitle": cat, "cmlimit": limit, "format": "json"}).json()

@mcp.tool()
def search_any_mediawiki(base_url: str, query: str, title: str = "") -> dict:
    """Query non-Fandom MediaWiki sites (e.g. 'https://wikipedia.org')."""
    api = base_url if base_url.endswith("api.php") else base_url.rstrip("/") + "/api.php"
    if title:
        return _get(api, params={"action": "query", "prop": "revisions", "rvprop": "content", "rvslots": "main", "titles": title, "redirects": 1, "format": "json"}).json()
    return _get(api, params={"action": "query", "list": "search", "srsearch": query, "srlimit": 10, "format": "json"}).json()

@mcp.tool()
def fetch_stealth_page(url: str) -> str:
    """Bypass anti-bot protections using Chrome TLS impersonation, Reddit JSON API, and Wayback fallback."""
    target = url.strip()
    if "reddit.com" in target:
        r_url = re.sub(r"https?://(www\.|old\.|new\.)?reddit\.com", "https://reddit.com", target).rstrip("/")
        if not r_url.endswith(".json"): r_url += ".json"
        r = _get(r_url, headers=API_UA, impersonate=None)
        if r.status_code == 200 and r.text.strip().startswith(("{", "[")): return r.text[:25000]
    try:
        r = _get(target)
        if r.status_code == 200 and len(r.text) > 300 and "Just a moment..." not in r.text:
            soup = BeautifulSoup(r.text, "html.parser")
            for tag in soup(["script", "style", "nav", "footer", "header", "aside"]): tag.decompose()
            text = "\n".join(line.strip() for line in soup.get_text("\n").splitlines() if line.strip())
            if len(text) > 250: return text[:25000]
    except Exception: pass
    try:
        wb = _get("https://archive.org", params={"url": target}, headers=API_UA, impersonate=None, timeout=15)
        if wb.status_code == 200 and wb.text.strip().startswith("{"):
            snap = wb.json().get("archived_snapshots", {}).get("closest", {}).get("url")
            if snap:
                soup = BeautifulSoup(_get(snap).text, "html.parser")
                for tag in soup(["script", "style", "nav", "footer", "header"]): tag.decompose()
                return f"[Wayback: {snap}]\n" + "\n".join(line.strip() for line in soup.get_text("\n").splitlines() if line.strip())[:24000]
    except Exception: pass
    return f"Target site blocked datacenter IP and no Wayback snapshot is cached for {target}."

@mcp.tool()
def fetch_wiki_images(wiki: str, query: str, index: int = 0) -> list:
    """Search a Fandom wiki for official character renders, covers, or panels and return the image visually."""
    sub = wiki.strip()
    url = "https://" + sub + "://"
    data = _get(url, params={"action": "query", "generator": "search", "gsrsearch": f"File:{query}", "gsrnamespace": 6, "gsrlimit": 10, "prop": "imageinfo", "iiprop": "url", "format": "json"}).json()
    urls = []
    for p in data.get("query", {}).get("pages", {}).values():
        first_ii = next(iter(p.get("imageinfo", [])), {})
        if "url" in first_ii:
            clean_u, _, _ = first_ii["url"].partition("/revision/")
            urls.append(clean_u)
    if not urls:
        return [f"No wiki files found for '{query}' on {sub}.fandom.com"]
    pick = urls[min(max(0, index), len(urls) - 1)]
    resp = _get(pick, headers={"Referer": "https://" + sub + "://", "Accept": "image/*,*/*"})
    if resp.status_code != 200 or "text/html" in resp.headers.get("Content-Type", ""):
        return [f"Wiki blocked download ({resp.status_code}). URLs: " + ", ".join(urls)]
    return [f"Found {len(urls)} wiki images on {sub}.fandom.com. Showing: {pick}\nAll URLs: " + ", ".join(urls), _to_mcp_image(resp.content)]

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
            gql = {"query": "query($s:String){Page(perPage:5){characters(search:$s){image{large}} media(search:$s){coverImage{extraLarge}}}}", "variables": {"s": qv}}
            al = cffi_requests.post("https://anilist.co", json=gql, headers=API_UA, timeout=15)
            if al.status_code == 200:
                pg = al.json().get("data", {}).get("Page", {})
                for c in pg.get("characters", []):
                    u = c.get("image", {}).get("large")
                    if u and u not in urls: urls.append(u)
                for m in pg.get("media", []):
                    u = m.get("coverImage", {}).get("extraLarge")
                    if u and u not in urls: urls.append(u)
        except Exception: pass
    for qv in variants:
        try:
            tag = qv.lower().replace(" ", "_")
            sb = _get("https://safebooru.org", params={"page": "dapi", "s": "post", "q": "index", "json": 1, "limit": 6, "tags": tag}, headers=API_UA, impersonate=None, timeout=15)
            if sb.status_code == 200 and sb.text.strip().startswith("["):
                for post in sb.json():
                    u = post.get("sample_url") or post.get("file_url")
                    if u:
                        full_u = u if u.startswith("http") else "https:" + u
                        if full_u not in urls: urls.append(full_u)
        except Exception: pass
    if not urls: return [f"No reference images matched '{query}'. Try searching the series title or use fetch_wiki_images."]
    pick = urls[min(max(0, index), len(urls) - 1)]
    return [f"Showing reference for '{query}': {pick}\nAll URLs: " + ", ".join(urls[:6]), _to_mcp_image(_get(pick, headers=API_UA, impersonate=None).content)]

if __name__ == "__main__":
    mcp.run(transport="streamable-http")
