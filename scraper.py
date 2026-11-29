import re
import time
from typing import List, Dict, Set, Optional, Tuple
from urllib.parse import urlparse, urljoin

import httpx
import trafilatura
from bs4 import BeautifulSoup

try:
    from ddgs import DDGS
except ImportError:
    from duckduckgo_search import DDGS

from db import normalize_domain

# Editorial, affiliate review blogs, job boards, and news sites that pollute US freight searches
JUNK_DOMAINS = {
    "wikipedia.org", "en.wikipedia.org", "youtube.com", "youtu.be",
    "tiktok.com", "pinterest.com", "forbes.com", "businessinsider.com",
    "cnbc.com", "cnn.com", "bbc.com", "reuters.com", "nytimes.com",
    "wsj.com", "usnews.com", "thisoldhouse.com", "bobvila.com",
    "move.org", "consumeraffairs.com", "nerdwallet.com", "bankrate.com",
    "investopedia.com", "quora.com", "medium.com", "indeed.com",
    "glassdoor.com", "ziprecruiter.com", "monster.com", "amazon.com",
    "ebay.com", "walmart.com", "tripadvisor.com", "booking.com",
    "gov.uk", "cbp.gov", "irs.gov", "usps.com"
}

SKIP_EXTENSIONS = (
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".zip", ".rar", ".mp4"
)

CONTACT_KEYWORDS = (
    "contact", "quote", "get-a-quote", "request-quote", "about",
    "dispatch", "locations", "freight", "authority", "dot",
    "contacto", "kontakt", "contatti"
)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}


def _client_kwargs(proxy_url: str = "", timeout: float = 11.0) -> dict:
    kw = {"timeout": timeout, "follow_redirects": True, "headers": HEADERS}
    if proxy_url.strip():
        kw["proxy"] = proxy_url.strip()
    return kw


def check_network_ip(proxy_url: str = "") -> dict:
    try:
        with httpx.Client(**_client_kwargs(proxy_url, timeout=8.0)) as client:
            r = client.get("https://ipinfo.io/json")
            r.raise_for_status()
            data = r.json()
            return {
                "ok": True,
                "ip": data.get("ip", "?"),
                "country": data.get("country", "?"),
                "org": data.get("org", ""),
            }
    except Exception as e:
        return {"ok": False, "error": str(e)}


def test_serper_connection(api_key: str, proxy_url: str = "") -> Tuple[bool, str]:
    try:
        kw = {"timeout": 10.0}
        if proxy_url.strip():
            kw["proxy"] = proxy_url.strip()
        with httpx.Client(**kw) as client:
            resp = client.post(
                "https://google.serper.dev/search",
                headers={"X-API-KEY": api_key.strip(), "Content-Type": "application/json"},
                json={"q": "freight carrier test", "num": 1, "gl": "us", "hl": "en"},
            )
            if resp.status_code == 200:
                credits = resp.json().get("credits", "")
                extra = f" (credits left: {credits})" if credits != "" else ""
                return True, f"Serper.dev Google API connected{extra}"
            return False, f"Serper HTTP {resp.status_code}: {resp.text[:120]}"
    except Exception as e:
        return False, f"Serper error: {e}"


def is_junk_url(url: str) -> bool:
    u = url.lower().split("?")[0].split("#")[0]
    if u.endswith(SKIP_EXTENSIONS):
        return True
    try:
        netloc = urlparse(u).netloc.replace("www.", "")
        for junk in JUNK_DOMAINS:
            if netloc == junk or netloc.endswith("." + junk):
                return True
    except Exception:
        return True
    return False


def _search_serper(query: str, api_key: str, num: int, proxy_url: str = "", gl: str = "us") -> List[dict]:
    payload = {"q": query, "num": num, "hl": "en"}
    if gl and gl != "global":
        payload["gl"] = gl
    kw = {"timeout": 15.0}
    if proxy_url.strip():
        kw["proxy"] = proxy_url.strip()

    with httpx.Client(**kw) as client:
        resp = client.post(
            "https://google.serper.dev/search",
            headers={"X-API-KEY": api_key.strip(), "Content-Type": "application/json"},
            json=payload,
        )
        resp.raise_for_status()
        organic = resp.json().get("organic", [])
    return [
        {
            "url": r.get("link", ""),
            "snippet": f"{r.get('title', '')}. {r.get('snippet', '')}",
            "gmaps_meta": None,
        }
        for r in organic if r.get("link")
    ]


