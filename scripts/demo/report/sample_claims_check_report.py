#!/usr/bin/env python3
"""Build the sample claims check report that the website offers for download.

The numbers come from the same synthetic Texas Medicaid claim file the
"claims results" demo video was recorded on (the file for 2026-12-20), so the
report and the video agree: 22 claims paid above the fee schedule, one claim
paid twice, $203.55 in all. Every member, provider and claim is synthetic, and
the pricing error was planted to show the method.

    python3 scripts/demo/report/sample_claims_check_report.py \
        src/site/media/demo/sample-claims-check-report.pdf
"""
from __future__ import annotations

import collections
import datetime as dt
import importlib.util
import random
import sys
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import (KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table,
                                TableStyle)

HERE = Path(__file__).resolve().parent
FILE_DATE = dt.date(2026, 12, 20)  # the file the results video was recorded on
DUPLICATE_PAID = 108.95  # one well-child visit (99393 + 90460) paid a second time, as in the video

NAVY = colors.HexColor("#0B1F33")
TEAL = colors.HexColor("#0E7490")
INK = colors.HexColor("#1F2933")
MUTED = colors.HexColor("#52606D")
RULE = colors.HexColor("#D5DDE6")
BAND = colors.HexColor("#F1F5F9")
AMBER_BG = colors.HexColor("#FFF7E6")
AMBER = colors.HexColor("#8A5A00")


def load_demo():
    spec = importlib.util.spec_from_file_location("tx_demo", HERE.parent / "texas" / "tx_demo.py")
    tx = importlib.util.module_from_spec(spec)
    saved, sys.argv = sys.argv, ["tx_demo.py"]
    try:
        spec.loader.exec_module(tx)
    finally:
        sys.argv = saved
    return tx


def findings():
    tx = load_demo()
    rng = random.Random(f"48-{FILE_DATE.isoformat()}")
    members, coverages = tx.build_members(random.Random(48), 120, FILE_DATE)
    rows, _ = tx.build_claims(rng, members, coverages, FILE_DATE, 30)
    plan_of = {c["Member id"]: c["Plan identifier"] for c in coverages}
    claims = collections.OrderedDict()
    for r in rows:
        claims.setdefault(r["Claim unique identifier"], []).append(r)

    schedule = tx.SERVICE_BY_CODE["97110"][2]
    core = tx.CORE_STALE_RATES["97110"]
    provider = next(p for p in tx.PROVIDERS if p["kind"] == "therapy")
    out = []
    for cid, lines in claims.items():
        for line in lines:
            if line["Procedure code"] != "97110":
                continue
            units = int(line["Number of units"])
            paid = float(line["Line payment amount"])
            allowed = round(schedule * units, 2)
            out.append({
                "claim": cid, "service": line["Service (from) date"],
                "plan": plan_of[lines[0]["Member id"]].split("-")[0], "units": units,
                "paid": paid, "allowed": allowed, "diff": round(paid - allowed, 2),
            })
    out.sort(key=lambda f: (f["service"], f["claim"]))
    paid_dates = sorted({lines[0]["Claim paid date"] for lines in claims.values()})
    return {
        "rows": out, "provider": provider, "core_rate": core, "schedule_rate": schedule,
        "claims_in_file": len(claims), "paid_from": paid_dates[0], "paid_to": paid_dates[-1],
    }


def money(x: float) -> str:
    return f"${x:,.2f}"


def nice_date(iso: str) -> str:
    d = dt.date.fromisoformat(iso)
    return f"{d:%b} {d.day}, {d.year}"


