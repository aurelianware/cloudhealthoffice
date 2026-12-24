#!/usr/bin/env python3
"""Texas Medicaid demo for Cloud Health Office (synthetic data only).

Builds and loads a Texas Medicaid shaped demo into the GKE demo cluster's
`demo` tenant: a plan's core sends a daily CPCDS file drop, CHO serves it
through the CMS-0057-F APIs, shadow-adjudicates the claims against the core's
answers, and runs prior authorizations on the Texas Medicaid decision clocks
(Tex. Gov't Code ch. 540, PR #1863). The runbook and the click-through script
are in docs/deploy/TEXAS-MEDICAID-DEMO.md.

Standard library only. Talks to the services through the local ports that
`scripts/demo/texas/demo.sh connect` opens.

  tx_demo.py generate [--out DIR] [--date YYYY-MM-DD]
                        Write one day's synthetic drop: members, coverages,
                        medical and pharmacy claims, UM authorization history
  tx_demo.py setup      Benefit plans (STAR, STAR Kids, CHIP), the network and
                        its providers, plan code mappings, the fee schedule,
                        and the tenant's drop and shadow settings. Idempotent
  tx_demo.py drop-run   Load what is waiting in the drop now and print the run
                        (--expect NAMES: wait until those files are loaded, by any run)
  tx_demo.py seed-pa    Open prior authorizations on each Texas decision clock
  tx_demo.py report     Drop freshness, the latest shadow run, the PA clocks
  tx_demo.py fhir       Patient Access reads for one synthetic member

Every name, ID, NPI, address and amount here is invented. The plan is
"Sample Texas Community Health Plan (synthetic)", not any real plan, and the
fee schedule is not TMHP's. The token is signed with the public development
key, which only the demo cluster's Development and Testing hosts accept.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import json
import os
import random
import sys
import time
import uuid
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "gcp"))
import cho_demo  # noqa: E402  (mint_token, request: shared with the GKE demo helper)

TENANT = os.environ.get("TENANT_ID", "demo")
CLAIMS_URL = os.environ.get("CLAIMS_URL", "http://localhost:5001")
BENEFIT_URL = os.environ.get("BENEFIT_URL", "http://localhost:5002")
PROVIDER_URL = os.environ.get("PROVIDER_URL", "http://localhost:5004")
AUTH_URL = os.environ.get("AUTH_URL", "http://localhost:5006")
FHIR_URL = os.environ.get("FHIR_URL", "http://localhost:5023")
TENANT_URL = os.environ.get("TENANT_URL", "http://localhost:5013")
COVERAGE_URL = os.environ.get("COVERAGE_URL", "http://localhost:5012")
PORTAL_URL = os.environ.get("PORTAL_URL", "http://localhost:8080")
APPEALS_URL = os.environ.get("APPEALS_URL", "http://localhost:5008")
CORRESPONDENCE_URL = os.environ.get("CORRESPONDENCE_URL", "http://localhost:5033")
CONTACT_URL = os.environ.get("CONTACT_URL", "http://localhost:5034")
ATTACHMENT_URL = os.environ.get("ATTACHMENT_URL", "http://localhost:5035")
DOCUMENT_URL = os.environ.get("DOCUMENT_URL", "http://localhost:5036")

FIXTURES = HERE / "fixtures"
CENTRAL = ZoneInfo("America/Chicago")

PAYER = "Sample Texas Community Health Plan (synthetic)"
CARRIER_CODE = "TX-SAMPLE-SYN"
SOURCE_SYSTEM = "sample-core"
GROUP_ID = "HHSC-DALLAS-SYN"
GROUP_NAME = "Texas HHSC Dallas service area (synthetic)"
NETWORK_NAME = "Sample Texas Medicaid network (synthetic)"
EFFECTIVE = "2026-01-01"

# Core plan code -> CHO benefit plan (fixtures/benefit-plans.json).
PROGRAMS = {
    "STAR-DAL": {"planId": "TX-STAR-SYN", "name": "STAR (synthetic)", "copay_em": 0.0, "program": "TX-STAR"},
    "STARKIDS-DAL": {"planId": "TX-STARKIDS-SYN", "name": "STAR Kids (synthetic)", "copay_em": 0.0, "program": "TX-STARKIDS"},
    "CHIP-DAL": {"planId": "TX-CHIP-SYN", "name": "CHIP (synthetic)", "copay_em": 0.0, "program": "TX-CHIP"},
}

# Texas state holidays used by the demo's business-day clock. Illustrative: a
# plan's compliance team supplies the real list (PriorAuthDeadlines:TexasMedicaid:Holidays).
DEMO_HOLIDAYS = ["2026-11-26", "2026-11-27", "2026-12-24", "2026-12-25", "2026-12-26", "2027-01-01", "2027-01-18"]


# ── synthetic identities ─────────────────────────────────────────────────────

def npi_check_digit(first9: str) -> str:
    """NPI check digit: Luhn over the 80840 prefix plus the first nine digits."""
    digits = [int(c) for c in "80840" + first9]
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2 == 0:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return str((10 - total % 10) % 10)


def synthetic_npi(n: int) -> str:
    # Below 1003000000, where NPPES started issuing numbers, so no real provider has one.
    first9 = f"100{n:06d}"
    return first9 + npi_check_digit(first9)


def is_valid_npi(npi: str) -> bool:
    return len(npi) == 10 and npi.isdigit() and npi_check_digit(npi[:9]) == npi[9]


# The network. Kinds drive which services each provider bills.
PROVIDERS = [
    {"key": "peds", "npi": synthetic_npi(1001), "name": "Trinity Pediatrics (synthetic)", "taxonomy": "208000000X", "specialty": "Pediatrics", "kind": "primary"},
    {"key": "fqhc", "npi": synthetic_npi(1002), "name": "Elm Fork Community Clinic FQHC (synthetic)", "taxonomy": "261QF0400X", "specialty": "FQHC", "kind": "primary"},
    {"key": "family", "npi": synthetic_npi(1003), "name": "Cedar Hill Family Medicine (synthetic)", "taxonomy": "207Q00000X", "specialty": "Family Medicine", "kind": "primary"},
    {"key": "therapy", "npi": synthetic_npi(1004), "name": "Bluestem Pediatric Therapy (synthetic)", "taxonomy": "235Z00000X", "specialty": "Speech Therapy", "kind": "therapy"},
    {"key": "imaging", "npi": synthetic_npi(1005), "name": "North Texas Imaging Center (synthetic)", "taxonomy": "261QR0200X", "specialty": "Radiology", "kind": "imaging"},
    {"key": "hospital", "npi": synthetic_npi(1006), "name": "Prairie Regional Hospital (synthetic)", "taxonomy": "282N00000X", "specialty": "Acute Care Hospital", "kind": "hospital"},
]
PHARMACY_NPI = synthetic_npi(2001)
PRESCRIBER_NPI = synthetic_npi(3001)

# The federal exclusion check (claims-service's ProviderIntegrity stage) looks
# each billing NPI up in NPPES and the OIG/SAM exclusion lists, so the invented
# NPIs above can never clear it and a claim from them pends for provider review.
# Two more providers, outside the daily drop, show the check both ways:
#   - VERIFIED_FACILITY: a real organization's public NPI (NPPES, active), so a
#     claim from it clears the check. Only the AI examiner's demo claim is billed
#     from it, and that claim is synthetic.
#   - FLAGGED_FACILITY: an invented facility the registry can't find, so the check
#     holds its claim for manual review with its plain reason. This is the
#     "caught" case for recorded videos.
# A live demo can point the caught case at a real excluded facility instead
# ("caught-claim --npi"), checked against the list that day; its NPI and name are
# never stored here.
VERIFIED_FACILITY = {"key": "verified", "npi": "1326829904",
                     "name": "The University of Texas Health Science Center at San Antonio",
                     "taxonomy": "282N00000X", "specialty": "Acute Care Hospital", "kind": "checked"}
FLAGGED_FACILITY = {"key": "flagged", "npi": synthetic_npi(4001), "name": "Lone Star Home Infusion (synthetic)",
                    "taxonomy": "261Q00000X", "specialty": "Clinic", "kind": "checked"}
CHECK_PROVIDERS = [VERIFIED_FACILITY, FLAGGED_FACILITY]
LIVE_CHECK_PROVIDER_NAME = "Exclusion check, live demo provider"
# The name the AI examiner's demo claim carries. The claim bills the verified
# facility's NPI, so the federal exclusion check clears it, but the recording
# shows the claim's billing provider name (the work queue's Provider column),
# and a public video must not put a real hospital's name on an invented claim
# that then gets a line denied. The NPI itself is never on screen.
AI_CLAIM_BILLING_NAME = "Mesquite Ridge Surgical Hospital (synthetic)"

FIRST = ["Mateo", "Sofia", "Liam", "Camila", "Noah", "Valentina", "Elijah", "Isabella", "Josiah", "Mia",
         "Santiago", "Aaliyah", "Diego", "Zoe", "Gael", "Ximena", "Isaiah", "Luna", "Adrian", "Naomi"]
LAST = ["Garza", "Hernandez", "Nguyen", "Johnson", "Martinez", "Williams", "Tran", "Robinson", "Lopez", "Okafor",
        "Ramirez", "Davis", "Flores", "Jackson", "Villarreal", "Pham", "Brooks", "Castillo", "Mendoza", "Harris"]
STREETS = ["Bluebonnet Ln", "Pecan St", "Mesquite Dr", "Live Oak Ave", "Prairie View Rd", "Cottonwood Ct"]
CITIES = [("Dallas", "75216"), ("Dallas", "75217"), ("Garland", "75040"), ("Irving", "75061"),
          ("Mesquite", "75149"), ("Grand Prairie", "75051")]

# (code, description, non-facility rate, facility rate, kinds that bill it, diagnosis)
SERVICES = [
    ("99213", "Office visit, established patient, low", 52.40, 38.10, {"primary"}, ("J06.9", "Acute upper respiratory infection, unspecified")),
    ("99214", "Office visit, established patient, moderate", 78.90, 57.30, {"primary"}, ("J45.909", "Unspecified asthma, uncomplicated")),
    ("99392", "Well-child visit, age 1-4 (Texas Health Steps)", 96.20, 96.20, {"primary"}, ("Z00.129", "Routine child health exam without abnormal findings")),
    ("99393", "Well-child visit, age 5-11 (Texas Health Steps)", 94.10, 94.10, {"primary"}, ("Z00.129", "Routine child health exam without abnormal findings")),
    ("87880", "Rapid strep test", 16.10, 16.10, {"primary"}, ("J02.0", "Streptococcal pharyngitis")),
    ("90460", "Vaccine administration, first component", 14.85, 14.85, {"primary"}, ("Z23", "Encounter for immunization")),
    ("97110", "Therapeutic exercise, 15 minutes", 21.30, 21.30, {"therapy"}, ("R26.89", "Other abnormalities of gait and mobility")),
    ("97530", "Therapeutic activities, 15 minutes", 23.90, 23.90, {"therapy"}, ("F82", "Specific developmental disorder of motor function")),
    ("71046", "Chest X-ray, 2 views", 27.60, 27.60, {"imaging"}, ("R05.9", "Cough, unspecified")),
]
SERVICE_BY_CODE = {s[0]: s for s in SERVICES}

# The core's "answers" differ from CHO's on purpose in one pattern, so the
# shadow run has a real finding to show: the core still pays 97110 at last
# year's rate, so on those claims the core paid more than the loaded schedule.
# Member cost sharing is $0 in all three synthetic plans.
CORE_STALE_RATES = {"97110": 23.45}

# Format-valid NDCs, as the CPCDS sample uses; the importer checks the format only.
NDCS = [("00093-7146-56", 30, 18.00), ("00093-4155-73", 10, 9.50), ("00054-3297-63", 30, 6.75), ("00378-1805-01", 30, 22.40)]


def _money(x: float) -> str:
    return f"{x:.2f}"


def _date(d: dt.date) -> str:
    return d.isoformat()


# ── generate ─────────────────────────────────────────────────────────────────

CLAIM_COLUMNS = [
    "Claim unique identifier", "Member id", "Coverage id", "Claim type", "Claim service start date",
    "Claim service end date", "Claim received date", "Claim paid date", "Member admission date",
    "Member discharge date", "Claim bill facility type code", "Claim service classification type code",
    "Claim frequency code", "Claim diagnosis related group", "Claim inpatient admission type code",
    "Claim source inpatient admission code", "Patient discharge status code", "Claim processing status code",
    "Claim payment status code", "Claim payment denial code", "Claim billing provider NPI",
    "Claim billing provider network status", "Claim performing provider NPI", "Claim total submitted amount",
    "Claim total allowed amount", "Claim payment amount", "Member paid deductible", "Co-insurance liability amount",
    "Copay amount", "Member liability", "Line number", "Service (from) date", "Service to date",
    "Place of service code", "Revenue center code", "Number of units", "Line submitted amount",
    "Line allowed amount", "Line payment amount", "Line member liability", "Tooth number", "Tooth surface",
    "Diagnosis code", "Diagnosis description", "Present on admission", "Diagnosis code type", "Diagnosis type",
    "Procedure code", "Procedure description", "Procedure code type", "Procedure type", "Modifier Code-1",
]
PHARMACY_COLUMNS = [
    "Claim unique identifier", "Member id", "Coverage id", "Claim type", "Claim service start date",
    "Claim received date", "Claim paid date", "Claim processing status code", "Claim payment status code",
    "Claim payment denial code", "Claim billing provider NPI", "Claim billing provider network status",
    "Claim prescribing provider NPI", "RX service reference number", "Days supply", "DAW product selection code",
    "Refill number", "Refills authorized", "Prescription origin code", "Plan reported brand-generic code",
    "Compound code", "Pharmacy service type code", "Claim total submitted amount", "Claim total allowed amount",
    "Claim payment amount", "Copay amount", "Member liability", "Line number", "Service (from) date",
    "National drug code", "Quantity dispensed", "Line submitted amount", "Line allowed amount",
    "Line payment amount", "Line member liability",
]
MEMBER_COLUMNS = ["Member id", "First name", "Last name", "Middle name", "Date of birth", "Gender code",
                  "Home_Address line", "Home_City", "Home_State", "Home_Zip code", "Subscriber id",
                  "Relationship to subscriber"]
COVERAGE_COLUMNS = ["Coverage id", "Member id", "Subscriber id", "Dependent number", "Coverage type",
                    "Coverage status", "Start date", "End date", "Group id", "Group name", "Plan identifier",
                    "Plan name", "Payer identifier", "Relationship to subscriber"]
AUTH_COLUMNS = ["authorization_number", "member_id", "status", "received_date", "decision_date",
                "requesting_provider_npi", "requesting_provider_name", "servicing_provider_npi", "facility_npi",
                "request_type", "service_type_code", "level_of_service", "line_of_business",
                "requested_from_date", "requested_to_date", "approved_from_date", "approved_to_date",
                "diagnosis_codes", "denial_reason_code", "denial_reason", "line_number", "procedure_code",
                "modifiers", "requested_units", "approved_units", "unit_type", "place_of_service",
                "line_status", "line_denial_reason"]


def build_members(rng: random.Random, count: int, as_of: dt.date):
    """Members and their coverage. Medicaid enrolls each person in their own
    right, so every member is their own subscriber (relationship self)."""
    members, coverages = [], []
    codes = ["STAR-DAL"] * 6 + ["CHIP-DAL"] * 3 + ["STARKIDS-DAL"]
    for i in range(count):
        code = codes[i % len(codes)]
        child = code != "STAR-DAL" or i % 3 == 0
        age = rng.randint(1, 17) if child else rng.randint(19, 44)
        dob = dt.date(as_of.year - age, rng.randint(1, 12), rng.randint(1, 28))
        city, zip_code = CITIES[i % len(CITIES)]
        member_id = f"TXM{7100001 + i}"
        members.append({
            "Member id": member_id, "First name": FIRST[i % len(FIRST)], "Last name": LAST[(i * 7) % len(LAST)],
            "Middle name": "", "Date of birth": _date(dob), "Gender code": "F" if i % 2 else "M",
            "Home_Address line": f"{100 + i * 3} {STREETS[i % len(STREETS)]}", "Home_City": city,
            "Home_State": "TX", "Home_Zip code": zip_code, "Subscriber id": member_id,
            "Relationship to subscriber": "self",
        })
        coverages.append({
            "Coverage id": f"COV-{member_id}", "Member id": member_id, "Subscriber id": member_id,
            "Dependent number": "00", "Coverage type": "HMO", "Coverage status": "active",
            "Start date": EFFECTIVE, "End date": "", "Group id": GROUP_ID, "Group name": GROUP_NAME,
            "Plan identifier": code, "Plan name": PROGRAMS[code]["name"], "Payer identifier": "TX-SYN-PAYER",
            "Relationship to subscriber": "self",
        })
    return members, coverages


def _claim_rows(claim: dict, lines: list[dict]) -> list[dict]:
    header = {k: "" for k in CLAIM_COLUMNS}
    header.update({
        "Claim unique identifier": claim["id"], "Member id": claim["member"], "Coverage id": f"COV-{claim['member']}",
        "Claim type": claim["type"], "Claim service start date": _date(claim["from"]),
        "Claim service end date": _date(claim["to"]), "Claim received date": _date(claim["received"]),
        "Claim paid date": _date(claim["paid"]), "Claim frequency code": "1", "Claim processing status code": "active",
        "Claim payment status code": claim["status"], "Claim payment denial code": claim.get("denial", ""),
        "Claim billing provider NPI": claim["billing"], "Claim billing provider network status": "innetwork",
        "Claim performing provider NPI": claim["rendering"],
        "Claim total submitted amount": _money(sum(l["billed"] for l in lines)),
        "Claim total allowed amount": _money(sum(l["allowed"] for l in lines)),
        "Claim payment amount": _money(sum(l["paid"] for l in lines)),
        "Member paid deductible": "0.00", "Co-insurance liability amount": "0.00",
        "Copay amount": _money(sum(l["member"] for l in lines)),
        "Member liability": _money(sum(l["member"] for l in lines)),
    })
    if claim["type"] == "outpatient-facility":
        header.update({"Claim bill facility type code": "13", "Claim service classification type code": "1"})
    rows = []
    for n, line in enumerate(lines, start=1):
        row = dict(header)
        row.update({
            "Line number": str(n), "Service (from) date": _date(claim["from"]), "Service to date": _date(claim["to"]),
            "Place of service code": line.get("pos", ""), "Revenue center code": line.get("revenue", ""),
            "Number of units": str(line["units"]), "Line submitted amount": _money(line["billed"]),
            "Line allowed amount": _money(line["allowed"]), "Line payment amount": _money(line["paid"]),
            "Line member liability": _money(line["member"]),
            "Diagnosis code": line["dx"][0], "Diagnosis description": line["dx"][1],
            "Diagnosis code type": "icd10", "Diagnosis type": "principal" if n == 1 else "secondary",
            "Procedure code": line["code"], "Procedure description": line["desc"], "Procedure code type": "CPT",
        })
        rows.append(row)
    return rows


def build_claims(rng: random.Random, members: list[dict], coverages: list[dict], as_of: dt.date, days: int):
    """Professional claims the core adjudicated and paid in the last `days`
    days, a few outpatient ER facility claims, and pharmacy claims.

    The rolling window repeats earlier days' claims, as a core's nightly
    extract does; reloading the same claim changes nothing in CHO.
    """
    plan_of = {c["Member id"]: c["Plan identifier"] for c in coverages}
    primary = [p for p in PROVIDERS if p["kind"] == "primary"]
    by_kind = {p["kind"]: p for p in PROVIDERS}
    rows, rx_rows = [], []
    seq = 0
    for day in range(days, 0, -1):
        paid = as_of - dt.timedelta(days=day)
        if paid.weekday() >= 5:
            continue  # the core's payment cycle runs on weekdays
        for _ in range(rng.randint(6, 10)):
            seq += 1
            member = members[rng.randrange(len(members))]
            mid = member["Member id"]
            program = plan_of[mid]
            roll = rng.random()
            if roll < 0.15:
                provider, codes = by_kind["therapy"], ["97110"] if rng.random() < 0.7 else ["97110", "97530"]
            elif roll < 0.22:
                provider, codes = by_kind["imaging"], ["71046"]
            else:
                provider = primary[rng.randrange(len(primary))]
                first = rng.choice(["99213", "99214", "99392", "99393"])
                codes = [first] + (["87880"] if first == "99213" and rng.random() < 0.4 else []) \
                    + (["90460"] if first in ("99392", "99393") else [])
            service = paid - dt.timedelta(days=rng.randint(6, 20))
            received = service + dt.timedelta(days=rng.randint(1, 4))
            lines = []
            for code in codes:
                _, desc, rate, _facility, _, dx = SERVICE_BY_CODE[code]
                units = 2 if code in ("97110", "97530") else 1
                allowed = round(CORE_STALE_RATES.get(code, rate) * units, 2)
                member_share = min(PROGRAMS[program]["copay_em"], allowed) if code in ("99213", "99214") else 0.0
                billed = round(allowed * 1.65, 2)
                lines.append({"code": code, "desc": desc, "units": units, "billed": billed, "allowed": allowed,
                              "paid": round(allowed - member_share, 2), "member": member_share, "pos": "11", "dx": dx})
            rows += _claim_rows({
                "id": f"TXC-{paid:%y%m%d}-{seq:05d}", "member": mid, "type": "professional-nonclinician",
                "from": service, "to": service, "received": received, "paid": paid, "status": "paid",
                # Performed by the billing organization: every NPI on a claim is a
                # network provider the setup loads, so shadow adjudication's network
                # check finds them (an unloaded rendering NPI is denied CO-242).
                "billing": provider["npi"], "rendering": provider["npi"],
            }, lines)

            if seq % 9 == 0:
                # An ER visit billed by the hospital. No facility contract is in
                # the demo, so shadow adjudication lists these under "what to load next".
                er_lines = [
                    {"code": "99283", "desc": "Emergency department visit, moderate", "units": 1, "billed": 1840.00,
                     "allowed": 412.35, "paid": 412.35, "member": 0.0, "revenue": "0450", "dx": ("R10.9", "Unspecified abdominal pain")},
                    {"code": "74177", "desc": "CT abdomen and pelvis with contrast", "units": 1, "billed": 2960.00,
                     "allowed": 288.10, "paid": 288.10, "member": 0.0, "revenue": "0350", "dx": ("R10.9", "Unspecified abdominal pain")},
                ]
                rows += _claim_rows({
                    "id": f"TXF-{paid:%y%m%d}-{seq:05d}", "member": mid, "type": "outpatient-facility",
                    "from": service, "to": service, "received": received, "paid": paid, "status": "paid",
                    "billing": by_kind["hospital"]["npi"], "rendering": by_kind["hospital"]["npi"],
                }, er_lines)

            if seq % 4 == 0:
                ndc, days_supply, allowed = NDCS[seq % len(NDCS)]
                copay = 0.0  # Texas Medicaid and CHIP pharmacy copays are $0 in this synthetic plan
                row = {k: "" for k in PHARMACY_COLUMNS}
                row.update({
                    "Claim unique identifier": f"TXR-{paid:%y%m%d}-{seq:05d}", "Member id": mid,
                    "Coverage id": f"COV-{mid}", "Claim type": "pharmacy", "Claim service start date": _date(paid),
                    "Claim received date": _date(paid), "Claim paid date": _date(paid),
                    "Claim processing status code": "active", "Claim payment status code": "paid",
                    "Claim billing provider NPI": PHARMACY_NPI, "Claim billing provider network status": "innetwork",
                    "Claim prescribing provider NPI": PRESCRIBER_NPI, "RX service reference number": f"RX{8800000 + seq}",
                    "Days supply": str(days_supply), "DAW product selection code": "0", "Refill number": "0",
                    "Refills authorized": "2", "Prescription origin code": "1", "Plan reported brand-generic code": "2",
                    "Compound code": "1", "Pharmacy service type code": "1",
                    "Claim total submitted amount": _money(allowed * 1.4), "Claim total allowed amount": _money(allowed),
                    "Claim payment amount": _money(allowed - copay), "Copay amount": _money(copay),
                    "Member liability": _money(copay), "Line number": "1", "Service (from) date": _date(paid),
                    "National drug code": ndc, "Quantity dispensed": str(days_supply),
                    "Line submitted amount": _money(allowed * 1.4), "Line allowed amount": _money(allowed),
                    "Line payment amount": _money(allowed - copay), "Line member liability": _money(copay),
                })
                rx_rows.append(row)
    return rows, rx_rows


def build_authorization_history(rng: random.Random, members: list[dict], as_of: dt.date, count: int = 24):
    """Decided prior authorizations from the plan's UM platform, for the
    Prior Authorization API and the CMS-0057-F metrics. Imported records are
    read-only in CHO; the open requests on the Texas clocks come from seed-pa."""
    rows = []
    menu = [
        ("97110", "Bluestem Pediatric Therapy (synthetic)", "therapy", "1", "standard", "R26.89", 24),
        ("92507", "Bluestem Pediatric Therapy (synthetic)", "therapy", "1", "standard", "F80.2", 24),
        ("70553", "North Texas Imaging Center (synthetic)", "imaging", "4", "standard", "G40.909", 1),
        ("E0601", "Cedar Hill Family Medicine (synthetic)", "family", "12", "standard", "G47.33", 1),
        ("74177", "Prairie Regional Hospital (synthetic)", "hospital", "4", "urgent", "R10.9", 1),
    ]
    npi_of = {p["key"]: p["npi"] for p in PROVIDERS}
    for i in range(count):
        code, prov_name, key, stc, level, dx, units = menu[i % len(menu)]
        received = as_of - dt.timedelta(days=rng.randint(5, 80))
        decided = received + dt.timedelta(days=rng.randint(0, 2) if level == "urgent" else rng.randint(1, 3))
        status = "denied" if i % 7 == 3 else "modified" if i % 5 == 2 and units > 1 else "approved"
        approved_units = 0 if status == "denied" else units // 2 if status == "modified" else units
        start = received + dt.timedelta(days=7)
        row = {k: "" for k in AUTH_COLUMNS}
        row.update({
            "authorization_number": f"TXPA-H{i + 1:03d}", "member_id": members[(i * 5) % len(members)]["Member id"],
            "status": status, "received_date": _date(received), "decision_date": _date(decided),
            "requesting_provider_npi": npi_of[key], "requesting_provider_name": prov_name,
            "servicing_provider_npi": npi_of[key], "request_type": "prior", "service_type_code": stc,
            "level_of_service": level, "line_of_business": "Medicaid", "requested_from_date": _date(start),
            "requested_to_date": _date(start + dt.timedelta(days=90)),
            "approved_from_date": "" if status == "denied" else _date(start),
            "approved_to_date": "" if status == "denied" else _date(start + dt.timedelta(days=90)),
            "diagnosis_codes": dx, "denial_reason_code": "NOTMEDNEC" if status == "denied" else "",
            "denial_reason": "Not medically necessary: criteria not met" if status == "denied" else "",
            "line_number": "1", "procedure_code": code, "requested_units": str(units),
            "approved_units": "" if status == "denied" else str(approved_units), "unit_type": "UN",
            "place_of_service": "11" if key != "hospital" else "22", "line_status": status,
            "line_denial_reason": {"denied": "Not medically necessary",
                                   "modified": f"{approved_units} of {units} units approved"}.get(status, ""),
        })
        rows.append(row)
    return rows


def write_csv(path: Path, columns: list[str], rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def generate(out: Path, as_of: dt.date, members_count: int = 120, window_days: int = 30, seed: int = 48) -> dict:
    """One day's drop. Deterministic for a given date and seed, so a rehearsal
    and the live demo load the same files."""
    rng = random.Random(f"{seed}-{as_of.isoformat()}")
    # The roster of members is the same every day (same seed, no date).
    members, coverages = build_members(random.Random(seed), members_count, as_of)
    claims, rx = build_claims(rng, members, coverages, as_of, window_days)
    auths = build_authorization_history(random.Random(seed + 1), members, as_of)
    out.mkdir(parents=True, exist_ok=True)
    stamp = as_of.strftime("%Y%m%d")
    files = {
        f"{stamp}_members.csv": (MEMBER_COLUMNS, members),
        f"{stamp}_coverages.csv": (COVERAGE_COLUMNS, coverages),
        f"{stamp}_medical_claims.csv": (CLAIM_COLUMNS, claims),
        f"{stamp}_pharmacy_claims.csv": (PHARMACY_COLUMNS, rx),
        f"{stamp}_um_authorizations.csv": (AUTH_COLUMNS, auths),
    }
    for name, (columns, rows) in files.items():
        write_csv(out / name, columns, rows)
    return {
        "folder": str(out), "files": sorted(files),
        "members": len(members), "claims": len({r["Claim unique identifier"] for r in claims}),
        "pharmacyClaims": len(rx), "authorizations": len(auths),
    }


def cmd_generate(args) -> int:
    as_of = dt.date.fromisoformat(args.date) if args.date else dt.datetime.now(CENTRAL).date()
    summary = generate(Path(args.out) / as_of.strftime("%Y%m%d"), as_of)
    print(f"Wrote the {as_of} drop to {summary['folder']}:")
    for name in summary["files"]:
        print(f"  {name}")
    print(f"  {summary['members']} members, {summary['claims']} medical claims, "
          f"{summary['pharmacyClaims']} pharmacy claims, {summary['authorizations']} decided authorizations")
    return 0


# ── setup ────────────────────────────────────────────────────────────────────

def _call(method: str, url: str, token: str, body=None):
    return cho_demo.request(method, url, token, body)


def _multipart(url: str, token: str, field: str, filename: str, content: bytes):
    import urllib.error
    import urllib.request
    boundary = uuid.uuid4().hex
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"; filename=\"{filename}\"\r\n"
            f"Content-Type: text/csv\r\n\r\n").encode() + content + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Authorization": f"Bearer {token}", "X-Tenant-ID": TENANT, "Accept": "application/json",
        "Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw = resp.read()
            return resp.status, json.loads(raw) if raw[:1] in (b"{", b"[") else raw.decode(errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")
    except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
        return 0, str(e)


class Steps:
    def __init__(self):
        self.failed = 0

    def ok(self, text: str) -> None:
        print(f"  ✓ {text}")

    def fail(self, text: str, status, body) -> None:
        self.failed += 1
        print(f"  ✗ {text} (HTTP {status}: {str(body)[:300]})")
        if status == 0:
            print("    Is 'scripts/demo/texas/demo.sh connect' running?")


def _link_program(s: Steps, token: str, plan_id: str, program_id: str) -> None:
    """Names the plan's program. A published plan is changed by amendment:
    a draft copy with the program, published with the plan's own effective
    date so it covers the whole plan year."""
    status, _, plans = _call("GET", f"{BENEFIT_URL}/api/v1/plans", token)
    plan = next((p for p in plans if p.get("planId") == plan_id), None) if isinstance(plans, list) else None
    if plan is None:
        s.fail(f"{plan_id} not found to link its program", status, plans)
        return
    if plan.get("programId") == program_id:
        s.ok(f"{plan_id} -> {program_id} (already linked)")
        return
    if plan.get("versionState") == "Published":
        status, _, plan = _call("POST", f"{BENEFIT_URL}/api/v1/plans/{plan_id}/amend", token)
        if status != 201 or not isinstance(plan, dict):
            s.fail(f"{plan_id} not amended", status, plan)
            return
    plan["programId"] = program_id
    status, _, body = _call("PUT", f"{BENEFIT_URL}/api/v1/plans/{plan['id']}", token, plan)
    if status != 200:
        s.fail(f"{plan_id} program not set", status, body)
        return
    if plan.get("versionState") == "Draft":
        status, _, body = _call("POST", f"{BENEFIT_URL}/api/v1/plans/{plan_id}/versions/{plan['versionId']}/publish",
                                token, {"effectiveDate": f"{EFFECTIVE}T00:00:00Z"})
        if status != 200:
            s.fail(f"{plan_id} amendment not published", status, body)
            return
    s.ok(f"{plan_id} -> {program_id}")


def _refresh_coverage_line_of_business(s: Steps, token: str) -> None:
    """Coverages loaded before their plan had a program were written as
    Commercial. Saving one (an empty update) makes coverage-service take its
    program's line of business; a coverage already on Medicaid is left alone."""
    stale, saved, cont = [], 0, ""
    while True:
        url = f"{COVERAGE_URL}/api/v1/coverage?groupNumber={GROUP_ID}&pageSize=100" + (f"&continuationToken={cont}" if cont else "")
        status, _, page = _call("GET", url, token)
        if status != 200 or not isinstance(page, dict):
            s.fail("coverages not listed", status, page)
            return
        stale += [c["id"] for c in page.get("coverage", []) if str(c.get("lineOfBusiness")) not in ("Medicaid", "3")]
        cont = page.get("continuationToken") or ""
        if not cont:
            break
    for coverage_id in stale:
        status, _, body = _call("PUT", f"{COVERAGE_URL}/api/v1/coverage/{coverage_id}", token, {})
        if status == 200:
            saved += 1
        else:
            s.fail(f"coverage {coverage_id} not updated", status, body)
            return
    s.ok(f"coverage line of business: {saved} updated to the plans' programs" if saved else "coverage line of business already Medicaid")


