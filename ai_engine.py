import os
import re
import time
from typing import List, Tuple, Literal

from google import genai
from google.genai import types
from pydantic import BaseModel, Field


class QueryPlan(BaseModel):
    web_queries: List[str] = Field(description="List of targeted Google web search queries")
    maps_queries: List[str] = Field(description="2-3 concise Google Maps business search queries (e.g. 'international moving company Los Angeles')")


class CarrierItem(BaseModel):
    company_name: str = Field(description="Official company name or carrier/broker brand name")
    is_relevant: bool = Field(
        description="True ONLY if this is an actual carrier, trucking company, freight forwarder, moving company, or freight broker; False for blogs, top-10 review articles, news, Wikipedia, or job boards"
    )
    match_level: Literal["Exact", "High", "Verify"] = Field(
        description="'Exact' if both lane/corridor AND cargo/equipment type are clearly confirmed; 'High' if lane or corridor is confirmed and profile fits generally; 'Verify' if carrier is real but lane or specs need broker verification"
    )
    route_confirmed: bool = Field(description="True if the source confirms the target lane, reverse lane, or covering corridor (e.g., nationwide US, US-EU, North America)")
    cargo_confirmed: bool = Field(description="True if the source confirms the specific cargo/equipment type or general capability (LTL, FTL, household goods, auto, pallets)")
    usdot_number: str = Field(description="Numeric USDOT number strictly from text/HTML (digits only) or empty string")
    mc_number: str = Field(description="Numeric MC authority number strictly from text/HTML (digits only) or empty string")
    fmc_number: str = Field(description="FMC / OTI ocean freight license number strictly from text/HTML or empty string")
    headquarters: str = Field(description="City, State/Country of carrier HQ or dispatch office if mentioned, else empty string")
    equipment_types: str = Field(description="Short comma-separated equipment/services (e.g., 'Dry Van, Reefer, LTL, White Glove, Ocean LCL') or empty string")
    phone: str = Field(description="Phone numbers comma-separated strictly from text/HTML/Maps or empty string")
    email: str = Field(description="Emails comma-separated strictly from text/HTML or empty string")
    whatsapp: str = Field(description="WhatsApp number or link strictly from text/HTML or empty string")
    telegram: str = Field(description="Telegram handle or link strictly from text/HTML or empty string")
    website: str = Field(description="Official carrier website URL (if found) or empty string")
    google_rating: float = Field(default=0.0, description="Google Maps star rating (e.g. 4.8) if present in VERIFIED GOOGLE MAPS PROFILE, else 0.0")
    review_count: int = Field(default=0, description="Google Maps review count if present in VERIFIED GOOGLE MAPS PROFILE, else 0")
    source_type: Literal["Company Website", "Google Maps", "Freight Directory", "Load Board", "Moving Association", "Social / Community"] = Field(
        description="Source category"
    )
    source_url: str = Field(description="Exact URL copied verbatim from the input 'URL:' line")
    evidence: str = Field(description="Concise 1-2 sentence factual proof from the source confirming lanes, services, or authority")
    needs_clarification: str = Field(
        description="Specific items the broker/dispatcher must verify (e.g., active COI, minimum weight, liftgate availability, customs clearance, exact lane rate). Empty string if everything is clear."
    )


class CarrierBatch(BaseModel):
    carriers: List[CarrierItem] = Field(description="List of verified relevant carriers extracted from the pages")


class RfqDraft(BaseModel):
    subject: str = Field(description="Sharp, professional B2B RFQ email subject line")
    email_body: str = Field(description="Concise, broker-grade RFQ email ready to send")
    sms_whatsapp: str = Field(description="Short 3-4 line SMS / WhatsApp dispatch ping")


def apply_proxy_env(proxy_url: str):
    p = (proxy_url or "").strip()
    if p:
        os.environ["HTTP_PROXY"] = p
        os.environ["HTTPS_PROXY"] = p
    else:
        os.environ.pop("HTTP_PROXY", None)
        os.environ.pop("HTTPS_PROXY", None)