def _search_serper_maps(query: str, api_key: str, num: int, proxy_url: str = "", gl: str = "us") -> List[dict]:
    """
    Uses Serper.dev Google Maps endpoint to pull verified US/local business profiles
    with phone numbers, websites, addresses, star ratings, and review counts.
    """
    payload = {"q": query, "hl": "en"}
    if gl and gl != "global":
        payload["gl"] = gl
    kw = {"timeout": 15.0}
    if proxy_url.strip():
        kw["proxy"] = proxy_url.strip()

    with httpx.Client(**kw) as client:
        resp = client.post(
            "https://google.serper.dev/maps",
            headers={"X-API-KEY": api_key.strip(), "Content-Type": "application/json"},
            json=payload,
        )
        resp.raise_for_status()
        places = resp.json().get("places", [])[:num]

    results = []
    for p in places:
        website = (p.get("website") or "").strip()
        title = (p.get("title") or "").strip()
        phone = (p.get("phoneNumber") or "").strip()
        address = (p.get("address") or "").strip()
        rating = float(p.get("rating") or 0.0)
        reviews = int(p.get("ratingCount") or 0)
        category = (p.get("category") or "").strip()
        cid = p.get("cid", "")
        maps_url = f"https://www.google.com/maps/?cid={cid}" if cid else ""
        target_url = website or maps_url
        if not target_url:
            continue

        meta = {
            "title": title,
            "phone": phone,
            "address": address,
            "rating": rating,
            "reviews": reviews,
            "category": category,
            "website": website,
            "maps_url": maps_url,
        }
        snippet = (
            f"Google Maps Business: {title} ({category}). Address: {address}. "
            f"Phone: {phone}. Rating: {rating}/5 ({reviews} reviews)."
        )
        results.append({"url": target_url, "snippet": snippet, "gmaps_meta": meta})
    return results


def _search_ddgs(query: str, num: int, proxy_url: str = "") -> List[dict]:
    for attempt in range(2):
        results = []
        try:
            ddgs_client = DDGS(proxy=proxy_url.strip()) if proxy_url.strip() else DDGS()
            raw = ddgs_client.text(query, max_results=num)
            for r in raw or []:
                if r.get("href"):
                    results.append({
                        "url": r["href"],
                        "snippet": f"{r.get('title', '')}. {r.get('body', '')}",
                        "gmaps_meta": None,
                    })
            if results:
                return results
        except Exception:
            pass
        if attempt == 0:
            time.sleep(1.2)
    return []