def _ensure_network(s, token: str) -> str | None:
    status, _, body = _call("GET", f"{PROVIDER_URL}/api/v1/networks?pageSize=200", token)
    items = body.get("items", []) if isinstance(body, dict) else []
    network_id = next((n.get("organizationId") for n in items if n.get("name") == NETWORK_NAME), None)
    if network_id:
        s.ok("network already there")
        return network_id
    status, _, body = _call("POST", f"{PROVIDER_URL}/api/v1/networks", token,
                            {"name": NETWORK_NAME, "networkType": "HMO", "lineOfBusiness": "Medicaid"})
    network_id = body.get("organizationId") if isinstance(body, dict) else None
    if not network_id:
        s.fail("network not created", status, body)
        return None
    s.ok("network created")
    return network_id


def _ensure_provider(s, token: str, network_id: str, plans: list, p: dict) -> bool:
    """The provider in the network on every plan, credentialed from EFFECTIVE."""
    status, _, body = _call("GET", f"{PROVIDER_URL}/api/v1/providers/npi/{p['npi']}", token)
    if status == 200:
        provider_id = body.get("providerId")
        s.ok(f"{p['name']} already there")
    else:
        status, _, body = _call("POST", f"{PROVIDER_URL}/api/v1/providers", token, {
            "npi": p["npi"], "providerType": "Organization", "organizationName": p["name"],
            "taxonomyCode": p["taxonomy"], "primarySpecialty": p["specialty"],
            "networkParticipations": [{"networkId": network_id, "planId": plan, "lineOfBusiness": "Medicaid",
                                       "networkTier": "Tier1", "effectiveDate": f"{EFFECTIVE}T00:00:00Z"}
                                      for plan in plans]})
        if status != 201:
            s.fail(f"{p['name']} not created", status, body)
            return False
        provider_id = body.get("providerId")
        s.ok(f"{p['name']} created, in the network")
    if not provider_id:
        return False
    status, _, body = _call("GET", f"{PROVIDER_URL}/api/v1/providers/{provider_id}/credentialing/status-as-of"
                                   f"?asOfDate={EFFECTIVE}T12:00:00Z", token)
    if status == 200 and isinstance(body, dict) and body.get("status") == "Approved":
        return True
    status, _, body = _call("POST", f"{PROVIDER_URL}/api/v1/providers/{provider_id}/credentialing/decisions", token, {
        "decision": "Approved", "decidedAt": f"{EFFECTIVE}T00:00:00Z", "credentialingDate": f"{EFFECTIVE}T00:00:00Z",
        "decisionAuthorityType": "DelegatedAuthority", "decisionAuthorityId": "tx-demo-setup"})
    if status not in (200, 201):
        s.fail(f"{p['name']} not credentialed", status, body)
        return False
    return True


