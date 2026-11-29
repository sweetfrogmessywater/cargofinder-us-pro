import os
import re
import sqlite3
from datetime import datetime
from typing import List, Tuple, Set, Optional
from urllib.parse import urlparse

import pandas as pd

DB_PATH = os.getenv("CARGOFINDER_DB_PATH", "cargofinder_us.db")

AGGREGATOR_DOMAINS = {
    "yelp.com", "bbb.org", "yellowpages.com", "mapquest.com", "angi.com",
    "thumbtack.com", "uship.com", "thomasnet.com", "kompass.com",
    "manta.com", "dnb.com", "zoominfo.com", "linkedin.com", "facebook.com",
    "fb.com", "instagram.com", "x.com", "twitter.com", "reddit.com",
    "t.me", "telegram.me", "youtube.com", "youtu.be", "craigslist.org",
    "dat.com", "truckstop.com", "freightquote.com", "freightos.com",
    "iamovers.org", "fidi.org", "wcaworld.com", "safer.fmcsa.dot.gov",
    "quicktransportsolutions.com", "carrier411.com", "highway.com",
    "trustpilot.com", "g2.com", "capterra.com", "google.com", "maps.google.com",
    "freightwaves.com", "transporttopics.com", "movebuddha.com", "mymovingreviews.com"
}

FREE_EMAIL_DOMAINS = {
    "gmail.com", "yahoo.com", "outlook.com", "hotmail.com", "icloud.com",
    "aol.com", "proton.me", "protonmail.com", "live.com", "msn.com"
}

CRM_STATUSES = [
    "New",
    "RFQ Sent",
    "In Negotiation",
    "Quoted",
    "Approved Carrier",
    "Not a Fit",
    "No Response",
]


def get_conn() -> sqlite3.Connection:
    parent = os.path.dirname(DB_PATH)
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15.0)
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


def init_db():
    with get_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS search_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                route_query TEXT,
                params_summary TEXT,
                engine TEXT,
                model_used TEXT,
                sources_checked INTEGER DEFAULT 0,
                found_count INTEGER DEFAULT 0,
                inserted_count INTEGER DEFAULT 0,
                updated_count INTEGER DEFAULT 0,
                created_at TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS carriers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                norm_domain TEXT DEFAULT '',
                norm_usdot TEXT DEFAULT '',
                norm_phone TEXT DEFAULT '',
                norm_email TEXT DEFAULT '',
                route_query TEXT DEFAULT '',
                company_name TEXT,
                match_level TEXT DEFAULT 'Verify',
                readiness_score INTEGER DEFAULT 0,
                route_confirmed INTEGER DEFAULT 0,
                cargo_confirmed INTEGER DEFAULT 0,
                usdot_number TEXT DEFAULT '',
                mc_number TEXT DEFAULT '',
                fmc_number TEXT DEFAULT '',
                safer_url TEXT DEFAULT '',
                google_rating REAL DEFAULT 0.0,
                review_count INTEGER DEFAULT 0,
                phone TEXT DEFAULT '',
                email TEXT DEFAULT '',
                whatsapp TEXT DEFAULT '',
                telegram TEXT DEFAULT '',
                website TEXT DEFAULT '',
                headquarters TEXT DEFAULT '',
                equipment_types TEXT DEFAULT '',
                source_type TEXT DEFAULT 'Company Website',
                source_url TEXT DEFAULT '',
                extra_sources TEXT DEFAULT '',
                evidence TEXT DEFAULT '',
                needs_clarification TEXT DEFAULT '',
                status TEXT DEFAULT 'New',
                quoted_rate TEXT DEFAULT '',
                transit_time TEXT DEFAULT '',
                manager_note TEXT DEFAULT '',
                last_search_id INTEGER DEFAULT 0,
                created_at TEXT,
                updated_at TEXT
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_us_norm_domain ON carriers(norm_domain)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_us_norm_usdot ON carriers(norm_usdot)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_us_norm_phone ON carriers(norm_phone)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_us_norm_email ON carriers(norm_email)")
        conn.commit()


def normalize_domain(url: str) -> str:
    if not url:
        return ""
    u = url.strip()
    if not u.startswith(("http://", "https://")):
        u = "https://" + u
    try:
        netloc = urlparse(u).netloc.lower().split(":")[0]
        if netloc.startswith("www."):
            netloc = netloc[4:]
        if not netloc or "." not in netloc or netloc in AGGREGATOR_DOMAINS:
            return ""
        return netloc
    except Exception:
        return ""


def normalize_usdot(val: str) -> str:
    digits = re.sub(r"\D", "", str(val or ""))
    return digits if 5 <= len(digits) <= 8 else ""


def normalize_mc(val: str) -> str:
    digits = re.sub(r"\D", "", str(val or ""))
    return digits if 4 <= len(digits) <= 7 else ""


