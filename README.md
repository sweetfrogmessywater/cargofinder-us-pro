# CargoFinder AI Pro (US & Global Edition)

Autonomous AI carrier sourcing, FMCSA/USDOT verification, quote comparison CRM, and 1-click RFQ outreach workbench for freight brokers, 3PLs, relocation specialists, and shippers.

## Key Capabilities
- **Hybrid Google Search + Google Maps Sourcing:** Pulls verified US/local business profiles (phones, addresses, star ratings) alongside organic carrier websites and logistics directories.
- **US Phone & FMCSA Authority Auto-Extraction:** Automatically parses North American phone formats, `/contact` subpages, and USDOT / MC / FMC license numbers with 1-click clickable links to **FMCSA SAFER**.
- **Carrier Readiness Score (0-100) & 4-Factor Deduplication:** Merges duplicates across domain, USDOT, phone, and email while ranking highest-fit carriers first.
- **Built-In Quote CRM & 1-Click RFQ Workbench:** Track quoted rates ($), transit times, broker statuses, bulk-copy emails for outreach, and generate tailored RFQ emails & SMS/WhatsApp pings.
- **Executive Excel & CSV Export:** 2-sheet formatted Excel workbook with clickable FMCSA SAFER & website hyperlinks, plus CRM-ready CSV.

## Quick Start
- **Windows:** Unzip and double-click `START_WINDOWS.bat`
- **macOS / Linux:** `chmod +x start_mac_linux.sh && ./start_mac_linux.sh`
- **Streamlit Community Cloud (Free US Hosting):** Upload folder contents to GitHub -> `share.streamlit.io` -> deploy `app.py` with `GEMINI_API_KEY`, `SERPER_API_KEY`, and `APP_PASSWORD` in Secrets.
- **Client VPS (Docker):**
  ```bash
  export GEMINI_API_KEY="AIza..."
  export SERPER_API_KEY="..."
  export APP_PASSWORD="strong_password"
  docker compose up -d --build
  ```