def search_sources(
    web_queries: List[str],
    maps_queries: Optional[List[str]] = None,
    serper_key: str = "",
    max_total: int = 32,
    proxy_url: str = "",
    gl: str = "us",
    skip_domains: Optional[Set[str]] = None,
) -> Tuple[List[dict], Dict[str, int]]:
    """
    Executes ALL web + Google Maps queries and merges candidates via Round-Robin
    for balanced coverage across company sites, Maps profiles, directories, and load boards.
    Enforces 1 URL per corporate domain to maximize unique carriers per run.
    """
    maps_queries = maps_queries or []
    total_q = max(len(web_queries) + (len(maps_queries) if serper_key.strip() else 0), 1)
    per_query = max(8, (max_total // total_q) + 4)
    skip_domains = skip_domains or set()

    hits_by_query: List[List[dict]] = []
    query_stats: Dict[str, int] = {}

    # 1. Google Maps business profiles (Serper only — highest contact accuracy for US carriers)
    if serper_key.strip() and maps_queries:
        for mq in maps_queries:
            try:
                hits = _search_serper_maps(mq, serper_key, per_query, proxy_url, gl=gl)
            except Exception:
                hits = []
            hits_by_query.append(hits)
            query_stats[f"[Google Maps] {mq}"] = len(hits)

    # 2. Organic Web Search
    for q in web_queries:
        try:
            hits = (
                _search_serper(q, serper_key, per_query, proxy_url, gl=gl)
                if serper_key.strip()
                else _search_ddgs(q, per_query, proxy_url)
            )
        except Exception:
            hits = []

        hits_by_query.append(hits)
        query_stats[q] = len(hits)

        if not serper_key.strip():
            time.sleep(0.8)

    # Round-Robin candidate selection
    seen_urls: Set[str] = set()
    domain_counts: Dict[str, int] = {}
    agg_counts: Dict[str, int] = {}
    candidates: List[dict] = []

    max_depth = max((len(h) for h in hits_by_query), default=0)
    for idx in range(max_depth):
        for q_hits in hits_by_query:
            if idx >= len(q_hits):
                continue
            h = q_hits[idx]
            clean_url = h["url"].split("#")[0].strip()
            if not clean_url or clean_url in seen_urls or is_junk_url(clean_url):
                continue

            dom = normalize_domain(clean_url)
            if dom:
                if dom in skip_domains:
                    continue
                if domain_counts.get(dom, 0) >= 1:
                    continue
                domain_counts[dom] = 1
            else:
                agg_host = urlparse(clean_url).netloc.lower().replace("www.", "")
                if agg_counts.get(agg_host, 0) >= 6:
                    continue
                agg_counts[agg_host] = agg_counts.get(agg_host, 0) + 1

            seen_urls.add(clean_url)
            candidates.append({
                "url": clean_url,
                "snippet": h["snippet"],
                "gmaps_meta": h.get("gmaps_meta"),
            })

            if len(candidates) >= max_total:
                return candidates, query_stats

    return candidates, query_stats


def extract_us_licenses(text: str) -> dict:
    """Extracts USDOT, MC, and FMC license numbers directly from HTML/page text."""
    usdot_matches = re.findall(
        r"(?:US\s*DOT|USDOT|\bDOT)\s*(?:#|No\.?|Number)?\s*[:#\-]?\s*(\d{5,8})\b",
        text,
        flags=re.I,
    )
    mc_matches = re.findall(
        r"\b(?:MC|ICC[\s\-]*MC)\s*(?:#|No\.?|Number)?\s*[:#\-]\s*(\d{4,7})\b",
        text,
        flags=re.I,
    )
    fmc_matches = re.findall(
        r"\bFMC\s*(?:OTI|NVOCC|License|Lic\.?|#|No\.?)?\s*[:#\-]?\s*(\d{4,7}[A-Z]{0,2})\b",
        text,
        flags=re.I,
    )
    return {
        "usdot": usdot_matches[0] if usdot_matches else "",
        "mc": mc_matches[0] if mc_matches else "",
        "fmc": fmc_matches[0] if fmc_matches else "",
    }


def extract_raw_contacts(html: str) -> dict:
    emails = set(re.findall(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", html))
    bad_ext = (".png", ".jpg", ".jpeg", ".svg", ".webp", ".css", ".js", ".woff", ".ico")
    emails = [
        e for e in emails
        if not e.lower().endswith(bad_ext)
        and not any(x in e.lower() for x in ("sentry", "example.com", "wixpress", "noreply", "no-reply", "yourdomain"))
    ][:5]

    tgs = set(re.findall(r"(?:https?://)?(?:t\.me|telegram\.me)/([a-zA-Z0-9_]{4,32})", html))
    tgs = [
        f"https://t.me/{t}" for t in tgs
        if t.lower() not in {"share", "s", "addstickers", "joinchat", "iv", "proxy", "socks"}
    ][:4]

    was = set(re.findall(r"(?:https?://)?(?:wa\.me/|api\.whatsapp\.com/send\?phone=)(\+?\d{8,15})", html))
    was = [f"https://wa.me/{w.lstrip('+')}" for w in was][:4]

    # 1. tel: links (highest confidence)
    tel_phones = set(re.findall(r"""(?:href=["']tel:|tel:)(\+?\d[\d\s\-\(\)\.]{7,18}\d)""", html))
    # 2. US / North America formats: (800) 555-1234, 305-555-0199, +1 212.555.0144
    us_phones = set(re.findall(
        r"(?<!\d)((?:\+?1[\s.\-])?(?:\([2-9]\d{2}\)|[2-9]\d{2})[\s.\-][2-9]\d{2}[\s.\-]\d{4})(?!\d)",
        html,
    ))
    # 3. International +CC formats
    intl_phones = set(re.findall(
        r"(?<!\d)(\+\d{1,3}[\s\-\(\)]?\d{2,4}[\s\-\(\)]?\d{2,4}[\s\-]?\d{2,4}(?:[\s\-]?\d{2})?)",
        html,
    ))

    raw_phones = list(tel_phones) + list(us_phones) + list(intl_phones)
    clean_phones = []
    seen_digits = set()
    for p in raw_phones:
        p_norm = re.sub(r"\s+", " ", p).strip()
        d = re.sub(r"\D", "", p_norm)
        if len(d) < 10 or len(d) > 15:
            continue
        # Reject obvious placeholder numbers
        if d.endswith("5550100") or d in {"1234567890", "0000000000", "9999999999"}:
            continue
        tail = d[-10:]
        if tail not in seen_digits:
            seen_digits.add(tail)
            clean_phones.append(p_norm)
        if len(clean_phones) >= 6:
            break

    licenses = extract_us_licenses(html)

    return {
        "phones": clean_phones,
        "tgs": tgs,
        "was": was,
        "emails": emails,
        "usdot": licenses["usdot"],
        "mc": licenses["mc"],
        "fmc": licenses["fmc"],
        "has_any": bool(clean_phones or emails or was or tgs),
    }


def _format_extracted_block(c: dict, gmaps_meta: Optional[dict] = None) -> str:
    lines = []
    if gmaps_meta:
        lines.append(
            f"VERIFIED GOOGLE MAPS PROFILE: Name='{gmaps_meta['title']}', "
            f"Phone='{gmaps_meta['phone']}', Address='{gmaps_meta['address']}', "
            f"Rating={gmaps_meta['rating']} ({gmaps_meta['reviews']} reviews), "
            f"Website='{gmaps_meta['website']}'"
        )
    if c["phones"]:
        lines.append(f"Phones from HTML: {', '.join(c['phones'])}")
    if c["emails"]:
        lines.append(f"Emails from HTML: {', '.join(c['emails'])}")
    if c["was"]:
        lines.append(f"WhatsApp from HTML: {', '.join(c['was'])}")
    if c["tgs"]:
        lines.append(f"Telegram from HTML: {', '.join(c['tgs'])}")
    lic_parts = []
    if c.get("usdot"):
        lic_parts.append(f"USDOT #{c['usdot']}")
    if c.get("mc"):
        lic_parts.append(f"MC #{c['mc']}")
    if c.get("fmc"):
        lic_parts.append(f"FMC #{c['fmc']}")
    if lic_parts:
        lines.append(f"Regulatory Licenses detected in HTML: {', '.join(lic_parts)}")
    return "\n".join(lines)


def _find_contact_subpage(html: str, base_url: str) -> Optional[str]:
    try:
        base_netloc = urlparse(base_url).netloc.lower()
        soup = BeautifulSoup(html, "html.parser")
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            text = (a.get_text(" ", strip=True) or "").lower()
            if href.startswith(("#", "javascript:", "mailto:", "tel:")):
                continue
            full_url = urljoin(base_url, href)
            if urlparse(full_url).netloc.lower() != base_netloc:
                continue
            target = (href + " " + text).lower()
            if any(kw in target for kw in CONTACT_KEYWORDS):
                return full_url
    except Exception:
        pass
    return None


def _parse_telegram_html(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    parts = []
    title = soup.select_one(".tgme_channel_info_header_title")
    if title:
        parts.append(f"Channel title: {title.get_text(' ', strip=True)}")
    bio = soup.select_one(".tgme_channel_info_description")
    if bio:
        parts.append(f"Channel bio: {bio.get_text(' ', strip=True)}")
    msgs = soup.select(".tgme_widget_message_text")
    for m in msgs[-10:]:
        txt = m.get_text(" ", strip=True)
        if len(txt) > 30:
            parts.append(f"Post: {txt[:700]}")
    return "\n".join(parts)


def fetch_and_parse_page(
    url: str,
    snippet: str = "",
    proxy_url: str = "",
    gmaps_meta: Optional[dict] = None,
) -> dict:
    is_tg = "t.me/" in url.lower() or "telegram.me/" in url.lower()
    is_gmaps_only = "google.com/maps" in url.lower()
    fetch_url = url
    if is_tg and "/s/" not in url:
        fetch_url = re.sub(r"(t\.me|telegram\.me)/", r"\1/s/", url, count=1)

    text = ""
    contacts = {
        "phones": [], "tgs": [], "was": [], "emails": [],
        "usdot": "", "mc": "", "fmc": "", "has_any": False
    }
    html = ""

    if not is_gmaps_only:
        try:
            with httpx.Client(**_client_kwargs(proxy_url, timeout=10.0)) as client:
                resp = client.get(fetch_url)
                if resp.status_code == 200 and "text/html" in resp.headers.get("content-type", "").lower():
                    html = resp.text
                    contacts = extract_raw_contacts(html)
                    if is_tg:
                        text = _parse_telegram_html(html)
                    else:
                        text = trafilatura.extract(html, include_comments=False, include_tables=True) or ""

                # Auto-fetch /contact or /about subpage if missing email, phone, or USDOT
                if html and not is_tg and normalize_domain(url):
                    need_more = (not contacts["emails"]) or (not contacts["phones"]) or (not contacts["usdot"])
                    if need_more:
                        contact_url = _find_contact_subpage(html, str(resp.url))
                        if contact_url and contact_url != str(resp.url):
                            try:
                                c_resp = client.get(contact_url)
                                if c_resp.status_code == 200 and "text/html" in c_resp.headers.get("content-type", "").lower():
                                    sub_c = extract_raw_contacts(c_resp.text)
                                    for k in ("phones", "emails", "was", "tgs"):
                                        merged = list(dict.fromkeys(contacts[k] + sub_c[k]))[:6]
                                        contacts[k] = merged
                                    for lk in ("usdot", "mc", "fmc"):
                                        if not contacts[lk] and sub_c[lk]:
                                            contacts[lk] = sub_c[lk]
                                    contacts["has_any"] = contacts["has_any"] or sub_c["has_any"]
                                    c_text = trafilatura.extract(c_resp.text) or ""
                                    if c_text:
                                        text += f"\n--- Contact / About Page ({contact_url}) ---\n{c_text[:900]}"
                            except Exception:
                                pass
        except Exception:
            pass

        # Fallback to Jina Reader for JS/SPA websites
        if len(text) < 220 and not is_tg:
            try:
                with httpx.Client(**_client_kwargs(proxy_url, timeout=13.0)) as client:
                    r = client.get(f"https://r.jina.ai/{url}", headers={"Accept": "text/plain"})
                    if r.status_code == 200 and len(r.text) > 150:
                        text = r.text[:4800]
                        sub_c = extract_raw_contacts(r.text)
                        for k in ("phones", "emails", "was", "tgs"):
                            contacts[k] = list(dict.fromkeys(contacts[k] + sub_c[k]))[:6]
                        for lk in ("usdot", "mc", "fmc"):
                            if not contacts[lk] and sub_c[lk]:
                                contacts[lk] = sub_c[lk]
                        contacts["has_any"] = contacts["has_any"] or sub_c["has_any"]
            except Exception:
                pass

    # Merge verified Google Maps phone if present
    if gmaps_meta and gmaps_meta.get("phone"):
        if gmaps_meta["phone"] not in contacts["phones"]:
            contacts["phones"].insert(0, gmaps_meta["phone"])
        contacts["has_any"] = True

    extracted_block = _format_extracted_block(contacts, gmaps_meta)
    combined = (
        f"URL: {url}\n"
        f"Search Snippet: {snippet}\n"
        f"{extracted_block}\n"
        f"Page Text:\n{text[:4200]}"
    )
    return {
        "url": url,
        "content": combined,
        "has_text": len(text) > 80 or bool(gmaps_meta),
        "has_contacts": contacts["has_any"],
        "gmaps_meta": gmaps_meta,
    }