def normalize_phone(phone: str) -> str:
    if not phone:
        return ""
    for part in re.split(r"[,;/\n]+", phone):
        digits = re.sub(r"\D", "", part)
        if len(digits) == 11 and digits.startswith("1"):
            return digits[1:]
        if len(digits) >= 10:
            return digits[-10:]
    return ""


def normalize_email(email: str) -> str:
    if not email:
        return ""
    first = email.split(",")[0].strip().lower()
    if "@" not in first or "." not in first.split("@")[-1]:
        return ""
    return first


def build_safer_url(usdot: str = "", mc: str = "") -> str:
    u = normalize_usdot(usdot)
    if u:
        return (
            "https://safer.fmcsa.dot.gov/query.asp?searchtype=ANY"
            f"&query_type=queryCarrierSnapshot&query_param=USDOT&query_string={u}"
        )
    m = normalize_mc(mc)
    if m:
        return (
            "https://safer.fmcsa.dot.gov/query.asp?searchtype=ANY"
            f"&query_type=queryCarrierSnapshot&query_param=MC_MX&query_string={m}"
        )
    return ""


def compute_readiness_score(
    route_confirmed: bool,
    cargo_confirmed: bool,
    match_level: str,
    phone: str,
    email: str,
    usdot: str,
    mc: str,
    fmc: str,
    website: str,
    google_rating: float = 0.0,
) -> int:
    score = 0
    if route_confirmed:
        score += 25
    if cargo_confirmed:
        score += 20
    if match_level == "Exact":
        score += 15
    elif match_level == "High":
        score += 8
    if (phone or "").strip():
        score += 15
    if (email or "").strip():
        score += 10
    if any((x or "").strip() for x in (usdot, mc, fmc)):
        score += 10
    if (website or "").strip() or (google_rating and google_rating >= 4.0):
        score += 5
    return min(score, 100)


def _merge_csv(old_val: str, new_val: str) -> str:
    old_items = [x.strip() for x in (old_val or "").split(",") if x.strip()]
    new_items = [x.strip() for x in (new_val or "").split(",") if x.strip()]
    seen = {x.lower() for x in old_items}
    for item in new_items:
        if item.lower() not in seen:
            old_items.append(item)
            seen.add(item.lower())
    return ", ".join(old_items)


def _best_match_level(a: str, b: str) -> str:
    rank = {"Exact": 3, "High": 2, "Verify": 1}
    return a if rank.get(a, 0) >= rank.get(b, 0) else b