def _ensure_plan_benefits(s, token: str, plan: dict) -> None:
    """Add any benefit category the fixture has and the stored plan lacks (a plan
    loaded before the category was added). Each add publishes a new plan
    version with the same effective date; categories already there are left alone."""
    status, _, stored = _call("GET", f"{BENEFIT_URL}/api/v1/plans/{plan['planId']}/benefits", token)
    if status != 200 or not isinstance(stored, list):
        s.fail(f"{plan['planId']} benefits not read", status, stored)
        return
    have = {str(b.get("serviceCategory") or "").lower() for b in stored}
    for benefit in plan["benefits"]:
        if benefit["serviceCategory"].lower() in have:
            continue
        status, _, body = _call("POST", f"{BENEFIT_URL}/api/v1/plans/{plan['planId']}/benefits", token, benefit)
        if status in (200, 201):
            s.ok(f"{plan['planId']}: {benefit['serviceCategory']} benefit added")
        else:
            s.fail(f"{plan['planId']}: {benefit['serviceCategory']} benefit not added", status, body)


def _load_fee_schedule(s, token: str, fixtures) -> None:
    """The sample fee schedule on every plan. replace=true, so it also undoes
    "rate-change"; loading the same file twice changes nothing."""
    csv_bytes = (fixtures / "fee-schedule.csv").read_bytes()
    for program in PROGRAMS.values():
        name = f"Sample Texas Medicaid {program['name']} {EFFECTIVE[:4]}".replace(" ", "%20").replace("(", "%28").replace(")", "%29")
        status, body = _multipart(
            f"{BENEFIT_URL}/api/v1/fee-schedules/import/csv?name={name}&effectiveDate={EFFECTIVE}&type=Medicaid"
            f"&planId={program['planId']}&jurisdiction=TX&dryRun=false&replace=true", token, "file", "fee-schedule.csv", csv_bytes)
        if status == 200:
            s.ok(f"{program['planId']}: {body.get('linesLoaded', '?') if isinstance(body, dict) else '?'} rates")
        elif status == 409:
            s.ok(f"{program['planId']}: schedule already loaded")
        else:
            s.fail(f"{program['planId']} fee schedule not loaded", status, body)


