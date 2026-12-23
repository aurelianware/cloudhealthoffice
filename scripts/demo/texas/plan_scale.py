#!/usr/bin/env python3
"""Plan-scale synthetic claims for the claims second-look demo (synthetic data only).

The Texas demo's daily drop (tx_demo.py generate) is 120 members and a month of
claims: enough to show the method, too small to show what a second look is
worth to a plan. This writes the same kind of drop at plan size, one folder
per month, with known errors planted in the core's answers, and an answer key
that lists every planted claim so a run's findings can be checked against it.

  plan_scale.py generate [--out DIR] [--members 25000] [--months 6]
                         [--start 2026-07] [--claims-pmpm 1.5] [--seed 48]

Writes DIR/YYYYMMDD/ (one drop per month: members, coverages, medical claims,
UM authorizations), DIR/answer-key.csv and DIR/summary.json. Load each month
in order with `demo.sh drop DIR/YYYYMMDD` after `tx_demo.py setup --plan-scale`
(see README.md, "Plan-scale run").

What is planted, and what CHO shows for it:

  stale-rate        One therapy provider's 97110 lines paid at last year's rate
                    (the small demo's pattern, kept to the same provider).
                    Shadow: allowed differs, "Paid above the contract or fee
                    schedule".
  amendment         One imaging center's MRIs (70553) paid at a rate the plan's
                    loaded schedule no longer has. Same category.
  duplicate         An exact copy of a paid claim, sent again and paid again.
                    Shadow: CHO denies CARC 18, "Paid twice for the same service".
  no-auth           MRIs paid with no approved authorization on file. With
                    plan-flagged prior authorization on, CHO denies CARC 197,
                    "Paid without the authorization the plan's policy requires".
  auth-denied       MRIs the core denied for authorization (CARC 197) though an
                    approved authorization is in the UM file. CHO would pay:
                    "Denied for authorization, but an approved one was on file"
                    and a wrongful-denial lead in denial verification.
  bundling          Venipuncture (36415) paid beside an office visit, and hot or
                    cold packs (97010) beside therapeutic exercise: NCCI pairs in
                    CHO's seed table. In the default NCCI mode CHO holds these
                    for review, so they show as claims CHO could not decide, not
                    as dollars (see README.md).

Not planted, because shadow adjudication can't show them from a drop yet:
benefit limits (a shadow run carries deductible and out-of-pocket history from
earlier core claims, not visit counts) and another insurer paying first (the
drop has no other-coverage or TPL file).

The ER facility claims the small demo sends are kept: no facility contract is
loaded, so CHO lists them under "what to load next".

Every name, ID, NPI and amount is invented. NPIs sit below 1003000000, where
NPPES started issuing numbers. Nothing here comes from a real plan, and the
counts and dollars a run finds are not a forecast for any plan.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import random
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import tx_demo  # noqa: E402  (columns, members, claim rows, synthetic NPIs)

FIXTURES = HERE / "fixtures" / "plan-scale"

# A wider network than the small demo's six providers: the shadow report's
# "billing providers" table should look like a plan's, not one clinic's.
EXTRA_PROVIDERS = (
    [{"key": f"pcp{i:02d}", "npi": tx_demo.synthetic_npi(4000 + i),
      "name": f"{name} (synthetic)", "taxonomy": tax, "specialty": spec, "kind": "primary"}
     for i, (name, tax, spec) in enumerate([
         ("Bluebonnet Pediatrics", "208000000X", "Pediatrics"),
         ("Pecan Grove Family Practice", "207Q00000X", "Family Medicine"),
         ("Lakewood Community Clinic FQHC", "261QF0400X", "FQHC"),
         ("Oak Cliff Children's Clinic", "208000000X", "Pediatrics"),
         ("White Rock Family Medicine", "207Q00000X", "Family Medicine"),
         ("Mockingbird Pediatric Associates", "208000000X", "Pediatrics"),
         ("Trinity River Health Center FQHC", "261QF0400X", "FQHC"),
         ("Kessler Park Family Care", "207Q00000X", "Family Medicine"),
         ("Bachman Lake Pediatrics", "208000000X", "Pediatrics"),
         ("Redbird Family Health", "207Q00000X", "Family Medicine"),
         ("Pleasant Grove Clinic FQHC", "261QF0400X", "FQHC"),
         ("Lake Highlands Pediatrics", "208000000X", "Pediatrics"),
         ("Duncanville Family Medicine", "207Q00000X", "Family Medicine"),
         ("DeSoto Children's Health", "208000000X", "Pediatrics"),
         ("Seagoville Community Health FQHC", "261QF0400X", "FQHC"),
         ("Richardson Family Practice", "207Q00000X", "Family Medicine"),
     ], start=1)]
    + [{"key": f"therapy{i}", "npi": tx_demo.synthetic_npi(4100 + i), "name": f"{name} (synthetic)",
        "taxonomy": "225100000X", "specialty": "Physical Therapy", "kind": "therapy"}
       for i, name in enumerate(["Cypress Pediatric Therapy", "Sunflower Rehab Services",
                                 "Mesquite Kids Therapy"], start=1)]
    + [{"key": f"imaging{i}", "npi": tx_demo.synthetic_npi(4200 + i), "name": f"{name} (synthetic)",
        "taxonomy": "261QR0200X", "specialty": "Radiology", "kind": "imaging"}
       for i, name in enumerate(["Brazos Imaging Center", "Elm Street Radiology"], start=1)]
)
PROVIDERS = tx_demo.PROVIDERS + EXTRA_PROVIDERS

# The stale-rate pattern stays with the small demo's therapy provider: one
# provider, one code still paid at last year's rate.
STALE_RATE_NPI = next(p["npi"] for p in tx_demo.PROVIDERS if p["kind"] == "therapy")

# The amendment pattern: this center's MRIs are paid at the old contract rate.
AMENDMENT_NPI = EXTRA_PROVIDERS[-2]["npi"]
AMENDMENT_RATE = {"70553": 385.00}

# code -> (description, schedule rate, diagnosis). The schedule rates match
# fixtures/plan-scale/fee-schedule.csv (checked by the tests).
SERVICES = {code: (desc, rate, dx) for code, desc, rate, _f, _k, dx in tx_demo.SERVICES}
SERVICES.update({
    "99215": ("Office visit, established patient, high", 112.70, ("E11.9", "Type 2 diabetes mellitus without complications")),
    "36415": ("Collection of venous blood by venipuncture", 3.00, ("Z13.1", "Encounter for screening for diabetes mellitus")),
    "97010": ("Hot or cold packs therapy", 4.10, ("M25.561", "Pain in right knee")),
    "92507": ("Speech, language or voice treatment", 58.20, ("F80.2", "Mixed receptive-expressive language disorder")),
    "70553": ("MRI brain without and with contrast", 312.40, ("G40.909", "Epilepsy, unspecified")),
})

# Rates of each planted pattern, per eligible claim. Chosen by hand to give a
# plausible mix; none comes from a real plan or a published benchmark.
RATES = {
    "duplicate": 0.003,       # of professional claims, sent and paid a second time
    "bundle_visit": 0.05,     # of 99213/99214 visits that also bill 36415
    "bundle_therapy": 0.06,   # of 97110 visits that also bill 97010
    "mri_no_auth": 0.06,      # of MRIs paid with no approved authorization
    "mri_auth_denied": 0.06,  # of MRIs denied for authorization although one was approved
    "er": 0.02,               # of claims that come with an ER facility claim
}

ANSWER_COLUMNS = ["claim_id", "month", "pattern", "category", "core_paid", "schedule_paid",
                  "expected_difference", "shows_as", "note"]

LABEL = {
    "stale-rate": "Paid above the contract or fee schedule",
    "amendment": "Paid above the contract or fee schedule",
    "duplicate": "Paid twice for the same service",
    "no-auth": "Paid without the authorization the plan's policy requires",
    "auth-denied": "Denied for authorization, but an approved one was on file",
    "bundling": "Lines that should have been bundled",
}


def month_starts(start: dt.date, months: int) -> list[dt.date]:
    out, y, m = [], start.year, start.month
    for _ in range(months):
        out.append(dt.date(y, m, 1))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _month_end(first: dt.date) -> dt.date:
    nxt = month_starts(first, 2)[1]
    return nxt - dt.timedelta(days=1)


def _weekdays(first: dt.date) -> list[dt.date]:
    end = _month_end(first)
    return [first + dt.timedelta(days=i) for i in range((end - first).days + 1)
            if (first + dt.timedelta(days=i)).weekday() < 5]


def _line(code: str, units: int = 1, paid_rate: float | None = None, denied: bool = False) -> dict:
    desc, rate, dx = SERVICES[code]
    allowed = 0.0 if denied else round((paid_rate if paid_rate is not None else rate) * units, 2)
    billed = round(rate * units * 1.65, 2)
    return {"code": code, "desc": desc, "units": units, "billed": billed, "allowed": allowed,
            "paid": allowed, "member": 0.0, "pos": "11", "dx": dx}


def _auth_row(number: str, member_id: str, npi: str, name: str, service: dt.date) -> dict:
    row = {k: "" for k in tx_demo.AUTH_COLUMNS}
    received = service - dt.timedelta(days=12)
    row.update({
        "authorization_number": number, "member_id": member_id, "status": "approved",
        "received_date": received.isoformat(), "decision_date": (received + dt.timedelta(days=2)).isoformat(),
        "requesting_provider_npi": npi, "requesting_provider_name": name, "servicing_provider_npi": npi,
        "request_type": "prior", "service_type_code": "4", "level_of_service": "standard",
        "line_of_business": "Medicaid", "requested_from_date": (service - dt.timedelta(days=5)).isoformat(),
        "requested_to_date": (service + dt.timedelta(days=55)).isoformat(),
        "approved_from_date": (service - dt.timedelta(days=5)).isoformat(),
        "approved_to_date": (service + dt.timedelta(days=55)).isoformat(),
        "diagnosis_codes": SERVICES["70553"][2][0], "line_number": "1", "procedure_code": "70553",
        "requested_units": "1", "approved_units": "1", "unit_type": "UN", "place_of_service": "11",
        "line_status": "approved",
    })
    return row


def build_month(rng: random.Random, members: list[dict], first: dt.date, target: int, seq_start: int):
    """One month's paid claims, UM authorizations and answer-key rows."""
    by_kind = defaultdict(list)
    for p in PROVIDERS:
        by_kind[p["kind"]].append(p)
    hospital = by_kind["hospital"][0]
    days = _weekdays(first)
    month = first.strftime("%Y-%m")
    rows, auths, answers, paid_claims = [], [], [], []
    seq = seq_start

    def emit(claim: dict, lines: list[dict]) -> None:
        rows.extend(tx_demo._claim_rows(claim, lines))

    def answer(claim_id, pattern, core_paid, schedule_paid, shows_as, note=""):
        answers.append({"claim_id": claim_id, "month": month, "pattern": pattern, "category": LABEL[pattern],
                        "core_paid": f"{core_paid:.2f}", "schedule_paid": f"{schedule_paid:.2f}",
                        "expected_difference": f"{schedule_paid - core_paid:.2f}", "shows_as": shows_as,
                        "note": note})

    for _ in range(target):
        seq += 1
        member = members[rng.randrange(len(members))]
        mid = member["Member id"]
        paid = days[rng.randrange(len(days))]
        service = paid - dt.timedelta(days=rng.randint(6, 20))
        received = service + dt.timedelta(days=rng.randint(1, 4))
        claim_id = f"PSC-{paid:%y%m%d}-{seq:06d}"
        roll = rng.random()
        status, denial, pattern = "paid", "", None

        if roll < 0.14:
            provider = rng.choice(by_kind["therapy"])
            if rng.random() < 0.25:
                lines = [_line("92507")]
            else:
                stale = provider["npi"] == STALE_RATE_NPI
                lines = [_line("97110", 2, paid_rate=tx_demo.CORE_STALE_RATES["97110"] if stale else None)]
                pattern = "stale-rate" if stale else None
                if rng.random() < RATES["bundle_therapy"]:
                    lines.append(_line("97010"))
        elif roll < 0.21:
            provider = rng.choice(by_kind["imaging"])
            lines = [_line("71046")]
        elif roll < 0.225:
            provider = rng.choice(by_kind["imaging"])
            rate = AMENDMENT_RATE["70553"] if provider["npi"] == AMENDMENT_NPI else None
            mri = rng.random()
            if mri < RATES["mri_auth_denied"]:
                lines = [_line("70553", denied=True)]
                status, denial, pattern = "denied", "197", "auth-denied"
                auths.append(_auth_row(f"PSA-{seq:06d}", mid, provider["npi"], provider["name"], service))
            elif mri < RATES["mri_auth_denied"] + RATES["mri_no_auth"]:
                lines = [_line("70553", paid_rate=rate)]
                pattern = "no-auth"
            else:
                lines = [_line("70553", paid_rate=rate)]
                auths.append(_auth_row(f"PSA-{seq:06d}", mid, provider["npi"], provider["name"], service))
                pattern = "amendment" if rate else None
        else:
            provider = rng.choice(by_kind["primary"])
            first_code = rng.choices(["99213", "99214", "99215", "99392", "99393"], [40, 30, 6, 12, 12])[0]
            lines = [_line(first_code)]
            if first_code == "99213" and rng.random() < 0.3:
                lines.append(_line("87880"))
            if first_code in ("99392", "99393"):
                lines.append(_line("90460"))
            if first_code in ("99213", "99214") and rng.random() < RATES["bundle_visit"]:
                lines.append(_line("36415"))

        claim = {"id": claim_id, "member": mid, "type": "professional-nonclinician", "from": service,
                 "to": service, "received": received, "paid": paid, "status": status, "denial": denial,
                 "billing": provider["npi"], "rendering": provider["npi"]}
        emit(claim, lines)
        core_paid = sum(l["paid"] for l in lines)
        if status == "paid":
            paid_claims.append((claim, lines))

        bundled = next((l for l in lines if l["code"] in ("36415", "97010")), None)
        if pattern == "stale-rate":
            schedule = core_paid - 2 * (tx_demo.CORE_STALE_RATES["97110"] - SERVICES["97110"][1])
            answer(claim_id, pattern, core_paid, schedule, "dollars")
        elif pattern == "amendment":
            answer(claim_id, pattern, core_paid, SERVICES["70553"][1], "dollars",
                   "amendment rate not in the loaded schedule")
        elif pattern == "no-auth":
            answer(claim_id, pattern, core_paid, 0.0, "dollars, with plan-flagged prior authorization on",
                   "no approved authorization in the UM file" + ("; also at the old rate" if rate else ""))
        elif pattern == "auth-denied":
            answer(claim_id, pattern, 0.0, SERVICES["70553"][1], "dollars and a wrongful-denial lead",
                   f"approved authorization PSA-{seq:06d} in the UM file")
        if bundled is not None:
            answers.append({"claim_id": claim_id, "month": month, "pattern": "bundling", "category": LABEL["bundling"],
                            "core_paid": f"{core_paid:.2f}", "schedule_paid": f"{core_paid - bundled['paid']:.2f}",
                            "expected_difference": f"{-bundled['paid']:.2f}",
                            "shows_as": "held for review in the default NCCI mode",
                            "note": f"{bundled['code']} paid beside {lines[0]['code']}"})

        if rng.random() < RATES["er"]:
            seq += 1
            er_lines = [
                {"code": "99283", "desc": "Emergency department visit, moderate", "units": 1, "billed": 1840.00,
                 "allowed": 412.35, "paid": 412.35, "member": 0.0, "revenue": "0450",
                 "dx": ("R10.9", "Unspecified abdominal pain")},
            ]
            emit({"id": f"PSF-{paid:%y%m%d}-{seq:06d}", "member": mid, "type": "outpatient-facility",
                  "from": service, "to": service, "received": received, "paid": paid, "status": "paid",
                  "billing": hospital["npi"], "rendering": hospital["npi"]}, er_lines)

    # Duplicates: an exact copy of an earlier paid claim this month, under a
    # new claim number, paid again a few days later.
    for original, lines in rng.sample(paid_claims, k=int(len(paid_claims) * RATES["duplicate"])):
        seq += 1
        repaid = min(original["paid"] + dt.timedelta(days=rng.randint(7, 21)), _month_end(first))
        copy = dict(original, id=f"PSC-{repaid:%y%m%d}-{seq:06d}", received=original["received"] + dt.timedelta(days=5),
                    paid=repaid)
        emit(copy, lines)
        core_paid = sum(l["paid"] for l in lines)
        answer(copy["id"], "duplicate", core_paid, 0.0, "dollars", f"exact copy of {original['id']}")

    return rows, auths, answers, seq