def create_search_run(route_query: str, params_summary: str, engine: str, model_used: str) -> int:
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO search_history (route_query, params_summary, engine, model_used, created_at)
            VALUES (?, ?, ?, ?, ?)
        """, (route_query, params_summary, engine, model_used, now))
        conn.commit()
        return cur.lastrowid


def update_search_run(search_id: int, sources_checked: int, found: int, inserted: int, updated: int, model_used: str = ""):
    with get_conn() as conn:
        if model_used:
            conn.execute("""
                UPDATE search_history
                SET sources_checked = ?, found_count = ?, inserted_count = ?, updated_count = ?, model_used = ?
                WHERE id = ?
            """, (sources_checked, found, inserted, updated, model_used, search_id))
        else:
            conn.execute("""
                UPDATE search_history
                SET sources_checked = ?, found_count = ?, inserted_count = ?, updated_count = ?
                WHERE id = ?
            """, (sources_checked, found, inserted, updated, search_id))
        conn.commit()


def upsert_carriers(items: list, route_query: str, search_id: int) -> Tuple[int, int]:
    inserted, updated = 0, 0
    now = datetime.now().strftime("%Y-%m-%d %H:%M")

    with get_conn() as conn:
        cur = conn.cursor()
        cur.row_factory = sqlite3.Row
        for item in items:
            if not getattr(item, "is_relevant", True):
                continue

            usdot = normalize_usdot(getattr(item, "usdot_number", ""))
            mc = normalize_mc(getattr(item, "mc_number", ""))
            fmc = (getattr(item, "fmc_number", "") or "").strip()
            safer = build_safer_url(usdot, mc)

            n_dom = normalize_domain(item.website) or normalize_domain(item.source_url)
            n_phone = normalize_phone(item.phone)
            n_email = normalize_email(item.email)

            g_rating = float(getattr(item, "google_rating", 0.0) or 0.0)
            g_reviews = int(getattr(item, "review_count", 0) or 0)

            score = compute_readiness_score(
                bool(item.route_confirmed), bool(item.cargo_confirmed),
                item.match_level, item.phone, item.email,
                usdot, mc, fmc, item.website, g_rating
            )

            existing = None
            conditions, params = [], []
            if n_dom:
                conditions.append("(norm_domain != '' AND norm_domain = ?)")
                params.append(n_dom)
            if usdot:
                conditions.append("(norm_usdot != '' AND norm_usdot = ?)")
                params.append(usdot)
            if n_phone:
                conditions.append("(norm_phone != '' AND norm_phone = ?)")
                params.append(n_phone)
            if n_email:
                conditions.append("(norm_email != '' AND norm_email = ?)")
                params.append(n_email)

            if conditions:
                query = f"SELECT * FROM carriers WHERE {' OR '.join(conditions)} LIMIT 1"
                existing = cur.execute(query, params).fetchone()
            else:
                existing = cur.execute(
                    "SELECT * FROM carriers WHERE lower(company_name) = ? AND source_url = ? LIMIT 1",
                    (item.company_name.strip().lower(), item.source_url.strip())
                ).fetchone()

            if existing:
                routes = [r.strip() for r in (existing["route_query"] or "").split(" | ") if r.strip()]
                if route_query not in routes:
                    routes.append(route_query)
                merged_routes = " | ".join(routes)

                extra_srcs = [s.strip() for s in (existing["extra_sources"] or "").split("\n") if s.strip()]
                if item.source_url and item.source_url != existing["source_url"] and item.source_url not in extra_srcs:
                    extra_srcs.append(item.source_url)

                best_level = _best_match_level(existing["match_level"], item.match_level)
                merged_usdot = existing["usdot_number"] or usdot
                merged_mc = existing["mc_number"] or mc
                merged_fmc = existing["fmc_number"] or fmc
                merged_safer = existing["safer_url"] or build_safer_url(merged_usdot, merged_mc)
                merged_phone = _merge_csv(existing["phone"], item.phone)
                merged_email = _merge_csv(existing["email"], item.email)
                merged_website = existing["website"] or item.website.strip()
                best_rating = max(float(existing["google_rating"] or 0.0), g_rating)
                best_reviews = max(int(existing["review_count"] or 0), g_reviews)
                new_route_ok = max(int(existing["route_confirmed"]), int(item.route_confirmed))
                new_cargo_ok = max(int(existing["cargo_confirmed"]), int(item.cargo_confirmed))

                new_score = compute_readiness_score(
                    bool(new_route_ok), bool(new_cargo_ok),
                    best_level, merged_phone, merged_email,
                    merged_usdot, merged_mc, merged_fmc, merged_website, best_rating
                )
                new_evidence = item.evidence if len(item.evidence) > len(existing["evidence"] or "") else existing["evidence"]

                cur.execute("""
                    UPDATE carriers SET
                        norm_domain = COALESCE(NULLIF(norm_domain, ''), ?),
                        norm_usdot = COALESCE(NULLIF(norm_usdot, ''), ?),
                        norm_phone = COALESCE(NULLIF(norm_phone, ''), ?),
                        norm_email = COALESCE(NULLIF(norm_email, ''), ?),
                        route_query = ?,
                        match_level = ?,
                        readiness_score = ?,
                        route_confirmed = ?,
                        cargo_confirmed = ?,
                        usdot_number = ?,
                        mc_number = ?,
                        fmc_number = ?,
                        safer_url = ?,
                        google_rating = ?,
                        review_count = ?,
                        phone = ?,
                        email = ?,
                        whatsapp = ?,
                        telegram = ?,
                        website = ?,
                        headquarters = COALESCE(NULLIF(headquarters, ''), ?),
                        equipment_types = ?,
                        extra_sources = ?,
                        evidence = ?,
                        needs_clarification = ?,
                        last_search_id = ?,
                        updated_at = ?
                    WHERE id = ?
                """, (
                    n_dom, usdot, n_phone, n_email,
                    merged_routes,
                    best_level,
                    new_score,
                    new_route_ok,
                    new_cargo_ok,
                    merged_usdot, merged_mc, merged_fmc, merged_safer,
                    best_rating, best_reviews,
                    merged_phone,
                    merged_email,
                    _merge_csv(existing["whatsapp"], item.whatsapp),
                    _merge_csv(existing["telegram"], item.telegram),
                    merged_website,
                    (getattr(item, "headquarters", "") or "").strip(),
                    _merge_csv(existing["equipment_types"], getattr(item, "equipment_types", "")),
                    "\n".join(extra_srcs),
                    new_evidence,
                    item.needs_clarification or existing["needs_clarification"],
                    search_id,
                    now,
                    existing["id"],
                ))
                updated += 1
            else:
                cur.execute("""
                    INSERT INTO carriers (
                        norm_domain, norm_usdot, norm_phone, norm_email,
                        route_query, company_name, match_level, readiness_score,
                        route_confirmed, cargo_confirmed,
                        usdot_number, mc_number, fmc_number, safer_url,
                        google_rating, review_count,
                        phone, email, whatsapp, telegram, website,
                        headquarters, equipment_types,
                        source_type, source_url, extra_sources,
                        evidence, needs_clarification,
                        status, quoted_rate, transit_time, manager_note,
                        last_search_id, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, 'New', '', '', '', ?, ?, ?)
                """, (
                    n_dom, usdot, n_phone, n_email,
                    route_query, item.company_name.strip(), item.match_level, score,
                    int(item.route_confirmed), int(item.cargo_confirmed),
                    usdot, mc, fmc, safer,
                    g_rating, g_reviews,
                    item.phone.strip(), item.email.strip(),
                    item.whatsapp.strip(), item.telegram.strip(), item.website.strip(),
                    (getattr(item, "headquarters", "") or "").strip(),
                    (getattr(item, "equipment_types", "") or "").strip(),
                    item.source_type, item.source_url.strip(),
                    item.evidence.strip(), item.needs_clarification.strip(),
                    search_id, now, now
                ))
                inserted += 1
        conn.commit()
    return inserted, updated


def add_manual_carrier(data: dict):
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    usdot = normalize_usdot(data.get("usdot_number", ""))
    mc = normalize_mc(data.get("mc_number", ""))
    fmc = (data.get("fmc_number", "") or "").strip()
    safer = build_safer_url(usdot, mc)
    n_dom = normalize_domain(data.get("website", "")) or normalize_domain(data.get("source_url", ""))
    n_phone = normalize_phone(data.get("phone", ""))
    n_email = normalize_email(data.get("email", ""))

    score = compute_readiness_score(
        bool(data.get("route_confirmed", True)),
        bool(data.get("cargo_confirmed", True)),
        data.get("match_level", "Exact"),
        data.get("phone", ""),
        data.get("email", ""),
        usdot, mc, fmc,
        data.get("website", ""),
        0.0
    )

    with get_conn() as conn:
        conn.execute("""
            INSERT INTO carriers (
                norm_domain, norm_usdot, norm_phone, norm_email,
                route_query, company_name, match_level, readiness_score,
                route_confirmed, cargo_confirmed,
                usdot_number, mc_number, fmc_number, safer_url,
                phone, email, whatsapp, telegram, website,
                headquarters, equipment_types,
                source_type, source_url, evidence, needs_clarification,
                status, quoted_rate, transit_time, manager_note,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            n_dom, usdot, n_phone, n_email,
            data.get("route_query", "").strip(),
            data.get("company_name", "").strip(),
            data.get("match_level", "Exact"),
            score,
            int(data.get("route_confirmed", True)),
            int(data.get("cargo_confirmed", True)),
            usdot, mc, fmc, safer,
            data.get("phone", "").strip(),
            data.get("email", "").strip(),
            data.get("whatsapp", "").strip(),
            data.get("telegram", "").strip(),
            data.get("website", "").strip(),
            data.get("headquarters", "").strip(),
            data.get("equipment_types", "").strip(),
            data.get("source_type", "Manual Entry"),
            data.get("source_url", "").strip(),
            data.get("evidence", "Added manually by broker").strip(),
            data.get("needs_clarification", "").strip(),
            data.get("status", "New"),
            data.get("quoted_rate", "").strip(),
            data.get("transit_time", "").strip(),
            data.get("manager_note", "").strip(),
            now, now
        ))
        conn.commit()