def _format_api_error(err: Exception) -> str:
    msg = str(err)
    if "User location is not supported" in msg or "FAILED_PRECONDITION" in msg:
        return (
            "Google API Geo-Block (400): Your current IP is in an unsupported region. "
            "Set a US/EU proxy in the sidebar, enable VPN TUN mode, or deploy on Streamlit Cloud (US servers)."
        )
    if "API_KEY_INVALID" in msg or "403" in msg:
        return "Invalid Gemini API Key (403). Please verify your key in Google AI Studio."
    if "503" in msg or "UNAVAILABLE" in msg:
        return "Gemini servers are temporarily overloaded (503 UNAVAILABLE). Retry the skipped batch in 1-2 minutes."
    return msg


def test_gemini_connection(api_key: str, model_name: str, proxy_url: str = "") -> Tuple[bool, str]:
    apply_proxy_env(proxy_url)
    try:
        client = genai.Client(api_key=api_key.strip())
        resp = client.models.generate_content(
            model=model_name,
            contents="Reply with one word: OK",
            config=types.GenerateContentConfig(temperature=0.0),
        )
        return True, f"Connected ({model_name}): {(resp.text or 'OK').strip()[:40]}"
    except Exception as e:
        return False, _format_api_error(e)


def _sanitize_queries(queries: List[str], limit: int) -> List[str]:
    cleaned = []
    seen = set()
    for raw in queries:
        q = (raw or "").strip()
        if not q:
            continue
        # Fix hallucinated Telegram paths
        q = re.sub(r"site:(?:https?://)?(?:t\.me|telegram\.me)(?:/[^\s]*)?", "site:t.me/s/", q, flags=re.I)
        # Strip affiliate-magnet buzzwords that pull review blogs instead of real carriers
        q = re.sub(r"\b(best|top\s+\d+|reviews?|cheapest)\b", "", q, flags=re.I)
        q = re.sub(r"\s+", " ", q).strip()
        key = q.lower()
        if q and key not in seen:
            seen.add(key)
            cleaned.append(q)
        if len(cleaned) >= limit:
            break
    return cleaned


def _call_with_retry_and_fallback(
    api_key: str,
    primary_model: str,
    fallback_models: List[str],
    prompt: str,
    schema,
    proxy_url: str = "",
) -> Tuple[object, str]:
    apply_proxy_env(proxy_url)
    client = genai.Client(api_key=api_key.strip())

    models_chain = []
    for m in [primary_model] + list(fallback_models or []):
        m_clean = (m or "").strip()
        if m_clean and m_clean not in models_chain:
            models_chain.append(m_clean)

    dead_models = set()
    round_sleeps = [0, 8, 18, 30]
    last_err = None

    for wait_sec in round_sleeps:
        if wait_sec > 0:
            time.sleep(wait_sec)

        active_models = [m for m in models_chain if m not in dead_models]
        if not active_models:
            break

        for model in active_models:
            try:
                response = client.models.generate_content(
                    model=model,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=schema,
                        temperature=0.1,
                    ),
                )
                if not response.text:
                    raise ValueError("Empty response from Gemini model")
                return schema.model_validate_json(response.text), model
            except Exception as e:
                last_err = e
                err_str = str(e)
                if "User location is not supported" in err_str or "API_KEY_INVALID" in err_str or "403" in err_str:
                    raise RuntimeError(_format_api_error(e))
                if "404" in err_str or "not found" in err_str.lower():
                    dead_models.add(model)
                    continue
                if any(code in err_str for code in ("503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED", "overloaded", "500")):
                    time.sleep(1.0)
                    continue
                time.sleep(1.5)

    raise RuntimeError(f"Gemini API failed after {len(round_sleeps)} retry rounds: {_format_api_error(last_err)}")


