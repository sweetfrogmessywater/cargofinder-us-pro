import os
import time
from urllib.parse import quote
from concurrent.futures import ThreadPoolExecutor, as_completed

import pandas as pd
import streamlit as st

import db
import scraper
import ai_engine
import exporter

st.set_page_config(
    page_title="CargoFinder AI Pro — Carrier Sourcing & FMCSA Workbench",
    page_icon="🚚",
    layout="wide",
    initial_sidebar_state="expanded",
)


def get_secret(key: str, default: str = "") -> str:
    val = os.getenv(key, "")
    if val:
        return val
    try:
        return str(st.secrets.get(key, default))
    except Exception:
        return default


def check_auth():
    app_password = get_secret("APP_PASSWORD", "").strip()
    if not app_password:
        return
    if st.session_state.get("authenticated"):
        return
    st.title("🔒 CargoFinder AI Pro — Access Login")
    pwd = st.text_input("Access Password", type="password")
    if st.button("Sign In", type="primary"):
        if pwd == app_password:
            st.session_state["authenticated"] = True
            st.rerun()
        else:
            st.error("Invalid password.")
    st.stop()


db.init_db()
check_auth()

st.markdown("""
<style>
    .block-container { padding-top: 1.4rem; padding-bottom: 2rem; }
    div[data-testid="stMetric"] {
        background-color: #f8fafc;
        border: 1px solid #e2e8f0;
        padding: 12px 16px;
        border-radius: 10px;
    }
</style>
""", unsafe_allow_html=True)

# ==========================================
# SIDEBAR CONFIGURATION
# ==========================================

with st.sidebar:
    st.header("⚙️ Engine & API Keys")

    gemini_key = st.text_input(
        "Gemini API Key *",
        value=get_secret("GEMINI_API_KEY", ""),
        type="password",
        help="Get a free or pay-as-you-go key at aistudio.google.com/apikey",
    )
    serper_key = st.text_input(
        "Serper.dev API Key (Google + Maps)",
        value=get_secret("SERPER_API_KEY", ""),
        type="password",
        help="Unlocks live Google Search + Google Maps Business Profiles (2,500 free queries at serper.dev). Falls back to free DDGS if blank.",
    )

    st.divider()
    st.subheader("🎯 Target Region & AI")
    region_map = {
        "United States (us)": "us",
        "Canada (ca)": "ca",
        "United Kingdom (gb)": "gb",
        "European Union / Global": "global",
        "Mexico (mx)": "mx",
    }
    region_label = st.selectbox("Google Geo-Targeting", list(region_map.keys()), index=0)
    gl_code = region_map[region_label]

    model_options = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]
    primary_model = st.selectbox("Primary AI Model", model_options, index=0)
    use_fallback = st.checkbox("Auto-failover on 503 / 429", value=True)
    extra_fallback = st.text_input(
        "Extra Fallback Model (optional)",
        value="",
        placeholder="e.g. gemini-3.8-flash",
    )

    fallback_models = []
    if use_fallback:
        fallback_models.extend([m for m in model_options if m != primary_model])
        if extra_fallback.strip():
            fallback_models.append(extra_fallback.strip())

    num_queries = st.slider(
        "Web Search Queries",
        min_value=6,
        max_value=16,
        value=12,
        step=2,
        help="More queries = wider coverage across fleets, forwarders, directories, and backhauls.",
    )
    max_urls = st.slider(
        "Verification Depth (Unique Sources)",
        min_value=12,
        max_value=80,
        value=32,
        step=4,
        help="32 sources ≈ 25-30 unique carrier companies (strictly 1 URL per corporate domain).",
    )
    batch_size = st.select_slider(
        "Pages per AI Batch",
        options=[4, 6, 8, 10],
        value=8,
        help="8 pages/batch = only 4 AI calls for 32 sources (faster and minimizes 503 spikes).",
    )
    skip_existing = st.checkbox(
        "Skip domains already in CRM",
        value=False,
        help="Saves API credits when sourcing additional carriers for similar lanes.",
    )

    st.divider()
    with st.expander("🌐 Proxy & Connection Diagnostics", expanded=False):
        proxy_url = st.text_input(
            "HTTP/SOCKS5 Proxy (optional)",
            value=get_secret("PROXY_URL", ""),
            placeholder="http://127.0.0.1:2080",
        )
        if st.button("🔍 Test IP, Serper & Gemini", use_container_width=True):
            ip_info = scraper.check_network_ip(proxy_url)
            if ip_info["ok"]:
                st.info(f"IP: `{ip_info['ip']}` • Country: **{ip_info['country']}**")
            else:
                st.error(f"Network error: {ip_info['error']}")
            if serper_key.strip():
                s_ok, s_msg = scraper.test_serper_connection(serper_key, proxy_url)
                (st.success if s_ok else st.error)(s_msg)
            if gemini_key.strip():
                g_ok, g_msg = ai_engine.test_gemini_connection(gemini_key, primary_model, proxy_url)
                (st.success if g_ok else st.error)(g_msg)
            else:
                st.warning("Enter Gemini API Key to test AI model.")

    engine_label = "Google + Maps (Serper)" if serper_key.strip() else "Free Web (DDGS)"
    st.caption(f"Active Engine: **{engine_label}**")