def build(path: Path) -> None:
    data = findings()
    rows = data["rows"]
    pricing_total = round(sum(r["diff"] for r in rows), 2)
    total = round(pricing_total + DUPLICATE_PAID, 2)
    plans = collections.Counter(r["plan"] for r in rows)
    prov = data["provider"]

    base = ParagraphStyle("base", fontName="Helvetica", fontSize=10, leading=13.5, textColor=INK, alignment=TA_LEFT)
    small = ParagraphStyle("small", parent=base, fontSize=9, leading=12.5, textColor=MUTED)
    h1 = ParagraphStyle("h1", parent=base, fontName="Helvetica-Bold", fontSize=20, leading=24, textColor=NAVY)
    h2 = ParagraphStyle("h2", parent=base, fontName="Helvetica-Bold", fontSize=12.5, leading=16, textColor=NAVY,
                        spaceBefore=11, spaceAfter=5)
    eyebrow = ParagraphStyle("eyebrow", parent=base, fontName="Helvetica-Bold", fontSize=8.5, leading=11,
                             textColor=TEAL)
    cell = ParagraphStyle("cell", parent=base, fontSize=9, leading=11.5)
    cell_b = ParagraphStyle("cellb", parent=cell, fontName="Helvetica-Bold")
    tile_n = ParagraphStyle("tilen", parent=base, fontName="Helvetica-Bold", fontSize=20, leading=24, textColor=NAVY)
    tile_l = ParagraphStyle("tilel", parent=base, fontSize=9, leading=12, textColor=MUTED)

    def table(data_rows, widths, header=True, money_cols=()):
        t = Table(data_rows, colWidths=widths, repeatRows=1 if header else 0)
        style = [
            ("FONT", (0, 0), (-1, -1), "Helvetica", 9),
            ("TEXTCOLOR", (0, 0), (-1, -1), INK),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LINEBELOW", (0, 0), (-1, -1), 0.5, RULE),
            ("TOPPADDING", (0, 0), (-1, -1), 3.5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
        ]
        if header:
            style += [("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 8.5), ("TEXTCOLOR", (0, 0), (-1, 0), MUTED),
                      ("BACKGROUND", (0, 0), (-1, 0), BAND)]
        for c in money_cols:
            style.append(("ALIGN", (c, 0), (c, -1), "RIGHT"))
        t.setStyle(TableStyle(style))
        return t

    story = []
    story.append(Paragraph("CLOUD HEALTH OFFICE · SAMPLE CLAIMS CHECK REPORT", eyebrow))
    story.append(Spacer(1, 6))
    story.append(Paragraph("What a second look at paid claims returned", h1))
    story.append(Spacer(1, 6))
    story.append(Paragraph(
        f"A synthetic Texas Medicaid plan, 120 members, STAR and CHIP. One claim file from the core system, "
        f"{data['claims_in_file']} medical claims paid {nice_date(data['paid_from'])} to "
        f"{nice_date(data['paid_to'])}, priced a second time against the plan's own fee schedule.", base))
    story.append(Spacer(1, 8))

    notice = Table([[Paragraph(
        "<b>Sample only.</b> Every member, provider and claim in this report is synthetic, and the pricing error "
        "was planted to show the method. These figures are not a forecast for any plan. Your number comes from "
        "your own claim file.", ParagraphStyle("n", parent=small, textColor=AMBER))]], colWidths=[7.0 * inch])
    notice.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), AMBER_BG),
                                ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#F0D9A8")),
                                ("LEFTPADDING", (0, 0), (-1, -1), 10), ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                                ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 7)]))
    story.append(notice)
    story.append(Spacer(1, 10))

    tiles = Table([[
        [Paragraph(money(total), tile_n), Paragraph("Possible overpayments", tile_l)],
        [Paragraph(str(len(rows) + 1), tile_n), Paragraph("Claims with a finding", tile_l)],
        [Paragraph("2", tile_n), Paragraph("Reasons, each named on every finding", tile_l)],
        [Paragraph("1", tile_n), Paragraph("Provider behind 22 of the 23", tile_l)],
    ]], colWidths=[1.75 * inch] * 4)
    tiles.setStyle(TableStyle([("BOX", (0, 0), (0, 0), 0.5, RULE), ("BOX", (1, 0), (1, 0), 0.5, RULE),
                               ("BOX", (2, 0), (2, 0), 0.5, RULE), ("BOX", (3, 0), (3, 0), 0.5, RULE),
                               ("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("LEFTPADDING", (0, 0), (-1, -1), 9), ("TOPPADDING", (0, 0), (-1, -1), 6),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 7)]))
    story.append(tiles)

    story.append(Paragraph("Findings by reason", h2))
    story.append(table([
        ["Reason", "Claims", "Amount", "What was found"],
        [Paragraph("Paid above the fee schedule", cell_b), str(len(rows)), money(pricing_total),
         Paragraph(f"Code 97110 (therapeutic exercise) paid at {money(data['core_rate'])} a unit. The loaded "
                   f"schedule allows {money(data['schedule_rate'])}. Two units a claim, "
                   f"{money(rows[0]['diff'])} a claim.", cell)],
        [Paragraph("Paid twice", cell_b), "1", money(DUPLICATE_PAID),
         Paragraph("A well-child visit (99393 with vaccine administration 90460) matching a claim already "
                   "paid for the same member, provider, date and services.", cell)],
        [Paragraph("Total", cell_b), str(len(rows) + 1), money(total), ""],
    ], [1.75 * inch, 0.6 * inch, 0.85 * inch, 3.8 * inch], money_cols=(1, 2)))

    story.append(Paragraph("Findings by provider", h2))
    story.append(table([
        ["Provider", "NPI", "Claims", "Amount"],
        [prov["name"], prov["npi"], str(len(rows)), money(pricing_total)],
        ["One primary care practice", "", "1", money(DUPLICATE_PAID)],
    ], [3.6 * inch, 1.2 * inch, 0.9 * inch, 1.3 * inch], money_cols=(2, 3)))
    story.append(Spacer(1, 6))
    story.append(Paragraph(
        f"The pricing findings split {plans.get('STAR', 0)} STAR and {plans.get('CHIP', 0)} CHIP. All of them come "
        f"from one code at one provider: a rate the core still pays from last year. Correcting the rate in the "
        f"core stops new overpayments; the findings are what was already paid.", base))

    story.append(Paragraph("What happens to each finding", h2))
    steps = [
        ("Review", "A claims analyst opens the finding, sees the core's amount beside the schedule's, and "
                   "approves or rejects it. Who decided, when and why is kept with the finding."),
        ("Back to the core", "Approved findings export as one file for the core system's own mass-adjustment "
                             "process. Cloud Health Office never writes to the core."),
        ("Recovered", "Amounts that come back are recorded against each finding, so the report shows found, "
                      "approved and recovered."),
    ]
    story.append(table([[Paragraph(a, cell_b), Paragraph(b, cell)] for a, b in steps],
                       [1.4 * inch, 5.6 * inch], header=False))

    story.append(PageBreak())
    story.append(Paragraph("CLOUD HEALTH OFFICE · SAMPLE CLAIMS CHECK REPORT", eyebrow))
    story.append(Spacer(1, 6))
    story.append(Paragraph("The pricing findings, claim by claim", h1))
    story.append(Spacer(1, 3))
    story.append(Paragraph(f"{prov['name']}, NPI {prov['npi']}. Code 97110, 2 units on each claim.", small))
    story.append(Spacer(1, 8))
    body = [["Claim", "Service date", "Plan", "Core paid", "Schedule allows", "Difference"]]
    for r in rows:
        body.append([r["claim"], nice_date(r["service"]), r["plan"], money(r["paid"]), money(r["allowed"]),
                     money(r["diff"])])
    body.append(["Total", "", "", money(sum(r["paid"] for r in rows)), money(sum(r["allowed"] for r in rows)),
                 money(pricing_total)])
    t = table(body, [1.55 * inch, 1.25 * inch, 0.7 * inch, 1.1 * inch, 1.3 * inch, 1.1 * inch],
              money_cols=(3, 4, 5))
    t.setStyle(TableStyle([("FONT", (0, -1), (-1, -1), "Helvetica-Bold", 9),
                           ("TOPPADDING", (0, 0), (-1, -1), 2.2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.2)]))
    story.append(t)

    story.append(KeepTogether([
        Paragraph("What your first run needs", h2),
        table([[Paragraph(a, cell_b), Paragraph(b, cell)] for a, b in [
            ("Paid claims", "A file of claims your core already paid, as CPCDS claim files."),
            ("Fee schedules", "The schedules and provider contract rates those claims should have been priced "
                              "from."),
            ("Members and providers", "The members and providers on the claims. An authorization file is "
                                      "optional and adds the authorization checks."),
        ]], [1.6 * inch, 5.4 * inch], header=False),
        Spacer(1, 8),
        Paragraph("The first run on a sample of your own claims is free, and nothing is written to your core. "
                  "Each load has a dry run that writes nothing.", base),
        Spacer(1, 10),
        Paragraph("<b>See what it would return on your claims:</b> cloudhealthoffice.com/services/claims-audit-software",
                  base),
        Spacer(1, 4),
        Paragraph("Cloud Health Office is developed by Aurelianware, Inc. No named health plan customers or "
                  "production deployments are claimed. A finding is a difference to review, not a determination; "
                  "your analysts and your contracts decide what is recovered.", small),
    ]))

    def page(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(MUTED)
        canvas.drawString(0.75 * inch, 0.5 * inch, "Sample report on synthetic data · cloudhealthoffice.com")
        canvas.drawRightString(7.75 * inch, 0.5 * inch, f"Page {doc.page}")
        canvas.restoreState()

    doc = SimpleDocTemplate(str(path), pagesize=letter, leftMargin=0.75 * inch, rightMargin=0.75 * inch,
                            topMargin=0.7 * inch, bottomMargin=0.8 * inch,
                            title="Sample claims check report (synthetic data)", author="Aurelianware, Inc.",
                            subject="What a second look at paid claims returns, on a synthetic Texas Medicaid plan")
    doc.build(story, onFirstPage=page, onLaterPages=page)
    assert abs(total - 203.55) < 0.005, f"report total {total} no longer matches the video's $203.55"


if __name__ == "__main__":
    build(Path(sys.argv[1] if len(sys.argv) > 1 else "sample-claims-check-report.pdf"))