def cmd_setup(args) -> int:
    token = cho_demo.mint_token(TENANT)
    s = Steps()
    plan_scale = getattr(args, "plan_scale", False)
    providers, fixtures = PROVIDERS, FIXTURES
    if plan_scale:
        # The plan-scale claims (plan_scale.py): a wider network, the MRI's
        # rate, and the plans' prior-authorization flag for it. Use a tenant
        # of its own (TENANT_ID) so the small demo's numbers stay as they are.
        import plan_scale as ps
        providers, fixtures = ps.PROVIDERS, ps.FIXTURES
    print(f"Setting up the Texas Medicaid demo{' (plan scale)' if plan_scale else ''} in tenant '{TENANT}'")

    print("1. Service categories")
    status, _, body = _call("POST", f"{BENEFIT_URL}/api/v1/service-category-mappings/seed-system-defaults", token)
    if status in (200, 201, 204):
        s.ok("standard categories applied")
    else:
        s.ok(f"not saved ({status}); claims use the system defaults. demo.sh overlay sets ServiceCategoryMapping__AdminWriteEnabled")

    print("2. Network and providers")
    network_id = _ensure_network(s, token)
    if not network_id:
        return 1
    plans = [p["planId"] for p in PROGRAMS.values()]
    for p in list(providers) + CHECK_PROVIDERS:
        _ensure_provider(s, token, network_id, plans, p)

    print("3. Benefit plans")
    status, _, existing = _call("GET", f"{BENEFIT_URL}/api/v1/plans", token)
    have = {p.get("planId") for p in existing} if isinstance(existing, list) else set()
    for plan in json.loads((fixtures / "benefit-plans.json").read_text()):
        if plan["planId"] in have:
            s.ok(f"{plan['planId']} already there")
            _ensure_plan_benefits(s, token, plan)
            continue
        plan = dict(plan, tenantId=TENANT,
                    networkTiers=[{"tierName": "In-Network", "tierLevel": 1, "networkId": network_id}])
        status, _, body = _call("POST", f"{BENEFIT_URL}/api/v1/plans", token, plan)
        if status == 201:
            s.ok(f"{plan['planId']} created")
        else:
            s.fail(f"{plan['planId']} not created", status, body)

    # Each plan names a Texas Medicaid program (tenant-service). CRD reads the
    # member's state and line of business from it, DTR labels the coverage with
    # it, and authorization-service puts a request on the Texas clock only
    # when the member's program is Medicaid.
    print("   Programs")
    # The demo tenant has no tenant record to make a default carrier from, so
    # the programs go under a named synthetic carrier.
    status, _, carrier = _call("POST", f"{TENANT_URL}/api/v1/carriers", token,
                               {"code": CARRIER_CODE, "name": PAYER})
    if status in (201, 409):
        s.ok(f"carrier {CARRIER_CODE}" + (" (already there)" if status == 409 else " created"))
    else:
        s.fail(f"carrier {CARRIER_CODE} not created", status, carrier)
    carrier_id = f"{TENANT}|{CARRIER_CODE}"
    status, _, listed = _call("GET", f"{TENANT_URL}/api/v1/programs?carrierId={carrier_id.replace('|', '%7C')}", token)
    program_ids = {p.get("code"): p.get("id") for p in listed} if isinstance(listed, list) else {}
    if status != 200:
        s.fail("programs not listed", status, listed)
    for program in PROGRAMS.values():
        code = program["program"]
        if code not in program_ids and status == 200:
            created, _, body = _call("POST", f"{TENANT_URL}/api/v1/programs", token, {
                "carrierId": carrier_id, "code": code, "name": f"Texas Medicaid {program['name']}", "lineOfBusiness": "Medicaid",
                "stateCode": "TX", "effectiveFrom": f"{EFFECTIVE}T00:00:00Z"})
            if created == 201 and isinstance(body, dict):
                program_ids[code] = body.get("id")
                s.ok(f"program {code} created")
            else:
                s.fail(f"program {code} not created", created, body)
        if program_ids.get(code):
            _link_program(s, token, program["planId"], program_ids[code])
    _refresh_coverage_line_of_business(s, token)

    print("4. Plan code mappings")
    for code, program in PROGRAMS.items():
        status, _, body = _call("POST", f"{BENEFIT_URL}/api/v1/plan-code-mappings", token, {
            "groupNumber": GROUP_ID, "insuranceLineCode": "HLT", "externalPlanCode": code, "planId": program["planId"]})
        if status in (201, 409):
            s.ok(f"{code} -> {program['planId']}" + (" (already mapped)" if status == 409 else ""))
        else:
            s.fail(f"{code} not mapped", status, body)

    print("5. Fee schedule")
    _load_fee_schedule(s, token, fixtures)

    print("6. Daily file drop and shadow adjudication")
    status, _, body = _call("PUT", f"{CLAIMS_URL}/api/v1/claims/import/cpcds/drops/settings", token, {
        "enabled": True, "sourceSystem": SOURCE_SYSTEM, "lineOfBusiness": "Medicaid",
        "shadowAfterImport": True, "expectedEveryHours": 24, "staleGraceHours": 6})
    if status == 200:
        loading = body.get("loading") if isinstance(body, dict) else None
        s.ok(f"drop settings saved (loading: {loading}; folder {body.get('inboundFolder') if isinstance(body, dict) else '?'})")
        if loading is False:
            print("    The deployment has the drop off: run 'demo.sh overlay' first.")
    else:
        s.fail("drop settings not saved", status, body)
    status, _, body = _call("PUT", f"{CLAIMS_URL}/api/v1/claims/shadow-adjudication/settings", token, {"enabled": True})
    if status == 200:
        s.ok("shadow adjudication on for the tenant")
    else:
        s.fail("shadow adjudication not turned on", status, body)

    print("Done." if s.failed == 0 else f"{s.failed} step(s) failed; see above.")
    return 0 if s.failed == 0 else 1


# ── drop-run ─────────────────────────────────────────────────────────────────

_EPOCH = dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)


def _run_summary(run: dict) -> str:
    lines = [f"Run {run.get('id')}: {run.get('status')}"]
    for step in run.get("steps") or []:
        counts = {k: v for k, v in (step.get("counts") or {}).items() if v}
        lines.append(f"  {step.get('name')}: {step.get('status')} {json.dumps(counts)}")
        for err in (step.get("errors") or [])[:3]:
            lines.append(f"    ! {str(err)[:200]}")
    for note in run.get("notes") or []:
        lines.append(f"  note: {note}")
    return "\n".join(lines)


def cmd_drop_run(args) -> int:
    """Load what is waiting. With --expect, wait until every named file is in a finished run.

    The drop's own worker polls the folder too, so a run asked for here and the
    worker's run can each take part of the drop. Waiting on the file names
    reports the drop whichever run loaded it.
    """
    token = cho_demo.mint_token(TENANT)
    expect = set(args.expect or [])
    deadline = time.monotonic() + args.wait
    # Only runs from this release: the same date's drop may have loaded earlier today.
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=90))
    while True:
        status, _, body = _call("POST", f"{CLAIMS_URL}/api/v1/claims/import/cpcds/drops/run", token)
        if status not in (200, 204):
            print(f"drop run returned HTTP {status}: {str(body)[:500]}")
            return 1
        if not expect:
            print(json.dumps(body, indent=2)[:4000] if status == 200 else
                  "Nothing ready in the drop yet (a file loads once it has been still for the quiet period).")
            return 0
        status, _, runs = _call("GET", f"{CLAIMS_URL}/api/v1/claims/import/cpcds/drops?limit=20", token)
        runs = runs if isinstance(runs, list) else []
        mine = [r for r in runs if r.get("completedAt") and (_parse_utc(r.get("startedAt")) or _EPOCH) >= since
                and expect & {f.get("name") for f in r.get("files") or []}]
        loaded = {f.get("name") for r in mine for f in r.get("files") or []}
        if expect <= loaded:
            for run in sorted(mine, key=lambda r: r.get("startedAt") or ""):
                print(_run_summary(run))
            if len(mine) > 1:
                print(f"Note: the drop loaded in {len(mine)} runs.")
            return 0 if all(r.get("status") == "Succeeded" for r in mine) else 1
        if time.monotonic() > deadline:
            print(f"Still waiting on {sorted(expect - loaded)} after {args.wait}s.")
            for run in mine:
                print(_run_summary(run))
            return 1
        time.sleep(5)


# ── seed-pa: the Texas decision clocks ───────────────────────────────────────

def add_business_days(received_utc: dt.datetime, days: int, holidays: set[dt.date]) -> dt.datetime:
    """Mirror of TexasMedicaidDecisionClock.AddBusinessDays (authorization-service)."""
    local = received_utc.astimezone(CENTRAL)
    day, time_of_day = local.date(), local.timetz().replace(tzinfo=None)

    def business(d: dt.date) -> bool:
        return d.weekday() < 5 and d not in holidays

    if not business(day):
        while not business(day):
            day += dt.timedelta(days=1)
        time_of_day = dt.time(0, 0)
    counted = 0
    while counted < days:
        day += dt.timedelta(days=1)
        if business(day):
            counted += 1
    return dt.datetime.combine(day, time_of_day, tzinfo=CENTRAL).astimezone(dt.timezone.utc)


def texas_due(received_utc: dt.datetime, scenario: str, holidays: set[dt.date]) -> dt.datetime:
    if scenario == "PoststabilizationOrLifeThreatening":
        return received_utc + dt.timedelta(hours=1)
    if scenario == "InpatientDischarge":
        return received_utc + dt.timedelta(hours=72)
    if scenario == "Hospitalized":
        return add_business_days(received_utc, 1, holidays)
    return add_business_days(received_utc, 3, holidays)


def federal_due(received_utc: dt.datetime, level: str) -> dt.datetime:
    return received_utc + dt.timedelta(hours=72 if level == "U" else 168)


# (key, stated scenario or None, authorization type, level, hours since receipt,
#  member index, code, description, diagnosis, provider key, what it shows)
PA_SCENARIOS = [
    ("poststab", "PoststabilizationOrLifeThreatening", "ConcurrentReview", "U", 0.3, 0, "99223",
     "Inpatient care after emergency stabilization", ("I21.4", "Non-ST elevation myocardial infarction"), "hospital",
     "1 hour: poststabilization care for a hospitalized member (§540.0302(b)(3))"),
    ("discharge", "InpatientDischarge", "ConcurrentReview", "U", 20, 1, "E0470",
     "BiPAP device needed for discharge", ("J96.11", "Chronic respiratory failure with hypoxia"), "hospital",
     "72 hours: equipment an inpatient provider needs to discharge (§540.0302(b)(2))"),
    ("hospitalized", "Hospitalized", "ConcurrentReview", "U", 3, 2, "99232",
     "Continued inpatient stay, day 4", ("J18.9", "Pneumonia, unspecified organism"), "hospital",
     "1 business day: other request for a hospitalized member (§540.0302(b)(1))"),
    ("inferred-concurrent", None, "ConcurrentReview", "U", 5, 3, "99233",
     "Continued inpatient stay, day 6", ("A41.9", "Sepsis, unspecified organism"), "hospital",
     "No scenario stated: a concurrent review is taken as hospitalized (+inferred)"),
    ("outpatient-mri", "NotHospitalized", "PreAuthorization", "E", 26, 4, "70553",
     "MRI brain with and without contrast", ("G40.909", "Epilepsy, unspecified"), "imaging",
     "3 business days: member not hospitalized (§540.0303(b)(1)); federal would allow 7 days"),
    ("inferred-therapy", None, "PreAuthorization", "E", 2, 5, "92507",
     "Speech therapy, 24 visits", ("F80.2", "Mixed receptive-expressive language disorder"), "therapy",
     "No scenario stated: an outpatient request is taken as not hospitalized (+inferred)"),
    ("overdue", "NotHospitalized", "PreAuthorization", "E", 24 * 6, 6, "E0601",
     "CPAP device", ("G47.33", "Obstructive sleep apnea"), "family",
     "Past the Texas clock and still open: the console flags it before the federal 7 days run out"),
]