def generate_search_queries(
    api_key: str,
    primary_model: str,
    fallback_models: List[str],
    origin: str,
    dest: str,
    cargo: str,
    weight: str,
    extra: str,
    enabled_sources: List[str],
    num_queries: int = 12,
    proxy_url: str = "",
) -> Tuple[List[str], List[str], str]:
    sources_desc = "\n".join(f"- {s}" for s in enabled_sources)
    prompt = f"""
You are a Senior US & International Freight Carrier Sourcing Specialist (OSINT & Logistics Procurement).
Generate {num_queries} high-precision Google web search queries AND 3 concise Google Maps business queries to find REAL carriers, asset-based trucking companies, international movers, or licensed freight forwarders for this shipment:

Lane: {origin} → {dest}
Cargo / Equipment: {cargo}
Weight / Volume: {weight}
Special Requirements: {extra or 'None'}

Target source types selected:
{sources_desc}

STRICT GENERATION RULES:
1. NEVER use words like "best", "top 10", "cheapest", or "reviews" — those return affiliate blogs instead of real carriers.
2. Focus on commercial buyer intent: "request a quote", "USDOT", "freight carrier", "trucking company", "LTL carrier", "expedited", "white glove", "international moving", "freight forwarder", "FMC licensed", "dispatch".
3. Include 2-3 queries covering the REVERSE lane ({dest} to {origin}) — carriers run backhauls both ways.
4. If the lane is international (outside the US), include 2 queries using local destination/origin language terms (e.g., mudanzas, transporte, spedition, transporteur).
5. If Telegram is selected, write strictly `site:t.me/s/ <keywords>` with a space right after `/s/` — NEVER invent channel usernames.
6. If directories/associations are selected, include targeted queries like `site:iamovers.org`, `site:thomasnet.com`, `site:bbb.org`, `site:uship.com` where appropriate for the cargo type.
7. Keep web queries crisp (4-8 words, no unnecessary quotes).
8. For `maps_queries`, generate 3 short local Google Maps searches targeting the origin and destination hubs (e.g. "freight forwarder Los Angeles CA", "LTL trucking company Miami FL", "international moving company New York").
"""
    res, used_model = _call_with_retry_and_fallback(
        api_key, primary_model, fallback_models, prompt, QueryPlan, proxy_url
    )
    web_q = _sanitize_queries(res.web_queries, num_queries)
    maps_q = _sanitize_queries(res.maps_queries, 3)
    return web_q, maps_q, used_model


def analyze_batch(
    api_key: str,
    primary_model: str,
    fallback_models: List[str],
    pages: List[dict],
    route_info: str,
    proxy_url: str = "",
) -> Tuple[List[CarrierItem], str]:
    docs_text = "\n\n" + ("=" * 45 + "\n\n").join([p["content"] for p in pages])
    prompt = f"""
You are a strict US Freight Broker & Logistics Procurement Analyst.
Inspect the scraped web pages and Google Maps profiles below, and extract EVERY legitimate carrier, trucking fleet, moving company, or freight forwarder capable of handling the shipment request.

SHIPMENT REQUEST:
{route_info}

STRICT VERIFICATION & EXTRACTION RULES:
1. Reject noise (`is_relevant=False`): editorial articles, "Top 10 Best Movers" affiliate listicles, news, Wikipedia, job postings, or pages that do not offer actual freight/moving services.
2. Carriers serving the reverse lane or broader corridor (e.g. Nationwide US 48 states, US ↔ Europe, US ↔ Canada/Mexico) ARE RELEVANT. Set `match_level="High"` or `"Verify"` and specify what to confirm in `needs_clarification`.
3. NEVER hallucinate or guess phone numbers, emails, USDOT, MC, or FMC numbers. Extract ONLY what explicitly appears in the page text, "from HTML" block, or "VERIFIED GOOGLE MAPS PROFILE". Leave empty string `""` if absent.
4. If a directory page lists multiple distinct carriers with contacts, return each carrier as its own item with the same `source_url`.
5. Copy `source_url` verbatim from the input `URL:` line.
6. If `VERIFIED GOOGLE MAPS PROFILE` is present, copy `google_rating` and `review_count` accurately and set `source_type="Google Maps"` (unless it's their full company website with deep details, in which case `"Company Website"` is fine).
7. `match_level`:
   - "Exact": Clearly confirms both the lane/corridor AND the specific cargo/equipment type.
   - "High": Lane/corridor confirmed and general profile matches, but weight/specifics aren't explicitly listed.
   - "Verify": Real carrier, but specific lane, authority, or minimum weight needs confirmation.
8. In `needs_clarification`, list concrete broker check items (e.g., "Verify active USDOT/COI ($100k cargo)", "Confirm liftgate & pallet jack", "Confirm customs brokerage included", "Check minimum weight/rate").
9. Write all text fields in crisp, professional American English.

SCRAPED SOURCES TO ANALYZE:
{docs_text}
"""
    res, used_model = _call_with_retry_and_fallback(
        api_key, primary_model, fallback_models, prompt, CarrierBatch, proxy_url
    )
    valid = [
        c for c in res.carriers
        if c.is_relevant and (c.phone or c.email or c.whatsapp or c.telegram or c.website or c.source_url)
    ]
    return valid, used_model