# ==========================================
# HEADER & TABS
# ==========================================

st.title("🚚 CargoFinder AI Pro")
st.caption("Autonomous Carrier Sourcing, FMCSA/USDOT Verification, Quote CRM & 1-Click RFQ Workbench")

if not serper_key.strip():
    st.info(
        "Running in **Free DDGS Mode**. Add a **Serper.dev API Key** in the sidebar (2,500 free queries, no card required) "
        "to unlock live **Google Search + Google Maps Business Profiles** with verified US phones & star ratings."
    )

tab_search, tab_crm, tab_rfq, tab_history = st.tabs([
    "🔎 Carrier Search",
    "🗂️ Carrier CRM & Quotes",
    "✉️ RFQ Outreach",
    "📜 Search History",
])


# ==========================================
# TAB 1: CARRIER SEARCH
# ==========================================

with tab_search:
    with st.form("search_form", clear_on_submit=False):
        c1, c2 = st.columns(2)
        origin = c1.text_input("Origin *", value="Los Angeles, CA", placeholder="City, State or Country (e.g. Miami, FL / New York, NY)")
        dest = c2.text_input("Destination *", value="London, UK", placeholder="City, State or Country (e.g. Chicago, IL / Madrid, Spain)")

        c3, c4 = st.columns(2)
        cargo_presets = [
            "Household Goods / International Moving",
            "LTL / Partial Pallet Load",
            "FTL — Dry Van / Reefer / Flatbed",
            "Hotshot / Expedited Sprinter Van",
            "Auto Transport / Vehicles & Machinery",
            "White-Glove / High-Value Freight",
            "Air / Ocean Freight (LCL / FCL)",
            "Custom Cargo...",
        ]
        cargo_choice = c3.selectbox("Cargo / Equipment Type *", cargo_presets, index=0)
        weight = c4.text_input("Weight / Volume *", value="1,200 lbs / 2 pallets", placeholder="e.g. 500 lbs, 3 pallets, 40ft container, 200 cu ft")

        custom_cargo = st.text_input(
            "Cargo Specifics (optional or if 'Custom Cargo' selected)",
            placeholder="e.g. Temperature controlled 38°F, fragile fine art, lithium batteries, crated machinery...",
        )
        extra = st.text_input(
            "Special Requirements / Accessorials",
            placeholder="e.g. Door-to-door, customs clearance, liftgate required, residential pickup, active USDOT & $100k COI...",
        )

        st.markdown("**Source Channels to Scan:**")
        sc1, sc2, sc3 = st.columns(3)
        src_sites = sc1.checkbox("Carrier & Forwarder Websites", value=True)
        src_gmaps = sc1.checkbox("Google Maps Profiles (Serper)", value=True)
        src_dirs = sc2.checkbox("Directories & Associations (IAM, BBB, Thomasnet)", value=True)
        src_boards = sc2.checkbox("Specialty Boards & Brokers (uShip, LTL/Hotshot)", value=True)
        src_intl = sc3.checkbox("Local-Language / International Sites", value=True)
        src_tg = sc3.checkbox("Public Telegram Channels (Int'l corridors)", value=False)

        submitted = st.form_submit_button("🚀 Find & Verify Carriers", type="primary", use_container_width=True)

    if submitted:
        if not gemini_key.strip():
            st.error("Please enter your **Gemini API Key** in the left sidebar.")
            st.stop()
        if not origin.strip() or not dest.strip():
            st.error("Please fill in both **Origin** and **Destination**.")
            st.stop()

        cargo_final = custom_cargo.strip() if cargo_choice == "Custom Cargo..." and custom_cargo.strip() else (
            f"{cargo_choice} ({custom_cargo.strip()})" if custom_cargo.strip() else cargo_choice
        )

        enabled_sources = []
        if src_sites:
            enabled_sources.append("Asset-based carrier, trucking fleet, moving company, and freight forwarder websites (forward & reverse lanes)")
        if src_gmaps:
            enabled_sources.append("Google Maps local business profiles near origin and destination hubs")
        if src_dirs:
            enabled_sources.append("Logistics directories & associations (IAMovers, FIDI, WCA, BBB, Thomasnet, FMCSA-registered carriers)")
        if src_boards:
            enabled_sources.append("Specialty freight marketplaces, LTL/hotshot/auto transport brokers, and load directories")
        if src_intl:
            enabled_sources.append("Local-language carriers in origin/destination countries for international corridors")
        if src_tg:
            enabled_sources.append("Public Telegram logistics channels using strictly `site:t.me/s/ <keywords>`")
        if not enabled_sources:
            enabled_sources.append("Carrier and freight forwarder websites")

        route_label = f"{origin.strip()} → {dest.strip()} | {cargo_final} ({weight.strip()})"
        route_full = f"{route_label}. Requirements: {extra.strip() or 'Standard commercial terms'}"

        search_id = db.create_search_run(route_label, extra.strip(), engine_label, primary_model)
        progress = st.progress(5, text="1/4. Generating targeted sourcing queries...")
        log_box = st.status("Running carrier discovery & FMCSA verification pipeline...", expanded=True)

        try:
            web_queries, maps_queries, used_model = ai_engine.generate_search_queries(
                gemini_key, primary_model, fallback_models,
                origin.strip(), dest.strip(), cargo_final, weight.strip(), extra.strip(),
                enabled_sources, num_queries=num_queries, proxy_url=proxy_url
            )
            if not src_gmaps:
                maps_queries = []
            log_box.write(f"**Generated {len(web_queries)} Web queries + {len(maps_queries)} Google Maps queries ({used_model}):**")
        except Exception as e:
            log_box.update(label="Query generation failed", state="error")
            st.error(str(e))
            st.stop()

        progress.progress(20, text=f"2/4. Searching Google & Maps ({engine_label})...")
        known_domains = db.get_known_domains() if skip_existing else set()
        candidates, query_stats = scraper.search_sources(
            web_queries=web_queries,
            maps_queries=maps_queries,
            serper_key=serper_key,
            max_total=max_urls,
            proxy_url=proxy_url,
            gl=gl_code,
            skip_domains=known_domains,
        )
        for q_label, cnt in query_stats.items():
            log_box.write(f"• `{q_label}` — **{cnt}** hits")
        log_box.write(f"**Selected {len(candidates)} unique carrier sources (Round-Robin, 1 URL/domain)**")

        if not candidates:
            log_box.update(label="No sources found", state="error")
            st.warning("No candidate sources found. Add a Serper.dev key or broaden your lane description.")
            st.stop()

        progress.progress(45, text=f"3/4. Scraping {len(candidates)} pages, /contact subpages & USDOT/MC numbers...")
        scraped_pages = []
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [
                pool.submit(
                    scraper.fetch_and_parse_page,
                    c["url"], c["snippet"], proxy_url, c.get("gmaps_meta")
                )
                for c in candidates
            ]
            for fut in as_completed(futures):
                scraped_pages.append(fut.result())

        # Prioritize pages with direct contacts or Google Maps metadata
        scraped_pages.sort(key=lambda p: (not p["has_contacts"], not p["has_text"]))
        readable_n = sum(1 for p in scraped_pages if p["has_text"])
        contacts_n = sum(1 for p in scraped_pages if p["has_contacts"])
        log_box.write(f"Parsed **{readable_n}/{len(scraped_pages)}** pages (**{contacts_n}** with direct phone/email extracted)")

        progress.progress(62, text="4/4. AI verification of lanes, cargo capabilities, contacts & licenses...")
        found_items = []
        failed_batches = []
        total_inserted, total_updated = 0, 0
        batches = [scraped_pages[i:i + batch_size] for i in range(0, len(scraped_pages), batch_size)]

        for idx, batch in enumerate(batches, start=1):
            pct = 62 + int(35 * idx / len(batches))
            progress.progress(pct, text=f"4/4. Verifying batch {idx}/{len(batches)} ({len(batch)} sources)...")
            try:
                batch_res, used_model = ai_engine.analyze_batch(
                    gemini_key, primary_model, fallback_models, batch, route_full, proxy_url
                )
                if batch_res:
                    ins, upd = db.upsert_carriers(batch_res, route_label, search_id)
                    total_inserted += ins
                    total_updated += upd
                    found_items.extend(batch_res)
                log_box.write(f"✅ Batch {idx}/{len(batches)} ({used_model}): verified **{len(batch_res)}** carriers.")
            except Exception as e:
                failed_batches.append(batch)
                log_box.write(f"⚠️ Batch {idx}/{len(batches)} skipped ({len(batch)} sources): {e}")

            db.update_search_run(
                search_id, len(scraped_pages), len(found_items),
                total_inserted, total_updated, used_model
            )
            if idx < len(batches):
                time.sleep(2.0)

        progress.progress(100, text="Sourcing & verification complete!")
        log_box.update(
            label=f"Done: checked {len(scraped_pages)} sources → verified {len(found_items)} carriers"
                  + (f" ({len(failed_batches)} batches skipped)" if failed_batches else ""),
            state="complete" if not failed_batches else "error",
            expanded=bool(failed_batches),
        )

        # Enrich session items with computed score & FMCSA SAFER URL for immediate display
        enriched_dicts = []
        for c in found_items:
            d = c.model_dump()
            d["usdot_number"] = db.normalize_usdot(d.get("usdot_number", ""))
            d["mc_number"] = db.normalize_mc(d.get("mc_number", ""))
            d["safer_url"] = db.build_safer_url(d["usdot_number"], d["mc_number"])
            d["readiness_score"] = db.compute_readiness_score(
                bool(d["route_confirmed"]), bool(d["cargo_confirmed"]),
                d["match_level"], d["phone"], d["email"],
                d["usdot_number"], d["mc_number"], d.get("fmc_number", ""),
                d["website"], float(d.get("google_rating", 0.0) or 0.0)
            )
            d["route_query"] = route_label
            enriched_dicts.append(d)

        st.session_state["last_search"] = {
            "search_id": search_id,
            "route_label": route_label,
            "route_full": route_full,
            "filename": f"carriers_{origin.strip().replace(' ', '_')}_{dest.strip().replace(' ', '_')}",
            "stats": [len(scraped_pages), len(found_items), total_inserted, total_updated],
            "items": enriched_dicts,
            "failed_batches": failed_batches,
        }

    # Render latest search results + retry button for failed batches
    if "last_search" in st.session_state:
        last = st.session_state["last_search"]
        failed_batches = last.get("failed_batches", [])

        if failed_batches:
            st.warning(
                f"Gemini returned 503/429 on **{len(failed_batches)}** batch(es) "
                f"({sum(len(b) for b in failed_batches)} already scraped pages). Wait 30-60s and click below to finish them."
            )
            if st.button("♻️ Retry Failed Batches (No Re-Scraping)", type="primary"):
                still_failed = []
                r_prog = st.progress(0, text="Retrying skipped batches...")
                for r_i, batch in enumerate(failed_batches, start=1):
                    r_prog.progress(int(100 * r_i / len(failed_batches)), text=f"Retrying batch {r_i}/{len(failed_batches)}...")
                    try:
                        b_res, used_m = ai_engine.analyze_batch(
                            gemini_key, primary_model, fallback_models, batch, last["route_full"], proxy_url
                        )
                        if b_res:
                            ins, upd = db.upsert_carriers(b_res, last["route_label"], last["search_id"])
                            for c in b_res:
                                d = c.model_dump()
                                d["usdot_number"] = db.normalize_usdot(d.get("usdot_number", ""))
                                d["mc_number"] = db.normalize_mc(d.get("mc_number", ""))
                                d["safer_url"] = db.build_safer_url(d["usdot_number"], d["mc_number"])
                                d["readiness_score"] = db.compute_readiness_score(
                                    bool(d["route_confirmed"]), bool(d["cargo_confirmed"]),
                                    d["match_level"], d["phone"], d["email"],
                                    d["usdot_number"], d["mc_number"], d.get("fmc_number", ""),
                                    d["website"], float(d.get("google_rating", 0.0) or 0.0)
                                )
                                d["route_query"] = last["route_label"]
                                last["items"].append(d)
                            last["stats"][1] += len(b_res)
                            last["stats"][2] += ins
                            last["stats"][3] += upd
                            db.update_search_run(
                                last["search_id"], last["stats"][0], last["stats"][1],
                                last["stats"][2], last["stats"][3], used_m
                            )
                    except Exception as e:
                        still_failed.append(batch)
                        st.error(f"Batch {r_i} failed again: {e}")
                    if r_i < len(failed_batches):
                        time.sleep(2.5)
                last["failed_batches"] = still_failed
                st.rerun()

        checked_n, found_n, ins_n, upd_n = last["stats"]
        st.divider()
        st.subheader(f"Results: {last['route_label']}")

        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Sources Checked", checked_n)
        m2.metric("Carriers Verified", found_n)
        m3.metric("New in CRM", ins_n)
        m4.metric("Duplicates Merged", upd_n)

        res_df = pd.DataFrame(last["items"]) if last["items"] else pd.DataFrame()
        if not res_df.empty:
            res_df = res_df.sort_values(by="readiness_score", ascending=False)
            show_cols = [
                "readiness_score", "company_name", "match_level", "route_confirmed", "cargo_confirmed",
                "usdot_number", "mc_number", "safer_url", "google_rating",
                "phone", "email", "website", "source_type", "source_url",
                "evidence", "needs_clarification"
            ]
            st.dataframe(
                res_df[show_cols],
                use_container_width=True,
                hide_index=True,
                column_config={
                    "readiness_score": st.column_config.ProgressColumn("Score", min_value=0, max_value=100, format="%d"),
                    "company_name": "Carrier",
                    "match_level": "Match",
                    "route_confirmed": st.column_config.CheckboxColumn("Lane ✓"),
                    "cargo_confirmed": st.column_config.CheckboxColumn("Cargo ✓"),
                    "usdot_number": "USDOT #",
                    "mc_number": "MC #",
                    "safer_url": st.column_config.LinkColumn("FMCSA", display_text="SAFER ↗"),
                    "google_rating": st.column_config.NumberColumn("Rating", format="%.1f ★"),
                    "phone": "Phone",
                    "email": "Email",
                    "website": st.column_config.LinkColumn("Website"),
                    "source_type": "Source",
                    "source_url": st.column_config.LinkColumn("Source Link"),
                    "evidence": "Proof",
                    "needs_clarification": "Verify with Carrier",
                },
            )
            dl1, dl2 = st.columns(2)
            dl1.download_button(
                "📥 Download Executive Report (.xlsx)",
                data=exporter.build_excel_report(res_df),
                file_name=f"{last['filename']}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                type="primary",
                use_container_width=True,
            )
            dl2.download_button(
                "📄 Download CSV (CRM / Instantly / Apollo)",
                data=exporter.build_csv_bytes(res_df),
                file_name=f"{last['filename']}.csv",
                mime="text/csv",
                use_container_width=True,
            )
        else:
            st.info("No relevant carriers with contacts were extracted from this run.")