def build_pa_fixtures(now_utc: dt.datetime, members: list[dict], holidays: set[dt.date]) -> list[dict]:
    npi_of = {p["key"]: (p["npi"], p["name"]) for p in PROVIDERS}
    run = now_utc.astimezone(CENTRAL).strftime("%m%d%H%M")
    fixtures = []
    for key, scenario, auth_type, level, hours, mi, code, desc, dx, prov, shows in PA_SCENARIOS:
        received = now_utc - dt.timedelta(hours=hours)
        member = members[mi % len(members)]
        npi, prov_name = npi_of[prov]
        fx = {
            "id": f"txpa-{key}-{run}", "authorizationNumber": f"TXPA-{run}-{key.upper()}",
            "memberId": member["Member id"], "patientFirstName": member["First name"],
            "patientLastName": member["Last name"], "patientDateOfBirth": f"{member['Date of birth']}T00:00:00Z",
            "lineOfBusiness": "Medicaid", "authorizationType": auth_type, "levelOfService": level,
            "requestingProviderNPI": npi, "requestingProviderName": prov_name, "serviceTypeCode": "1",
            "requestedServiceDateFrom": cho_demo._iso(received + dt.timedelta(days=1)),
            "requestedServices": [{"procedureCode": code, "procedureDescription": desc, "requestedUnits": 1}],
            "diagnosisCodes": [{"code": dx[0], "codeQualifier": "BK", "description": dx[1]}],
            "status": "Submitted", "submittedDate": cho_demo._iso(received), "createdDate": cho_demo._iso(received),
        }
        if scenario:
            fx["decisionScenario"] = scenario
        effective = scenario or ("Hospitalized" if auth_type == "ConcurrentReview" else "NotHospitalized")
        fx["_expected"] = {
            "texasDue": texas_due(received, effective, holidays), "federalDue": federal_due(received, level),
            "scenario": effective + ("" if scenario else "+inferred"), "shows": shows,
        }
        # The earlier clock wins (TexasMedicaidDecisionClock): a holiday week can push
        # three Texas business days past the federal 7 days.
        fx["_expected"]["due"] = min(fx["_expected"]["texasDue"], fx["_expected"]["federalDue"])
        fixtures.append(fx)
    return fixtures


def _parse_utc(value) -> dt.datetime | None:
    if not value:
        return None
    return dt.datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(dt.timezone.utc)


def _ct(value: dt.datetime) -> str:
    return value.astimezone(CENTRAL).strftime("%a %b %d %I:%M %p CT")


def clock_agrees(expected: dict, due: dt.datetime | None, policy) -> bool:
    """CHO stored the earlier of the Texas and federal deadlines, under the Texas policy."""
    return (due is not None and abs((due - expected["due"]).total_seconds()) < 60
            and "tx-gc-540" in str(policy))


OPEN_STATUSES = ("Submitted", "InReview", "Pended")


def stale_open_requests(open_requests: list[dict], now_utc: dt.datetime) -> list[dict]:
    """Open requests to close before a showing: earlier seed-pa runs' Texas
    requests (a new set is opened each run) and any other open request whose
    decision deadline passed more than a day ago (left over from older demo
    loads). Today's Texas overdue request is opened afresh, so it is kept."""
    stale = []
    for auth in open_requests:
        due = _parse_utc(auth.get("decisionDueAt"))
        if str(auth.get("id", "")).startswith("txpa-") or (due is not None and due < now_utc - dt.timedelta(days=1)):
            stale.append(auth)
    return stale


def tidy_open_requests(token: str, now_utc: dt.datetime) -> int:
    """Cancel stale open requests in the demo tenant so the console shows today's clocks."""
    open_requests = []
    for status_name in OPEN_STATUSES:
        page = 1
        while True:
            status, _, body = _call("GET", f"{AUTH_URL}/api/authorizations/search?status={status_name}"
                                           f"&page={page}&pageSize=200", token)
            if status != 200 or not isinstance(body, list) or not body:
                break
            open_requests += body
            if len(body) < 200:
                break
            page += 1
    stale = stale_open_requests(open_requests, now_utc)
    closed = 0
    for auth in stale:
        status, _, _ = _call("PUT", f"{AUTH_URL}/api/authorizations/{auth['id']}/status", token, {
            "status": "Cancelled", "notes": "Closed by the Texas demo setup: a stale synthetic demo request."})
        closed += 1 if status == 200 else 0
    if stale:
        print(f"Closed {closed} of {len(stale)} stale open demo requests (earlier runs, or past their deadline), "
              "so the console shows today's Texas clocks.\n")
    return closed


def cmd_seed_pa(_args) -> int:
    token = cho_demo.mint_token(TENANT)
    now = dt.datetime.now(dt.timezone.utc)
    tidy_open_requests(token, now)
    members, _ = build_members(random.Random(48), 120, now.date())
    holidays = {dt.date.fromisoformat(d) for d in DEMO_HOLIDAYS}
    fixtures = build_pa_fixtures(now, members, holidays)
    payload = [{k: v for k, v in fx.items() if not k.startswith("_")} for fx in fixtures]
    status, _, body = _call("POST", f"{AUTH_URL}/api/authorizations/dev-seed", token, {"authorizations": payload})
    if status != 200:
        print(f"dev-seed returned HTTP {status}: {str(body)[:500]}")
        return 1
    print(f"Opened {len(fixtures)} Medicaid prior authorizations on the Texas clocks (tenant '{TENANT}'):\n")
    mismatches = 0
    for fx in fixtures:
        exp = fx["_expected"]
        status, _, stored = _call("GET", f"{AUTH_URL}/api/authorizations/{fx['id']}", token)
        due = _parse_utc(stored.get("decisionDueAt")) if status == 200 and isinstance(stored, dict) else None
        policy = stored.get("decisionDeadlinePolicy", "?") if isinstance(stored, dict) else "?"
        agrees = clock_agrees(exp, due, policy)
        mismatches += 0 if agrees else 1
        print(f"  {fx['authorizationNumber']}  {exp['shows']}")
        print(f"     received {_ct(_parse_utc(fx['submittedDate']))}; Texas due {_ct(exp['texasDue'])}; "
              f"federal would be {_ct(exp['federalDue'])}")
        if exp["federalDue"] < exp["texasDue"]:
            print("     The federal clock is earlier here (holidays push the Texas business days out), so it stands.")
        print(f"     CHO: due {(_ct(due) if due else 'not set')}  policy {policy}  {'✓' if agrees else '✗ differs'}")
        print(f"     {PORTAL_URL}/authorizations/{fx['id']}")
    if mismatches:
        print(f"\n{mismatches} request(s) did not get the Texas clock. Check that 'demo.sh overlay' set "
              f"PriorAuthDeadlines__TexasMedicaid__Tenants__0={TENANT} on authorization-service.")
        return 1
    print("\nEvery request carries the Texas clock. Portal: Compliance → CMS-0057-F Console, or open one above.")
    return 0


# ── appeals, grievances and a sample letter ──────────────────────────────────
# A handful of cases so the Appeals list, a case record, its Documents panel and
# Appeals Insights have something to show, plus one approved acknowledgment
# template and a letter rendered from it. Each case is filed against a claim
# the drop loaded, so run this after "drop". Case numbers carry today's date:
# a second run the same day changes nothing, and a run on a later day adds a
# fresh set whose clocks have not run out (reset-demo.sh clears the old ones).

# correspondence-service stores letter type codes in upper case and looks a letter's type up exactly.
LETTER_TYPE = "APPEAL_ACK"
LETTER_TEMPLATE_NAME = "Appeal acknowledgment (demo sample)"

# Scenarios 1 and 2 appeal a prior authorization the plan's UM platform denied
# (the "auth" index into build_authorization_history: every seventh-plus-three
# row is a denial), because an expedited appeal is a pre-service appeal. 4 and 5
# are provider payment disputes on claims the core paid, so the claim's own
# record agrees with the case: the sample core file holds no denied claims.
APPEAL_SCENARIOS = [
    {"n": 1, "type": "Reconsideration", "urgent": False, "source": "ProviderPortal", "advance": ["submit"], "auth": 10,
     "shows": "Standard appeal of a denied therapy authorization, just filed: 30-day federal Medicaid clock",
     "reason": "The therapy visits were ordered by the member's pediatrician and meet the plan's own criteria. Records attached."},
    {"n": 2, "type": "Reconsideration", "urgent": True, "source": "CsrTranscription", "advance": ["submit", "begin-review"], "auth": 17,
     "shows": "Expedited appeal of a denied imaging authorization, in review: 72-hour clock",
     "reason": "The member is hospitalized and waiting on the MRI is delaying treatment. The treating physician asked for an expedited review by phone."},
    {"n": 3, "type": "Grievance", "urgent": False, "source": "CsrTranscription", "advance": ["submit"],
     "category": "Access to care",
     "shows": "Member grievance about access to care: 90-day clock",
     "denialCode": None, "denial": None,
     "reason": "The member could not get a specialist appointment within the plan's access standard and asked to file a complaint."},
    {"n": 4, "type": "Reconsideration", "urgent": False, "source": "Availity275", "advance": ["submit", "begin-review"],
     "shows": "Payment dispute on a paid claim, in review, received with attachments",
     "denialCode": "59", "denial": "Processed based on multiple or concurrent procedure rules.",
     "reason": "The second service was reduced as a concurrent procedure, but the visit notes show it was a separate session. Notes attached."},
    {"n": 5, "type": "Reconsideration", "urgent": False, "source": "ProviderPortal", "advance": [],
     "shows": "Payment dispute on a paid claim, draft, not yet submitted",
     "denialCode": "45", "denial": "Charge exceeds the fee schedule or contracted rate.",
     "reason": "The contracted rate for this code changed on the first of the month and the claim was priced at the old rate."},
]



def _rules_label(appeal: dict) -> str:
    """Which rules set the case's deadline, in words.

    The appeals service applies a State rule pack to grievances only. A claim
    appeal on this API is a provider claim dispute, and a State's member appeal
    clock must not reach it, so it runs on the federal clock by design
    (StateAppealDeadlinePolicy). Member appeals under a State pack are opened
    from a call (api/member-service-cases).
    """
    pack = appeal.get("rulePackVersion")
    return f"rule pack {pack}" if pack else "federal clock (State packs apply to grievances and to cases opened from a call)"


def build_appeal_fixtures(today: dt.date, members: list[dict], claims_by_member: dict[str, list[dict]]) -> list[dict]:
    """One case per scenario: against a denied prior authorization from the UM
    history, or against a different member's first loaded claim."""
    by_id = {m["Member id"]: m for m in members}
    auths = build_authorization_history(random.Random(48 + 1), members, today)
    with_claims = iter(m for m in members if claims_by_member.get(m["Member id"]))
    fixtures = []
    for scenario in APPEAL_SCENARIOS:
        if scenario.get("auth") is not None:
            auth = auths[scenario["auth"]]
            if auth["status"] != "denied":
                raise ValueError(f"authorization {auth['authorization_number']} is {auth['status']}, not denied")
            member = by_id[auth["member_id"]]
            decision_id = number = auth["authorization_number"]
            provider_npi, charge = auth["requesting_provider_npi"], 0.0
            # appeals-service takes a claim adjustment reason code (five characters at most);
            # 50 is the one for medical necessity, with the UM platform's own wording beside it.
            denial_code, denial = "50", auth["denial_reason"]
        else:
            member = next(with_claims, None)
            if member is None:
                break
            claim = claims_by_member[member["Member id"]][0]
            decision_id, number = claim["id"], claim.get("claimNumber") or claim["id"]
            provider_npi, charge = claim.get("billingProviderNPI"), float(claim.get("totalChargeAmount") or 0)
            denial_code, denial = scenario["denialCode"], scenario["denial"]
        body = {
            "appealNumber": f"TXA-{today:%Y%m%d}-{scenario['n']:02d}",
            "claimId": decision_id,
            "claimNumber": number,
            "memberId": member["Member id"],
            "patientName": f"{member['First name']} {member['Last name']}",
            "providerNPI": provider_npi or PROVIDERS[0]["npi"],
            "providerName": next((p["name"] for p in PROVIDERS if p["npi"] == provider_npi), None),
            "deniedAmount": round(charge, 2),
            "appealedAmount": round(charge, 2),
            "appealType": scenario["type"],
            "appealLevel": "FirstLevel",
            "lineOfBusiness": "Medicaid",
            "state": "TX",
            "appealReason": scenario["reason"],
            "source": scenario["source"],
            "isUrgent": scenario["urgent"],
        }
        if denial_code:
            body["denialReasonCode"] = denial_code
            body["denialReason"] = denial
        if scenario.get("category"):
            body["grievanceCategory"] = scenario["category"]
        fixtures.append({"body": body, "advance": scenario["advance"], "shows": scenario["shows"], "member": member})
    return fixtures