def generate(out: Path, start: dt.date, months: int = 6, members_count: int = 25_000,
             claims_pmpm: float = 1.5, seed: int = 48) -> dict:
    """Every month's drop, the answer key and a summary. Deterministic for a seed."""
    members, coverages = tx_demo.build_members(random.Random(seed), members_count, start)
    out.mkdir(parents=True, exist_ok=True)
    answers, seq, per_month = [], 0, []
    for first in month_starts(start, months):
        rng = random.Random(f"{seed}-plan-scale-{first.isoformat()}")
        rows, auths, month_answers, seq = build_month(
            rng, members, first, round(members_count * claims_pmpm), seq)
        stamp = _month_end(first).strftime("%Y%m%d")
        folder = out / stamp
        folder.mkdir(parents=True, exist_ok=True)
        tx_demo.write_csv(folder / f"{stamp}_members.csv", tx_demo.MEMBER_COLUMNS, members)
        tx_demo.write_csv(folder / f"{stamp}_coverages.csv", tx_demo.COVERAGE_COLUMNS, coverages)
        tx_demo.write_csv(folder / f"{stamp}_medical_claims.csv", tx_demo.CLAIM_COLUMNS, rows)
        tx_demo.write_csv(folder / f"{stamp}_um_authorizations.csv", tx_demo.AUTH_COLUMNS, auths)
        claims = len({r["Claim unique identifier"] for r in rows})
        paid = sum(float(r["Line payment amount"]) for r in rows)
        per_month.append({"folder": stamp, "claims": claims, "lines": len(rows),
                          "corePaid": round(paid, 2), "authorizations": len(auths)})
        answers += month_answers

    with (out / "answer-key.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=ANSWER_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(answers)

    by_pattern = defaultdict(lambda: {"claims": 0, "difference": 0.0})
    for a in answers:
        by_pattern[a["pattern"]]["claims"] += 1
        by_pattern[a["pattern"]]["difference"] += float(a["expected_difference"])
    summary = {
        "label": "Illustrative. Synthetic plan, synthetic claims.",
        "members": members_count, "months": months, "start": start.isoformat(),
        "claims": sum(m["claims"] for m in per_month),
        "corePaid": round(sum(m["corePaid"] for m in per_month), 2),
        "perMonth": per_month,
        "planted": {k: {"claims": v["claims"], "difference": round(v["difference"], 2)}
                    for k, v in sorted(by_pattern.items())},
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def cmd_generate(args) -> int:
    start = dt.date.fromisoformat(f"{args.start}-01")
    summary = generate(Path(args.out), start, args.months, args.members, args.claims_pmpm, args.seed)
    print(f"Wrote {summary['months']} monthly drops for {summary['members']:,} synthetic members to {args.out}:")
    for m in summary["perMonth"]:
        print(f"  {m['folder']}  {m['claims']:,} claims  ${m['corePaid']:,.2f} paid  {m['authorizations']:,} authorizations")
    print(f"  {summary['claims']:,} claims, ${summary['corePaid']:,.2f} paid by the core")
    print("Planted (answer-key.csv), expected difference:")
    for pattern, v in summary["planted"].items():
        print(f"  {pattern:12s} {v['claims']:6,} claims  ${v['difference']:,.2f}")
    print("Load the months in order: demo.sh drop <folder>. Every figure is synthetic.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("generate")
    gen.add_argument("--out", default="./plan-scale-drop")
    gen.add_argument("--members", type=int, default=25_000)
    gen.add_argument("--months", type=int, default=6)
    gen.add_argument("--start", default="2026-07", help="first month, YYYY-MM")
    gen.add_argument("--claims-pmpm", type=float, default=1.5, help="claims per member per month")
    gen.add_argument("--seed", type=int, default=48)
    gen.set_defaults(func=cmd_generate)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