def update_carrier_crm(
    carrier_id: int,
    status: str,
    quoted_rate: str,
    transit_time: str,
    manager_note: str,
):
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    with get_conn() as conn:
        conn.execute(
            """UPDATE carriers
               SET status = ?, quoted_rate = ?, transit_time = ?, manager_note = ?, updated_at = ?
               WHERE id = ?""",
            (status, quoted_rate, transit_time, manager_note, now, carrier_id)
        )
        conn.commit()


def update_carrier_status(carrier_id: int, status: str):
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    with get_conn() as conn:
        conn.execute(
            "UPDATE carriers SET status = ?, updated_at = ? WHERE id = ?",
            (status, now, carrier_id)
        )
        conn.commit()


def delete_carriers(ids: List[int]):
    if not ids:
        return
    with get_conn() as conn:
        placeholders = ",".join("?" for _ in ids)
        conn.execute(f"DELETE FROM carriers WHERE id IN ({placeholders})", ids)
        conn.commit()


def get_known_domains() -> Set[str]:
    with get_conn() as conn:
        rows = conn.execute("SELECT DISTINCT norm_domain FROM carriers WHERE norm_domain != ''").fetchall()
    return {r[0] for r in rows}


def load_all_carriers() -> pd.DataFrame:
    with get_conn() as conn:
        return pd.read_sql_query("SELECT * FROM carriers ORDER BY readiness_score DESC, id DESC", conn)


def load_search_history() -> pd.DataFrame:
    with get_conn() as conn:
        return pd.read_sql_query("SELECT * FROM search_history ORDER BY id DESC", conn)