def build_instant_rfq_template(carrier_row: dict, sender_name: str, sender_company: str) -> dict:
    """Zero-API-cost instant RFQ template builder."""
    cname = carrier_row.get("company_name") or "Dispatch Team"
    lane = carrier_row.get("route_query") or "Requested Lane"
    clarify = (carrier_row.get("needs_clarification") or "").strip()
    usdot = (carrier_row.get("usdot_number") or "").strip()

    subject = f"RFQ: {lane} — Rate & Capacity Check"
    clarify_bullet = f"\n- Clarification needed: {clarify}" if clarify else ""
    dot_line = f"\n- Confirm active authority (USDOT #{usdot}) & current COI" if usdot else "\n- Active USDOT / MC / FMC number & Certificate of Insurance (COI)"

    email_body = f"""Hi {cname} team,

We are sourcing carrier capacity for the following shipment and would like to request your all-in rate and availability:

- Lane & Cargo: {lane}
- Requested details: All-in quote, estimated transit time, and earliest pickup window{dot_line}{clarify_bullet}

Please reply with your rate and any accessorials or minimum charges that apply. Ready to book upon confirmation.

Best regards,
{sender_name or 'Logistics Desk'}
{sender_company or ''}""".strip()

    sms = (
        f"Hi {cname}, requesting a quick rate & transit check for: {lane}. "
        f"Do you have capacity? Please share all-in rate"
        + (f" & confirm: {clarify[:90]}" if clarify else "")
        + f". — {sender_name or 'Dispatch'}"
    )
    return {"subject": subject, "email_body": email_body, "sms_whatsapp": sms}


def generate_ai_rfq(
    api_key: str,
    primary_model: str,
    fallback_models: List[str],
    carrier_row: dict,
    sender_name: str,
    sender_company: str,
    extra_notes: str = "",
    proxy_url: str = "",
) -> Tuple[RfqDraft, str]:
    prompt = f"""
Write a sharp, concise B2B Freight Request for Quote (RFQ) email AND a short SMS/WhatsApp dispatch ping from a US logistics broker/shipper to a carrier.

Carrier Name: {carrier_row.get('company_name', '')}
Target Lane & Cargo: {carrier_row.get('route_query', '')}
Carrier Evidence Found: {carrier_row.get('evidence', '')}
USDOT / MC / FMC: {carrier_row.get('usdot_number', '')} / {carrier_row.get('mc_number', '')} / {carrier_row.get('fmc_number', '')}
Specific Items to Clarify: {carrier_row.get('needs_clarification', '')}
Additional Shipment Details: {extra_notes or 'None'}
Sender Name & Company: {sender_name or 'Logistics Coordinator'} / {sender_company or 'Operations Team'}

Rules:
- Sound like an experienced US freight broker/shipper — direct, zero fluff, easy to reply to in 30 seconds.
- Explicitly ask for: all-in rate, transit time, earliest pickup, and the specific items to clarify (plus COI/authority if missing).
- Keep email under 140 words and SMS/WhatsApp under 45 words.
"""
    res, used_model = _call_with_retry_and_fallback(
        api_key, primary_model, fallback_models, prompt, RfqDraft, proxy_url
    )
    return res, used_model