def ack_template_body(effective_from: dt.date) -> dict:
    """A plan-authored sample, not HHSC's prescribed notice; the locked block says so."""
    return {
        "letterTypeCode": LETTER_TYPE,
        "name": LETTER_TEMPLATE_NAME,
        "kind": "PlanAuthored",
        "scope": {"state": "TX", "lineOfBusiness": "Medicaid"},
        "effectiveFrom": effective_from.isoformat(),
        "readingLevelMax": 8,
        "blocks": [
            {"id": "date", "text": "{{ letter.date }}"},
            {"id": "address", "kind": "AddressBlock"},
            {"id": "heading", "kind": "Heading", "text": "We got your appeal"},
            {"id": "body", "text": "Dear {{ member.name }}, we got your appeal {{ appeal.id }} on {{ appeal.receivedDate }}. "
                                   "We will look at it and send you our answer in writing by {{ appeal.dueDate }}."},
            {"id": "help", "text": "You can send us more facts or papers at any time. You can ask for a free copy of your file. "
                                   "If you need help, call the number on your plan card."},
            {"id": "rights", "locked": True,
             "text": "If we do not change our answer, you can ask the State for a fair hearing. "
                     "This is a sample letter with made-up data. It is not the notice the State prescribes."},
        ],
        "requiredBlocks": ["body", "rights"],
    }


def _approved_template(s: Steps, author: str, approver: str, today: dt.date) -> bool:
    """Letter type plus one approved template, written by one person and approved by another."""
    base = f"{CORRESPONDENCE_URL}/api/v1/correspondence"
    status, _, body = _call("POST", f"{base}/letter-types", author, {
        "code": LETTER_TYPE, "name": "Appeal acknowledgment", "category": "Appeal", "audience": "Member"})
    if status not in (200, 201, 409):
        s.fail(f"letter type {LETTER_TYPE}", status, body)
        return False
    status, _, templates = _call("GET", f"{base}/templates?letterType={LETTER_TYPE}", author)
    if status != 200 or not isinstance(templates, list):
        s.fail("list letter templates", status, templates)
        return False
    ours = [t for t in templates if t.get("name") == LETTER_TEMPLATE_NAME]
    if any(str(t.get("status")) in ("Approved", "1") for t in ours):
        s.ok("acknowledgment template already approved")
        return True
    if ours:
        template_id, version = ours[0].get("templateId"), ours[0].get("version", 1)
    else:
        status, _, created = _call("POST", f"{base}/templates", author, ack_template_body(today.replace(month=1, day=1)))
        if status not in (200, 201) or not isinstance(created, dict):
            s.fail("draft the acknowledgment template", status, created)
            return False
        template_id, version = created.get("templateId"), created.get("version", 1)
    status, _, body = _call("POST", f"{base}/templates/{template_id}/versions/{version}/approve", approver)
    if status != 200:
        s.fail("approve the acknowledgment template as a second person", status, body)
        return False
    s.ok("acknowledgment template drafted by one person, approved by another")
    return True


def _appeal_fixture_set(token: str, today: dt.date) -> list[dict] | None:
    """Today's appeal fixtures, built from the claims loaded for the first members
    (the same members and claims each time, so other commands find the same cases)."""
    members, _ = build_members(random.Random(48), 120, today)
    claims_by_member: dict[str, list[dict]] = {}
    for member in members[:20]:
        if len(claims_by_member) >= len(APPEAL_SCENARIOS):
            break
        status, _, claims = _call("GET", f"{CLAIMS_URL}/api/claims/search?memberId={member['Member id']}&pageSize=5", token)
        if status == 200 and isinstance(claims, list):
            txc_claims = [c for c in claims if str(c.get("claimNumber", "")).startswith("TXC-")] or claims
            if txc_claims:
                claims_by_member[member["Member id"]] = txc_claims
    if len(claims_by_member) < len(APPEAL_SCENARIOS):
        print(f"Found claims for only {len(claims_by_member)} member(s). Run 'demo.sh drop' first so there are claims to appeal.")
        return None
    return build_appeal_fixtures(today, members, claims_by_member)


def _ack_letter(s: Steps, token: str, member: dict, appeal: dict, today: dt.date) -> None:
    """Renders the acknowledgment letter for one appeal; it is stored on the appeal in the catalog."""
    name = f"{member['First name']} {member['Last name']}"
    due = _parse_utc(appeal.get("targetResponseDate"))
    status, _, letter = _call("POST", f"{CORRESPONDENCE_URL}/api/v1/correspondence/letters", token, {
        "letterTypeCode": LETTER_TYPE,
        "subjects": [{"kind": "Member", "id": member["Member id"]}, {"kind": "Appeal", "id": appeal["id"]}],
        "recipient": {"name": name, "addressLine1": member["Home_Address line"], "city": member["Home_City"],
                      "state": member["Home_State"], "postalCode": member["Home_Zip code"]},
        "data": {"member": {"name": name},
                 "appeal": {"id": appeal.get("appealNumber"), "receivedDate": f"{today:%B} {today.day}, {today.year}",
                            "dueDate": f"{due:%B} {due.day}, {due.year}" if due else "the date in your plan's rules"}},
        "state": "TX", "lineOfBusiness": "Medicaid", "letterDate": today.isoformat(),
        "reason": "Demo acknowledgment letter",
    })
    # The answer echoes the recipient's name and address: report the outcome, not the letter.
    if status in (200, 201) and isinstance(letter, dict) and str(letter.get("status")) in ("Rendered", "0"):
        s.ok(f"letter rendered, checked and stored with appeal {appeal.get('appealNumber')}")
        print(f"     {PORTAL_URL}/correspondence   and the Documents panel on {PORTAL_URL}/appeals/{appeal['id']}")
    else:
        s.fail("render the acknowledgment letter", status, _problem_title(letter))


def cmd_seed_appeals(_args) -> int:
    token = cho_demo.mint_token(TENANT)
    approver = cho_demo.mint_token(TENANT, subject=f"demo-compliance-{TENANT}", name="Demo Compliance Officer")
    today = dt.datetime.now(dt.timezone.utc).date()
    s = Steps()

    fixtures = _appeal_fixture_set(token, today)
    if fixtures is None:
        return 1
    print(f"Appeals and grievances for tenant '{TENANT}':\n")
    first = None
    for fx in fixtures:
        number = fx["body"]["appealNumber"]
        status, _, existing = _call("GET", f"{APPEALS_URL}/api/appeals/number/{number}", token)
        if status == 200 and isinstance(existing, dict):
            appeal = existing
            s.ok(f"{number} already loaded: {fx['shows']}")
        else:
            status, _, appeal = _call("POST", f"{APPEALS_URL}/api/appeals", token, fx["body"])
            if status not in (200, 201) or not isinstance(appeal, dict):
                s.fail(f"create {number}", status, appeal)
                continue
            for step in fx["advance"]:
                status, _, moved = _call("POST", f"{APPEALS_URL}/api/appeals/{appeal['id']}/{step}", token, {})
                if status != 200:
                    s.fail(f"{number}: {step}", status, moved)
                    break
            s.ok(f"{number}  {fx['shows']}")
        due = _parse_utc(appeal.get("targetResponseDate"))
        print(f"     due {_ct(due) if due else 'not set'}  {_rules_label(appeal)}")
        print(f"     {PORTAL_URL}/appeals/{appeal['id']}")
        first = first or (fx, appeal)

    print("\nSample letter:\n")
    if first and _approved_template(s, token, approver, today):
        fx, appeal = first
        _ack_letter(s, token, fx["member"], appeal, today)

    if s.failed:
        print(f"\n{s.failed} step(s) failed. Appeals need 'demo.sh drop' first; letters need correspondence-service and document-service running.")
        return 1
    print("\nPortal: Appeals for the list and Appeals Insights; Correspondence for the letter and its template.")
    return 0


# ── documents ────────────────────────────────────────────────────────────────
# For the documents walkthrough: provider records that arrive as X12 275s.
# One is filed on the payment-dispute appeal (scenario 04) and linked to the
# claim it disputes, beside that appeal's acknowledgment letter. Another names
# an attachment control number no claim has announced, so it is held under
# its provider until someone files it on a claim. Synthetic data only.

DOCUMENTS_MEMBER = "TXM7100001"  # the walkthrough files the held 275 on this member's first TXC- claim
DEMO_PAYER = ("TXDEMO", "Synthetic Texas Medicaid plan")


def demo_pdf(title: str, lines: list[str]) -> bytes:
    """A one-page PDF with a title and a few lines of text, marked synthetic."""
    def esc(text: str) -> str:
        return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    text = [f"BT /F1 16 Tf 72 720 Td ({esc(title)}) Tj ET"]
    y = 690
    for line in lines + ["", "SYNTHETIC DEMO DOCUMENT. No real patient, provider or plan."]:
        text.append(f"BT /F1 11 Tf 72 {y} Td ({esc(line)}) Tj ET")
        y -= 18
    stream = "\n".join(text).encode("latin-1", errors="replace")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for n, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % n + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(out)


def synthetic_275(control_number: str, provider_npi: str, member_id: str, when: dt.datetime) -> str:
    """A short 275 envelope for the record: the attachment-service files it as channel X12-275."""
    d, t = when.strftime("%y%m%d"), when.strftime("%H%M")
    return "~".join([
        f"ISA*00*          *00*          *ZZ*{provider_npi:<15}*ZZ*{DEMO_PAYER[0]:<15}*{d}*{t}*^*00501*000000275*0*T*:",
        f"GS*PI*{provider_npi}*{DEMO_PAYER[0]}*{when:%Y%m%d}*{t}*275*X*005010X210",
        "ST*275*0001*005010X210", "BGN*02*" + control_number + f"*{when:%Y%m%d}",
        f"NM1*PR*2*{DEMO_PAYER[1]}*****PI*{DEMO_PAYER[0]}", f"NM1*41*2*SYNTHETIC PROVIDER*****XX*{provider_npi}",
        f"NM1*QC*1*SYNTHETIC*MEMBER****MI*{member_id}", f"TRN*2*{control_number}",
        "SE*8*0001", "GE*1*275", "IEA*1*000000275", ""])