# ==========================================
# TAB 2: CARRIER CRM & QUOTES
# ==========================================

with tab_crm:
    df_all = db.load_all_carriers()
    history_df = db.load_search_history()

    if df_all.empty:
        st.info("Your carrier CRM is empty. Run your first search in the **Carrier Search** tab or add a carrier manually below.")
    else:
        has_lic = (
            (df_all["usdot_number"].fillna("").astype(str).str.strip() != "")
            | (df_all["mc_number"].fillna("").astype(str).str.strip() != "")
            | (df_all["fmc_number"].fillna("").astype(str).str.strip() != "")
        )
        has_direct = (
            (df_all["phone"].fillna("").astype(str).str.strip() != "")
            | (df_all["email"].fillna("").astype(str).str.strip() != "")
        )

        k1, k2, k3, k4, k5 = st.columns(5)
        k1.metric("Total Carriers", len(df_all))
        k2.metric("Exact Matches", int((df_all["match_level"] == "Exact").sum()))
        k3.metric("FMCSA / FMC Licensed", int(has_lic.sum()))
        k4.metric("Direct Phone / Email", int(has_direct.sum()))
        k5.metric("Quoted / Approved", int(df_all["status"].isin(["Quoted", "Approved Carrier"]).sum()))

        f1, f2, f3, f4 = st.columns([2, 1.1, 1.2, 1.2])
        q_filter = f1.text_input("Filter CRM (name, lane, USDOT, phone, equipment, notes)")
        match_filter = f2.multiselect("Match Level", ["Exact", "High", "Verify"])
        status_filter = f3.multiselect("CRM Status", db.CRM_STATUSES)
        source_filter = f4.multiselect("Source Type", sorted(df_all["source_type"].dropna().unique().tolist()))

        chk1, chk2, chk3 = st.columns(3)
        only_lane = chk1.checkbox("Confirmed lane only")
        only_licensed = chk2.checkbox("USDOT / MC / FMC detected only")
        only_email = chk3.checkbox("Has direct email (ready for RFQ)")

        filtered = df_all.copy()
        if q_filter.strip():
            mask = filtered.astype(str).apply(
                lambda col: col.str.contains(q_filter.strip(), case=False, na=False)
            ).any(axis=1)
            filtered = filtered[mask]
        if match_filter:
            filtered = filtered[filtered["match_level"].isin(match_filter)]
        if status_filter:
            filtered = filtered[filtered["status"].isin(status_filter)]
        if source_filter:
            filtered = filtered[filtered["source_type"].isin(source_filter)]
        if only_lane:
            filtered = filtered[filtered["route_confirmed"] == 1]
        if only_licensed:
            f_lic = (
                (filtered["usdot_number"].fillna("").astype(str).str.strip() != "")
                | (filtered["mc_number"].fillna("").astype(str).str.strip() != "")
                | (filtered["fmc_number"].fillna("").astype(str).str.strip() != "")
            )
            filtered = filtered[f_lic]
        if only_email:
            filtered = filtered[filtered["email"].fillna("").astype(str).str.strip() != ""]

        st.caption(
            f"Showing **{len(filtered)}** of {len(df_all)} carriers (sorted by Readiness Score). "
            "Edit **Status**, **Quoted Rate ($)**, **Transit Time**, and **Broker Notes** directly in the grid."
        )

        display_df = filtered.copy()
        display_df["route_confirmed"] = display_df["route_confirmed"].astype(bool)
        display_df["cargo_confirmed"] = display_df["cargo_confirmed"].astype(bool)

        crm_cols = [
            "id", "status", "readiness_score", "match_level", "company_name", "route_query",
            "quoted_rate", "transit_time", "usdot_number", "mc_number", "safer_url",
            "google_rating", "phone", "email", "website", "headquarters", "equipment_types",
            "source_type", "source_url", "evidence", "needs_clarification", "manager_note"
        ]
        editable_cols = {"status", "quoted_rate", "transit_time", "manager_note"}
        readonly_cols = [c for c in crm_cols if c not in editable_cols]

        edited_df = st.data_editor(
            display_df[crm_cols],
            use_container_width=True,
            hide_index=True,
            disabled=readonly_cols,
            key="crm_editor_us",
            column_config={
                "id": st.column_config.NumberColumn("ID", width="small"),
                "status": st.column_config.SelectboxColumn("CRM Status", options=db.CRM_STATUSES, required=True),
                "readiness_score": st.column_config.ProgressColumn("Score", min_value=0, max_value=100, format="%d"),
                "match_level": "Match",
                "company_name": "Carrier Name",
                "route_query": "Lane / Shipment",
                "quoted_rate": st.column_config.TextColumn("Quoted Rate ($)", width="small"),
                "transit_time": st.column_config.TextColumn("Transit Time", width="small"),
                "usdot_number": "USDOT #",
                "mc_number": "MC #",
                "safer_url": st.column_config.LinkColumn("FMCSA", display_text="SAFER ↗"),
                "google_rating": st.column_config.NumberColumn("Rating", format="%.1f ★"),
                "phone": "Phone",
                "email": "Email",
                "website": st.column_config.LinkColumn("Website"),
                "headquarters": "HQ",
                "equipment_types": "Equipment",
                "source_type": "Source",
                "source_url": st.column_config.LinkColumn("Source Link"),
                "evidence": "Proof",
                "needs_clarification": "Verify",
                "manager_note": st.column_config.TextColumn("Broker Notes", width="medium"),
            },
        )

        act1, act2, act3, act4 = st.columns([1.3, 1.3, 1.1, 1.1])
        if act1.button("💾 Save CRM & Quotes", type="primary", use_container_width=True):
            orig_map = display_df.set_index("id")[["status", "quoted_rate", "transit_time", "manager_note"]].to_dict("index")
            changed = 0
            for _, row in edited_df.iterrows():
                rid = int(row["id"])
                ns = str(row["status"])
                nr = str(row["quoted_rate"] or "")
                nt = str(row["transit_time"] or "")
                nn = str(row["manager_note"] or "")
                o = orig_map[rid]
                if (
                    o["status"] != ns
                    or str(o["quoted_rate"] or "") != nr
                    or str(o["transit_time"] or "") != nt
                    or str(o["manager_note"] or "") != nn
                ):
                    db.update_carrier_crm(rid, ns, nr, nt, nn)
                    changed += 1
            if changed:
                st.success(f"Saved {changed} updated carrier record(s).")
                time.sleep(0.4)
                st.rerun()
            else:
                st.info("No changes to save.")

        act2.download_button(
            "📥 Export Excel (.xlsx)",
            data=exporter.build_excel_report(filtered, history_df),
            file_name="cargofinder_us_database.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
        )
        act3.download_button(
            "📄 Export CSV",
            data=exporter.build_csv_bytes(filtered),
            file_name="cargofinder_us_database.csv",
            mime="text/csv",
            use_container_width=True,
        )

        with act4.expander("🗑️ Delete"):
            del_ids = st.multiselect("Carrier IDs to delete", options=filtered["id"].tolist())
            if st.button("Delete Selected", type="secondary"):
                db.delete_carriers([int(x) for x in del_ids])
                st.rerun()

        # Quick Bulk Email Copy for BCC / Outreach tools
        all_emails = []
        for raw_e in filtered["email"].dropna().astype(str):
            for part in raw_e.split(","):
                p = part.strip()
                if "@" in p and p.lower() not in {x.lower() for x in all_emails}:
                    all_emails.append(p)
        if all_emails:
            with st.expander(f"📋 Bulk Copy Emails ({len(all_emails)} verified emails for BCC / Instantly / Outlook)"):
                st.code(", ".join(all_emails), language="text")

    with st.expander("➕ Add Carrier Manually"):
        with st.form("manual_add_us", clear_on_submit=True):
            mc1, mc2, mc3 = st.columns(3)
            m_name = mc1.text_input("Carrier Name *")
            m_route = mc2.text_input("Lane / Corridor *", placeholder="Los Angeles, CA → Miami, FL")
            m_phone = mc3.text_input("Phone")

            mc4, mc5, mc6 = st.columns(3)
            m_email = mc4.text_input("Email")
            m_usdot = mc5.text_input("USDOT # (optional)")
            m_mc = mc6.text_input("MC # (optional)")

            mc7, mc8, mc9 = st.columns(3)
            m_site = mc7.text_input("Website / Source URL")
            m_rate = mc8.text_input("Quoted Rate ($)")
            m_note = mc9.text_input("Broker Notes")

            if st.form_submit_button("Add to CRM"):
                if not m_name.strip() or not m_route.strip():
                    st.error("Carrier Name and Lane are required.")
                else:
                    db.add_manual_carrier({
                        "company_name": m_name,
                        "route_query": m_route,
                        "phone": m_phone,
                        "email": m_email,
                        "usdot_number": m_usdot,
                        "mc_number": m_mc,
                        "website": m_site,
                        "source_url": m_site,
                        "quoted_rate": m_rate,
                        "manager_note": m_note,
                    })
                    st.success("Carrier added to CRM.")
                    st.rerun()


