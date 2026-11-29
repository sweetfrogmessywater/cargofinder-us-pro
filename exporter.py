import io
from typing import Optional

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter


def _safe_str(val) -> str:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return ""
    s = str(val).strip()
    if s.startswith("="):
        return "'" + s
    return s


def build_csv_bytes(df: pd.DataFrame) -> bytes:
    export_cols = [
        "id", "status", "readiness_score", "match_level", "route_query",
        "company_name", "route_confirmed", "cargo_confirmed",
        "usdot_number", "mc_number", "fmc_number", "safer_url",
        "google_rating", "review_count", "phone", "email", "whatsapp",
        "website", "headquarters", "equipment_types",
        "quoted_rate", "transit_time", "source_type", "source_url",
        "evidence", "needs_clarification", "manager_note", "created_at"
    ]
    cols = [c for c in export_cols if c in df.columns]
    return df[cols].to_csv(index=False).encode("utf-8-sig")


def build_excel_report(df: pd.DataFrame, history_df: Optional[pd.DataFrame] = None) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Carrier Database"

    columns_spec = [
        ("id", "ID", 7),
        ("status", "CRM Status", 17),
        ("readiness_score", "Score", 9),
        ("match_level", "Match", 12),
        ("route_query", "Lane / Shipment", 30),
        ("company_name", "Carrier Name", 26),
        ("route_confirmed", "Lane OK", 11),
        ("cargo_confirmed", "Cargo OK", 11),
        ("usdot_number", "USDOT #", 13),
        ("mc_number", "MC #", 12),
        ("fmc_number", "FMC #", 12),
        ("safer_url", "FMCSA SAFER", 20),
        ("google_rating", "Google Rating", 14),
        ("phone", "Phone", 20),
        ("email", "Email", 25),
        ("whatsapp", "WhatsApp", 18),
        ("website", "Website", 26),
        ("headquarters", "HQ / Location", 20),
        ("equipment_types", "Equipment / Services", 24),
        ("quoted_rate", "Quoted Rate ($)", 16),
        ("transit_time", "Transit Time", 15),
        ("source_type", "Source Type", 18),
        ("source_url", "Source URL", 30),
        ("evidence", "Verification Evidence", 40),
        ("needs_clarification", "Items to Clarify", 34),
        ("manager_note", "Broker Notes", 28),
        ("created_at", "Added", 16),
    ]

    active_cols = [c for c in columns_spec if c[0] in df.columns]

    header_fill = PatternFill("solid", fgColor="0F2942")
    header_font = Font(bold=True, color="FFFFFF", size=10)
    thin_side = Side(style="thin", color="D9E1EC")
    cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    match_fills = {
        "Exact": PatternFill("solid", fgColor="DCFCE7"),
        "High": PatternFill("solid", fgColor="FEF9C3"),
        "Verify": PatternFill("solid", fgColor="FFEDD5"),
    }
    link_font = Font(color="0563C1", underline="single", size=10)
    base_font = Font(size=10)

    for col_idx, (_, title, width) in enumerate(active_cols, start=1):
        cell = ws.cell(row=1, column=col_idx, value=title)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = cell_border
        ws.column_dimensions[get_column_letter(col_idx)].width = width
    ws.row_dimensions[1].height = 28

    for row_idx, (_, row) in enumerate(df.iterrows(), start=2):
        for col_idx, (field, _, _) in enumerate(active_cols, start=1):
            raw_val = row.get(field, "")
            if field in ("route_confirmed", "cargo_confirmed"):
                val = "Yes" if raw_val in (1, True, "Yes") else "Verify"
            elif field == "google_rating":
                try:
                    rv = float(raw_val or 0)
                    val = f"{rv:.1f} ★" if rv > 0 else ""
                except Exception:
                    val = ""
            elif field == "safer_url":
                s_url = _safe_str(raw_val)
                val = "Verify FMCSA" if s_url.startswith("http") else ""
            else:
                val = _safe_str(raw_val)

            cell = ws.cell(row=row_idx, column=col_idx, value=val)
            cell.font = base_font
            cell.border = cell_border
            cell.alignment = Alignment(vertical="top", wrap_text=True)

            if field == "match_level" and val in match_fills:
                cell.fill = match_fills[val]
                cell.alignment = Alignment(horizontal="center", vertical="top")

            if field == "readiness_score":
                cell.alignment = Alignment(horizontal="center", vertical="top")
                try:
                    sc = int(float(raw_val or 0))
                    cell.value = sc
                    if sc >= 80:
                        cell.fill = PatternFill("solid", fgColor="DCFCE7")
                    elif sc >= 55:
                        cell.fill = PatternFill("solid", fgColor="FEF9C3")
                except Exception:
                    pass

            if field in ("route_confirmed", "cargo_confirmed", "google_rating"):
                cell.alignment = Alignment(horizontal="center", vertical="top")
                if val == "Yes":
                    cell.fill = PatternFill("solid", fgColor="DCFCE7")

            if field == "safer_url":
                s_url = _safe_str(raw_val)
                if s_url.startswith("http"):
                    cell.hyperlink = s_url
                    cell.font = link_font
                    cell.alignment = Alignment(horizontal="center", vertical="top")

            if field in ("source_url", "website") and val.startswith(("http://", "https://")):
                cell.hyperlink = val
                cell.font = link_font

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(active_cols))}{max(len(df) + 1, 1)}"

    # Sheet 2: Executive Summary
    ws2 = wb.create_sheet("Executive Summary")
    ws2.column_dimensions["A"].width = 34
    ws2.column_dimensions["B"].width = 18

    has_dot = (
        (df["usdot_number"].fillna("").astype(str).str.strip() != "")
        | (df["mc_number"].fillna("").astype(str).str.strip() != "")
        | (df["fmc_number"].fillna("").astype(str).str.strip() != "")
    ) if {"usdot_number", "mc_number", "fmc_number"}.issubset(df.columns) else pd.Series([False] * len(df))

    summary_rows = [
        ("Total Carriers Exported", len(df)),
        ("Exact Lane & Cargo Matches", int((df["match_level"] == "Exact").sum()) if "match_level" in df.columns else 0),
        ("Confirmed Lane Coverage", int((df["route_confirmed"].isin([1, True])).sum()) if "route_confirmed" in df.columns else 0),
        ("With USDOT / MC / FMC License", int(has_dot.sum()) if len(df) else 0),
        ("With Direct Phone Number", int((df["phone"].fillna("").astype(str).str.strip() != "").sum()) if "phone" in df.columns else 0),
        ("With Direct Email", int((df["email"].fillna("").astype(str).str.strip() != "").sum()) if "email" in df.columns else 0),
        ("Approved / Quoted in CRM", int(df["status"].isin(["Quoted", "Approved Carrier"]).sum()) if "status" in df.columns else 0),
    ]

    ws2.cell(row=1, column=1, value="Metric").font = header_font
    ws2.cell(row=1, column=1).fill = header_fill
    ws2.cell(row=1, column=2, value="Value").font = header_font
    ws2.cell(row=1, column=2).fill = header_fill

    for i, (k, v) in enumerate(summary_rows, start=2):
        ws2.cell(row=i, column=1, value=k).border = cell_border
        ws2.cell(row=i, column=2, value=v).border = cell_border

    if history_df is not None and not history_df.empty:
        start_r = len(summary_rows) + 4
        ws2.cell(row=start_r, column=1, value="Recent Search Runs").font = Font(bold=True, size=11)
        h_cols = ["created_at", "route_query", "engine", "sources_checked", "found_count", "inserted_count"]
        h_titles = ["Timestamp", "Lane & Cargo", "Engine", "URLs Checked", "Carriers Found", "New to DB"]
        for c_i, t in enumerate(h_titles, start=1):
            c = ws2.cell(row=start_r + 1, column=c_i, value=t)
            c.fill = header_fill
            c.font = header_font
            ws2.column_dimensions[get_column_letter(c_i)].width = max(ws2.column_dimensions[get_column_letter(c_i)].width or 14, 18)
        for r_i, (_, h_row) in enumerate(history_df.head(30).iterrows(), start=start_r + 2):
            for c_i, col_name in enumerate(h_cols, start=1):
                ws2.cell(row=r_i, column=c_i, value=_safe_str(h_row.get(col_name, ""))).border = cell_border

    output = io.BytesIO()
    wb.save(output)
    return output.getvalue()