def _post_form(url: str, token: str, fields: dict, file: tuple[str, bytes] | None = None):
    """multipart/form-data POST: text fields and one PDF file."""
    import urllib.error
    import urllib.request
    boundary = uuid.uuid4().hex
    body = bytearray()
    for key, value in fields.items():
        if value is None:
            continue
        body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n").encode()
    if file:
        name, content = file
        body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\n"
                 "Content-Type: application/pdf\r\n\r\n").encode() + content + b"\r\n"
    body += f"--{boundary}--\r\n".encode()
    req = urllib.request.Request(url, data=bytes(body), method="POST", headers={
        "Authorization": f"Bearer {token}", "X-Tenant-ID": TENANT, "Accept": "application/json",
        "Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw = resp.read()
            return resp.status, json.loads(raw) if raw[:1] in (b"{", b"[") else raw.decode(errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")
    except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
        return 0, str(e)


def _problem_title(body) -> str:
    """What went wrong, without the record: attachment and claim answers carry the
    patient's name and member id, so only a problem's title or a short plain-text
    error is reported."""
    if isinstance(body, dict):
        return str(body.get("title") or body.get("detail") or "")[:200]
    if isinstance(body, str) and not body.lstrip().startswith(("{", "[")):
        return body[:200]
    return ""


def _catalog_documents(token: str, kind: str, subject_id: str) -> list[dict] | None:
    status, _, body = _call("GET", f"{DOCUMENT_URL}/api/v1/documents?subjectKind={kind}&subjectId={subject_id}", token)
    if status != 200:
        return None
    docs = body.get("documents", body.get("items")) if isinstance(body, dict) else body
    return docs if isinstance(docs, list) else None


def _channel(doc: dict) -> str:
    source = doc.get("source") or {}
    return str(source.get("channel") or "") if isinstance(source, dict) else ""


def _attachment_fields(control_number: str, npi: str, member: dict, document_type: str, when: dt.datetime) -> dict:
    return {
        "AttachmentControlNumber": control_number,
        "PayerId": DEMO_PAYER[0], "PayerName": DEMO_PAYER[1],
        "ProviderId": npi, "ProviderName": next((p["name"] for p in PROVIDERS if p["npi"] == npi), None),
        "SubscriberId": member["Member id"],
        "PatientFirstName": member["First name"], "PatientLastName": member["Last name"],
        "DocumentType": document_type, "DocumentFormat": "PDF",
        "RawX12": synthetic_275(control_number, npi, member["Member id"], when),
        "SubmittedDate": when.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def _dispute_records(s: Steps, token: str, approver: str, fixtures: list[dict], today: dt.date) -> None:
    """The payment dispute's 275 records, also linked to the disputed claim, and its acknowledgment letter."""
    fx = next((f for f in fixtures if f["body"]["appealNumber"].endswith("-04")), None)
    if fx is None:
        s.fail("find the payment-dispute appeal fixture", "n/a", "no scenario 04")
        return
    number, claim_id, npi = fx["body"]["appealNumber"], fx["body"]["claimId"], fx["body"]["providerNPI"]
    status, _, appeal = _call("GET", f"{APPEALS_URL}/api/appeals/number/{number}", token)
    if status != 200 or not isinstance(appeal, dict):
        s.fail(f"{number} is not loaded; run 'demo.sh appeals' first", status, appeal)
        return
    docs = _catalog_documents(token, "Appeal", appeal["id"])
    if docs is None:
        s.fail(f"list the documents on {number}", "n/a", "document-service did not answer")
        return

    if any(_channel(d) == "X12-275" for d in docs):
        s.ok(f"{number}: the provider's 275 records are already on file")
    else:
        now = dt.datetime.now(dt.timezone.utc)
        member = fx["member"]
        pdf = demo_pdf("Operative report and itemized bill", [
            f"Patient: {member['First name']} {member['Last name']}  (member {member['Member id']})",
            f"Claim in dispute: {fx['body']['claimNumber']}",
            "Two procedures in one session, each separately documented.",
            "Submitted in support of a payment dispute (multiple procedure reduction).",
            # The catalog merges identical files into one document, so each day's dispute
            # gets its own copy instead of joining the earlier appeals' file.
            f"Appeal {number}, sent {now:%Y-%m-%d %H:%M} UTC."])
        status, attachment = _post_form(f"{ATTACHMENT_URL}/api/attachments", token,
                                        {**_attachment_fields(f"TXR{today:%Y%m%d}04", npi, member,
                                                              "Operative report and itemized bill", now),
                                         "AppealId": appeal["id"]},
                                        ("records.pdf", pdf))
        if status not in (200, 201) or not isinstance(attachment, dict) or not attachment.get("documentId"):
            s.fail(f"{number}: file the provider's 275", status, _problem_title(attachment))
            return
        s.ok(f"{number}: the provider's 275 records filed on the appeal")
        status, _, linked = _call("POST", f"{DOCUMENT_URL}/api/v1/documents/{attachment['documentId']}/links"
                                          f"?subjectKind=Appeal&subjectId={appeal['id']}", token, {"link": f"Claim:{claim_id}"})
        if status != 200:
            s.fail(f"{number}: link the records to the disputed claim", status, _problem_title(linked))
        else:
            s.ok(f"{number}: the same file linked to the disputed claim")

    if any(_channel(d) == "Generated" for d in docs):
        s.ok(f"{number}: the acknowledgment letter is already on file")
    elif _approved_template(s, token, approver, today):
        _ack_letter(s, token, fx["member"], appeal, today)
    print(f"     {PORTAL_URL}/appeals/{appeal['id']}/documents")


def _held_attachment(s: Steps, token: str, today: dt.date) -> None:
    """A 275 whose control number no claim has announced, from the billing provider of
    the member's first TXC- claim (the claim the walkthrough files it on)."""
    status, _, claims = _call("GET", f"{CLAIMS_URL}/api/claims/search?memberId={DOCUMENTS_MEMBER}&pageSize=20", token)
    if status != 200 or not isinstance(claims, list) or not claims:
        s.fail(f"find a claim for {DOCUMENTS_MEMBER}; run 'demo.sh seed' first", status, _problem_title(claims))
        return
    claim = next((c for c in claims if str(c.get("claimNumber", "")).startswith("TXC-")), claims[0])
    npi = str(claim.get("billingProviderNPI") or "").strip()
    if not npi:
        s.fail(f"claim {claim.get('claimNumber')} has no billing provider NPI", "n/a", "")
        return
    status, _, held = _call("GET", f"{ATTACHMENT_URL}/api/attachments/unmatched", token)
    if status != 200 or not isinstance(held, list):
        s.fail("list the held attachments", status, _problem_title(held))
        return
    if any(str(h.get("providerId")) == npi and h.get("subscriberId") == DOCUMENTS_MEMBER for h in held):
        s.ok(f"a 275 for {DOCUMENTS_MEMBER} is already held, from that claim's billing provider")
    else:
        members, _ = build_members(random.Random(48), 120, today)
        member = next((m for m in members if m["Member id"] == DOCUMENTS_MEMBER), None)
        if member is None:
            s.fail(f"member {DOCUMENTS_MEMBER} is not in the generated set", "n/a", "")
            return
        now = dt.datetime.now(dt.timezone.utc)
        control = f"ACN{now:%Y%m%d%H%M%S}"
        pdf = demo_pdf("Progress notes", [
            f"Patient: {member['First name']} {member['Last name']}  (member {DOCUMENTS_MEMBER})",
            f"Attachment control number: {control}",
            "Office visit notes supporting the services billed."])
        status, attachment = _post_form(f"{ATTACHMENT_URL}/api/attachments", token,
                                        _attachment_fields(control, npi, member, "Progress notes", now),
                                        ("notes.pdf", pdf))
        if status not in (200, 201) or not isinstance(attachment, dict):
            s.fail("send the 275 that no claim has announced", status, _problem_title(attachment))
            return
        if attachment.get("status") != "Unmatched":
            s.fail(f"the 275 was {attachment.get('status')}, not held", status, "")
            return
        s.ok(f"a 275 ({control}) held: no claim has announced its control number")
    print(f"     to file it on: claim {claim.get('claimNumber')} (id {claim.get('id')})")
    print(f"     {PORTAL_URL}/admin/unmatched-attachments")


def _latest_appeal_day(token: str, today: dt.date, days: int = 7) -> dt.date | None:
    """The most recent UTC day whose payment-dispute appeal (scenario 04) is loaded."""
    for back in range(days + 1):
        day = today - dt.timedelta(days=back)
        status, _, _ = _call("GET", f"{APPEALS_URL}/api/appeals/number/TXA-{day:%Y%m%d}-04", token)
        if status == 200:
            return day
    return None


def cmd_seed_documents(_args) -> int:
    token = cho_demo.mint_token(TENANT)
    approver = cho_demo.mint_token(TENANT, subject=f"demo-compliance-{TENANT}", name="Demo Compliance Officer")
    today = dt.datetime.now(dt.timezone.utc).date()
    s = Steps()
    print(f"Documents for tenant '{TENANT}':\n")
    # The appeals carry the UTC date they were seeded on, so after midnight UTC
    # (5 p.m. in Phoenix) today's numbers don't exist yet: use the latest day loaded.
    seeded = _latest_appeal_day(token, today)
    if seeded is None:
        s.fail("find the sample appeals; run 'demo.sh appeals' first", "n/a", "none in the last 7 days")
    else:
        fixtures = _appeal_fixture_set(token, seeded)
        if fixtures is None:
            return 1
        _dispute_records(s, token, approver, fixtures, seeded)
    _held_attachment(s, token, today)
    if s.failed:
        print(f"\n{s.failed} step(s) failed. Documents need 'demo.sh seed' (claims and appeals) first, "
              "and attachment-service, document-service and correspondence-service running.")
        return 1
    return 0


# ── call tracking ────────────────────────────────────────────────────────────

def cmd_call_prep(_args) -> int:
    """What the call-tracking walkthrough needs first: the plan's contact reasons."""
    token = cho_demo.mint_token(TENANT)
    status, _, body = _call("POST", f"{CONTACT_URL}/api/contact-reasons/seed", token, {})
    if status != 200:
        print(f"Could not load the starter contact reasons (HTTP {status}: {str(body)[:300]})", file=sys.stderr)
        return 1
    print("Contact reasons ready.")
    return 0


# ── report ───────────────────────────────────────────────────────────────────

def cmd_report(_args) -> int:
    token = cho_demo.mint_token(TENANT)
    cho_demo.heading("Daily file drop")
    status, _, body = _call("GET", f"{CLAIMS_URL}/api/v1/claims/import/cpcds/drops/report?days=30", token)
    if status == 200:
        print(json.dumps(body, indent=2)[:2500])
    else:
        print(f"  HTTP {status}: {str(body)[:300]}")
    cho_demo.heading("Latest shadow adjudication run")
    status, _, runs = _call("GET", f"{CLAIMS_URL}/api/v1/claims/shadow-adjudication/runs?limit=1", token)
    run = (runs[0] if isinstance(runs, list) and runs else
           (runs.get("items") or [None])[0] if isinstance(runs, dict) else None)
    if run:
        status, _, rep = _call("GET", f"{CLAIMS_URL}/api/v1/claims/shadow-adjudication/runs/{run['id']}/report?top=10", token)
        print(json.dumps(rep, indent=2)[:3000] if status == 200 else f"  HTTP {status}: {str(rep)[:300]}")
    else:
        print(f"  no shadow run yet (HTTP {status})")
    print(f"\nPortal: {PORTAL_URL}/shadow-adjudication and {PORTAL_URL}/compliance/cms-0057f")
    return 0


# ── fhir ─────────────────────────────────────────────────────────────────────

def cmd_fhir(args) -> int:
    token = cho_demo.mint_token(TENANT)
    member = args.member
    for path in (f"Patient/{member}", f"Coverage?patient={member}", f"ExplanationOfBenefit?patient={member}",
                 f"ExplanationOfBenefit?patient={member}&type=pharmacy"):
        status, headers, body = _call("GET", f"{FHIR_URL}/fhir/r4/{path}", token)
        label = headers.get("X-CHO-Data-Class") or headers.get("x-cho-data-class") or "-"
        summary = ""
        if isinstance(body, dict):
            summary = f"{body.get('resourceType')} total={body.get('total', len(body.get('entry', []) or []))}" \
                if body.get("resourceType") == "Bundle" else f"{body.get('resourceType')} {body.get('id', '')}"
        print(f"  GET /fhir/r4/{path:<48} {status}  data-class={label}  {summary}")
    return 0


# ── a retroactive rate change ────────────────────────────────────────────────
# The State raises one rate and backdates it. Loading the new schedule records
# the change; Rate change reprocessing (/retro-rate) then measures it against
# the claims already paid. "seed" loads the original schedule again.
RATE_CHANGE = {"code": "99214", "non_facility": 82.40, "facility": 60.20}


def rate_change_csv(original: bytes) -> bytes:
    """The sample fee schedule with RATE_CHANGE applied to its one code."""
    out, hit = [], False
    for line in original.decode().splitlines():
        cells = line.split(",")
        if cells[0] == RATE_CHANGE["code"] and len(cells) >= 5:
            cells[3], cells[4] = f"{RATE_CHANGE['non_facility']:.2f}", f"{RATE_CHANGE['facility']:.2f}"
            hit = True
        out.append(",".join(cells))
    if not hit:
        raise ValueError(f"{RATE_CHANGE['code']} is not in the sample fee schedule")
    return ("\n".join(out) + "\n").encode()


def cmd_rate_change(_args) -> int:
    token = cho_demo.mint_token(TENANT)
    s = Steps()
    code = RATE_CHANGE["code"]
    print(f"Retroactive rate change for tenant '{TENANT}': {code} raised to ${RATE_CHANGE['non_facility']:.2f}, effective {EFFECTIVE}\n")
    csv_bytes = rate_change_csv((FIXTURES / "fee-schedule.csv").read_bytes())
    for program in PROGRAMS.values():
        name = f"Sample Texas Medicaid {program['name']} {EFFECTIVE[:4]}".replace(" ", "%20").replace("(", "%28").replace(")", "%29")
        status, body = _multipart(
            f"{BENEFIT_URL}/api/v1/fee-schedules/import/csv?name={name}&effectiveDate={EFFECTIVE}&type=Medicaid"
            f"&planId={program['planId']}&jurisdiction=TX&dryRun=false&replace=true", token, "file", "fee-schedule.csv", csv_bytes)
        outcome = str(body.get("outcome")) if isinstance(body, dict) else ""
        # The outcome arrives as its name or its number (Replaced is 2, Unchanged 3).
        if status == 200 and outcome in ("Replaced", "2"):
            s.ok(f"{program['planId']}: new schedule loaded (revision recorded)")
        elif status == 200 and outcome in ("Unchanged", "3"):
            s.ok(f"{program['planId']}: the raised rate was already loaded")
        else:
            s.fail(f"{program['planId']} fee schedule not replaced (outcome {outcome or 'unknown'})", status, body)

    # What the change history recorded, then a dry run of each against paid claims,
    # so the log shows whether the screen will have something to measure.
    status, _, changes = _call("GET", f"{BENEFIT_URL}/api/v1/fee-schedules/changes?limit=30", token)
    rows = changes if isinstance(changes, list) else (changes or {}).get("items") if isinstance(changes, dict) else None
    if status != 200 or not isinstance(rows, list):
        s.fail("read the fee schedule change history", status, changes)
        return 1
    seen = set()
    for change in rows:
        schedule = change.get("feeScheduleId")
        if schedule in seen or code not in (change.get("changedCodes") or []):
            continue
        seen.add(schedule)
        if schedule.endswith(":TX-STAR-SYN"):
            # The recording measures this one on screen; measuring it here too
            # would list the same run twice on the Impact runs tab.
            print(f"\n  {change.get('feeScheduleName')}: revision {change.get('previousRevision')} to "
                  f"{change.get('newRevision')}, {change.get('linesRateIncreased')} up. Left for the recording to measure.")
            continue
        print(f"\n  {change.get('feeScheduleName')}: revision {change.get('previousRevision')} to {change.get('newRevision')}, "
              f"codes {change.get('changedCodes')}, {change.get('linesRateIncreased')} up, {change.get('linesRateDecreased')} down")
        status, _, run = _call("POST", f"{CLAIMS_URL}/api/v1/claims/retro-rate/impact-runs", token,
                               {"feeScheduleId": schedule, "revision": change.get("newRevision")})
        if status not in (200, 201) or not isinstance(run, dict):
            s.fail(f"dry run for {schedule}", status, run)
            continue
        summary = {k: v for k, v in run.items() if not isinstance(v, (list, dict)) and k not in ("id", "tenantId")}
        s.ok(f"dry run: {json.dumps(summary, default=str)[:900]}")
        for note in (run.get("notes") or [])[:4]:
            print(f"     note: {note}")
    if not seen:
        s.fail(f"no recorded change names {code}", status, [
            {k: r.get(k) for k in ("id", "kind", "newRevision", "changedCodes", "changedAt")} for r in rows[:6]])
    print(f"\nPortal: Rate change reprocessing ({PORTAL_URL}/retro-rate). Run 'seed' afterwards to load the original rates again.")
    return 0 if s.failed == 0 else 1


# ── the federal exclusion check, both ways ─────────────────────────────────

def _texas_member_npis() -> set:
    return {p["npi"] for p in PROVIDERS}


AI_CLAIM_PREFIX = "AIDEMO-"


def _set_aside_earlier_ai_claims(s, token: str) -> None:
    """Deny the AI demo claims an earlier take left pended, so the work queue a
    new take records shows only its own claim. Synthetic claims only: the
    claim number prefix is the one cho_demo seed-ai-claim gives."""
    status, _, items = _call("GET", f"{cho_demo.CLAIMS_URL}/api/claims/work-queue/items?limit=200", token)
    if status != 200 or not isinstance(items, list):
        s.fail("work queue not read", status, items)
        return
    earlier = [i for i in items if str(i.get("claimNumber") or "").startswith(AI_CLAIM_PREFIX)]
    for item in earlier:
        status, _, body = _call("POST", f"{cho_demo.CLAIMS_URL}/api/claims/work-queue/{item['claimId']}/resolve", token,
                                {"disposition": "Deny", "reason": "Set aside: a claim from an earlier AI examiner demo take"})
        if status == 200:
            s.ok(f"{item['claimNumber']} set aside (earlier take)")
        else:
            s.fail(f"{item['claimNumber']} not set aside", status, body)


def cmd_ai_claim(args) -> int:
    """The AI examiner's demo claim, billed by the verified facility so it clears
    the exclusion check and pends only on the NCCI edit."""
    token = cho_demo.mint_token(TENANT)
    s = Steps()
    network_id = _ensure_network(s, token)
    if not network_id or not _ensure_provider(s, token, network_id, [p["planId"] for p in PROGRAMS.values()],
                                              VERIFIED_FACILITY):
        return 1
    # The plans cover the claim's service type (an appendectomy in the hospital:
    # Inpatient Hospital), and the sample schedule prices its two codes (44950,
    # 44005). Without either the claim is denied or pended before the NCCI edit,
    # which the AI never sees.
    for plan in json.loads((FIXTURES / "benefit-plans.json").read_text()):
        _ensure_plan_benefits(s, token, plan)
    _load_fee_schedule(s, token, FIXTURES)
    if not args.dry_run:
        _set_aside_earlier_ai_claims(s, token)
    if s.failed:
        return 1
    return cho_demo.cmd_seed_ai_claim(argparse.Namespace(
        provider_npi=VERIFIED_FACILITY["npi"], provider_name=AI_CLAIM_BILLING_NAME,
        # Place of service 21 (inpatient hospital). CHO's default service
        # categories map any surgery code (10000-69999) at POS 21, 22 or 23 to
        # Inpatient Hospital, so the plans need that benefit (added above).
        member_from_npis=",".join(sorted(_texas_member_npis())), service_date=None, pos=AI_CLAIM_POS,
        dry_run=args.dry_run, id_file=args.id_file))


AI_CLAIM_POS = "21"

CAUGHT_LINE = ("99213", "Office visit, established patient", 125.00)
CAUGHT_DIAGNOSIS = {"code": "J06.9", "codeQualifier": "ABK", "pointerNumber": 1,
                    "description": "Acute upper respiratory infection, unspecified"}


def build_caught_claim(template: dict, npi: str, name: str, service_date: str, number: str) -> dict:
    """One office visit from the provider under check, for a Texas member."""
    when = f"{service_date}T00:00:00Z"
    copy = ("memberId", "subscriberId", "subscriberFirstName", "subscriberLastName",
            "patientFirstName", "patientLastName", "lineOfBusiness")
    claim = {k: template[k] for k in copy if template.get(k) not in (None, "")}
    code, text, charge = CAUGHT_LINE
    claim.update({
        "tenantId": TENANT, "claimNumber": number, "claimType": 1, "placeOfServiceCode": "11",
        "billingProviderNPI": npi, "serviceProviderNPI": npi, "billingProviderName": name,
        "serviceDateFrom": when, "serviceDateTo": when, "diagnosisCodes": [dict(CAUGHT_DIAGNOSIS)],
        "claimLines": [{"lineNumber": 1, "procedureCode": code, "procedureDescription": text, "modifiers": [],
                        "chargeAmount": charge, "units": 1, "serviceDateFrom": when, "serviceDateTo": when,
                        "diagnosisPointers": [1], "placeOfServiceCode": "11"}],
        "totalChargeAmount": charge,
    })
    return claim


def cmd_caught_claim(args) -> int:
    """A claim the federal exclusion check stops. By default the invented flagged
    facility (held for manual review: the registry can't verify it). With --npi,
    a provider named at demo time, such as a facility on the current exclusion
    list (denied as excluded); that NPI is used only for this call."""
    token = cho_demo.mint_token(TENANT)
    s = Steps()
    live = bool(args.npi)
    if live and not is_valid_npi(args.npi):
        print("  --npi is not a valid NPI (10 digits with its check digit).")
        return 1
    provider = dict(FLAGGED_FACILITY) if not live else {
        "key": "live", "npi": args.npi, "name": LIVE_CHECK_PROVIDER_NAME,
        "taxonomy": "261Q00000X", "specialty": "Clinic", "kind": "checked"}
    cho_demo.heading("A claim the federal exclusion check stops")
    network_id = _ensure_network(s, token)
    # In the network and credentialed, so the exclusion check is the only thing
    # that can stop the claim.
    if not network_id or not _ensure_provider(s, token, network_id, [p["planId"] for p in PROGRAMS.values()], provider):
        return 1
    passed, reason = cho_demo.provider_check(token, provider["npi"])
    print(f"  provider check: {'passed' if passed else reason}")
    if not passed:
        cho_demo.explain_provider_check(token, provider["npi"])
    if passed:
        print("  This provider passes the check, so the claim won't be stopped. Pick another NPI.")
        return 1
    templates = cho_demo.find_templates(token, _texas_member_npis())
    if not templates:
        print("  no Texas demo claim to borrow a member from; run 'demo.sh seed' first.")
        return 1
    day = cho_demo.free_service_date(token, templates[0]["memberId"])
    if day is None:
        print("  no free service date in the last 90 days for the borrowed member.")
        return 1
    number = "CHECKDEMO-" + time.strftime("%Y%m%d%H%M%S", time.gmtime())
    claim = build_caught_claim(templates[0], provider["npi"], provider["name"], day, number)
    if args.dry_run:
        print(f"  would submit {number}: {CAUGHT_LINE[0]} on {day} from {'the provider named at demo time' if live else provider['name']}")
        return 0
    submitted = cho_demo.submit_and_adjudicate(token, claim)
    if submitted is None:
        return 1
    claim_id, _, state, pend = submitted
    stopped = (state == "Pended" and pend.get("pendCode") == "MEDREVIEW") or state in ("Deny", "Denied")
    print("  The exclusion check stopped the claim." if stopped else "  The claim wasn't stopped by the exclusion check.")
    print(f"  portal: {PORTAL_URL}/claims/{claim_id}")
    return 0 if stopped else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("generate")
    gen.add_argument("--out", default=os.environ.get("TX_DEMO_OUT", "./tx-demo-drop"))
    gen.add_argument("--date", help="the drop's date (default: today in Central time)")
    gen.set_defaults(func=cmd_generate)
    setup = sub.add_parser("setup")
    setup.add_argument("--plan-scale", action="store_true",
                       help="also load what plan_scale.py's claims need (use a tenant of its own)")
    setup.set_defaults(func=cmd_setup)
    drop_run = sub.add_parser("drop-run")
    drop_run.add_argument("--expect", nargs="*", help="file names to wait for, loaded by this run or the worker's")
    drop_run.add_argument("--wait", type=int, default=180, help="seconds to wait for --expect")
    drop_run.set_defaults(func=cmd_drop_run)
    sub.add_parser("seed-pa").set_defaults(func=cmd_seed_pa)
    sub.add_parser("seed-appeals").set_defaults(func=cmd_seed_appeals)
    sub.add_parser("seed-documents").set_defaults(func=cmd_seed_documents)
    sub.add_parser("rate-change").set_defaults(func=cmd_rate_change)
    sub.add_parser("call-prep").set_defaults(func=cmd_call_prep)
    ai_claim = sub.add_parser("ai-claim", help="the AI examiner's demo claim, billed by the verified facility")
    ai_claim.add_argument("--id-file", help="write the submitted claim's id here (the recorder reads it)")
    ai_claim.add_argument("--dry-run", action="store_true")
    ai_claim.set_defaults(func=cmd_ai_claim)
    caught = sub.add_parser("caught-claim", help="a claim the federal exclusion check stops")
    caught.add_argument("--npi", help="live demos: a provider named at demo time (e.g. on today's exclusion list)")
    caught.add_argument("--dry-run", action="store_true")
    caught.set_defaults(func=cmd_caught_claim)
    sub.add_parser("report").set_defaults(func=cmd_report)
    fhir = sub.add_parser("fhir")
    fhir.add_argument("--member", default="TXM7100001")
    fhir.set_defaults(func=cmd_fhir)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