# ==========================================
# TAB 3: 1-CLICK RFQ OUTREACH WORKBENCH
# ==========================================

with tab_rfq:
    df_rfq = db.load_all_carriers()
    if df_rfq.empty:
        st.info("Run a search first to generate personalized RFQ emails and dispatch pings for your carriers.")
    else:
        st.subheader("✉️ 1-Click RFQ Generator (Email & SMS/WhatsApp)")
        st.caption("Pick any carrier from your database to draft a tailored Request for Quote with auto-injected verification questions.")

        r_c1, r_c2 = st.columns(2)
        sender_name = r_c1.text_input("Your Name", value="Alex Morgan")
        sender_company = r_c2.text_input("Your Company", value="Global Freight Desk")

        carrier_labels = {
            int(row["id"]): f"#{int(row['id'])} | {row['company_name']} ({row['match_level']}, Score {row['readiness_score']}) — {row['email'] or row['phone'] or 'No direct contact'}"
            for _, row in df_rfq.iterrows()
        }
        selected_cid = st.selectbox("Select Carrier", options=list(carrier_labels.keys()), format_func=lambda x: carrier_labels[x])
        selected_row = df_rfq[df_rfq["id"] == selected_cid].iloc[0].to_dict()

        extra_rfq = st.text_input(
            "Extra Shipment Specs for this RFQ (optional)",
            placeholder="e.g. Ready date Nov 30, stackable pallets 48x40x50 in, commercial invoice ready...",
        )

        b1, b2, b3 = st.columns([1.2, 1.2, 1.2])
        if b1.button("⚡ Instant RFQ Draft (Free / 0 API)", use_container_width=True):
            st.session_state["rfq_output"] = ai_engine.build_instant_rfq_template(selected_row, sender_name, sender_company)
            st.session_state["rfq_cid"] = selected_cid

        if b2.button("✨ AI-Tailored RFQ (Gemini)", type="primary", use_container_width=True):
            if not gemini_key.strip():
                st.error("Enter Gemini API Key in the sidebar for AI drafting, or use Instant RFQ Draft.")
            else:
                with st.spinner("Drafting tailored RFQ..."):
                    try:
                        draft, _ = ai_engine.generate_ai_rfq(
                            gemini_key, primary_model, fallback_models,
                            selected_row, sender_name, sender_company, extra_rfq, proxy_url
                        )
                        st.session_state["rfq_output"] = draft.model_dump()
                        st.session_state["rfq_cid"] = selected_cid
                    except Exception as e:
                        st.error(str(e))

        if b3.button("✅ Mark Carrier as 'RFQ Sent'", use_container_width=True):
            db.update_carrier_status(selected_cid, "RFQ Sent")
            st.success(f"Carrier #{selected_cid} status updated to **RFQ Sent**.")
            time.sleep(0.4)
            st.rerun()

        # Auto-preview instant template if nothing generated yet for this carrier
        if st.session_state.get("rfq_cid") != selected_cid:
            st.session_state["rfq_output"] = ai_engine.build_instant_rfq_template(selected_row, sender_name, sender_company)
            st.session_state["rfq_cid"] = selected_cid

        out = st.session_state["rfq_output"]
        st.divider()
        e_col, s_col = st.columns([1.5, 1])

        with e_col:
            st.markdown("**📧 RFQ Email**")
            subj_val = st.text_input("Subject", value=out["subject"], key=f"subj_{selected_cid}")
            body_val = st.text_area("Email Body", value=out["email_body"], height=260, key=f"body_{selected_cid}")

            target_email = (selected_row.get("email") or "").split(",")[0].strip()
            if target_email:
                mailto_url = f"mailto:{target_email}?subject={quote(subj_val)}&body={quote(body_val)}"
                st.link_button(f"📤 Open in Mail Client ({target_email})", mailto_url, type="primary")
            else:
                st.caption("No email on file for this carrier — use phone/SMS or website quote form.")

        with s_col:
            st.markdown("**💬 SMS / WhatsApp Dispatch Ping**")
            st.text_area("Message", value=out["sms_whatsapp"], height=160, key=f"sms_{selected_cid}")
            if selected_row.get("phone"):
                st.info(f"📞 Direct Phone: **{selected_row['phone']}**")
            if selected_row.get("safer_url"):
                st.link_button("🛡️ Verify Authority on FMCSA SAFER", selected_row["safer_url"])


# ==========================================
# TAB 4: SEARCH HISTORY
# ==========================================

with tab_history:
    hist = db.load_search_history()
    if hist.empty:
        st.info("No search history yet.")
    else:
        st.dataframe(
            hist[["id", "created_at", "route_query", "engine", "model_used", "sources_checked", "found_count", "inserted_count", "updated_count"]],
            use_container_width=True,
            hide_index=True,
            column_config={
                "id": "#",
                "created_at": "Timestamp",
                "route_query": "Lane & Cargo",
                "engine": "Search Engine",
                "model_used": "AI Model",
                "sources_checked": "Sources Checked",
                "found_count": "Verified Carriers",
                "inserted_count": "New in CRM",
                "updated_count": "Merged Duplicates",
            },
        )
