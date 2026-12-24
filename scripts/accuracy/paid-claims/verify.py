#!/usr/bin/env python3
"""Checks a set of test files against its own answer key, from the files alone.

  verify.py DIR      DIR as plant.py wrote it (cho/ and key/)

plant.py runs this after every write. It reads only what was written, shares no
planting code, and never talks to CHO. It asks two questions of every claim:
is an unplanted claim really correct, and is a planted one really wrong in the
one way the key says?
"""

from __future__ import annotations

import datetime as dt
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import layout as lay
from cms import cents


def _day(value: str) -> dt.date:
    return dt.date.fromisoformat(value)


def _claims(rows: list[dict]) -> dict[str, dict]:
    claims: dict[str, dict] = {}
    for r in rows:
        c = claims.setdefault(r["Claim unique identifier"], {
            "member": r["Member id"], "start": _day(r["Claim service start date"]), "end": _day(r["Claim service end date"]),
            "received": _day(r["Claim received date"]), "paid_on": _day(r["Claim paid date"]), "status": r["Claim payment status code"],
            "denial": r["Claim payment denial code"], "billing": r["Claim billing provider NPI"],
            "rendering": r["Claim performing provider NPI"], "total": cents(r["Claim payment amount"]), "lines": [], "diagnoses": []})
        if r["Diagnosis code"]:
            c["diagnoses"].append(r["Diagnosis code"])
        if r["Line number"]:
            c["lines"].append((r["Procedure code"], int(r["Number of units"]), cents(r["Line submitted amount"]), cents(r["Line payment amount"])))
    return claims


def _one(folder: Path, ending: str) -> list[dict]:
    files = list(folder.glob(f"*{ending}"))
    if len(files) != 1:
        raise SystemExit(f"Expected one *{ending} in {folder}, found {len(files)}.")
    return lay.read_csv(files[0])


def check(out: Path) -> list[str]:
    drop, key = out / "cho" / "drop", {r["claim_number"]: r for r in lay.read_csv(out / "key" / "answer-key.csv")}
    summary = json.loads((out / "key" / "summary.json").read_text(encoding="utf-8"))
    claims = _claims(_one(drop, "_medical_claims.csv"))
    coverage = {r["Member id"]: _day(r["End date"]) if r["End date"] else dt.date.max for r in _one(drop, "_coverages.csv")}
    rates = {r["Procedure Code"]: cents(r["Non-Facility Fee"]) for r in lay.read_csv(out / "cho" / "setup" / "fee-schedule.csv")}
    providers = {r["npi"] for r in lay.read_csv(out / "cho" / "setup" / "providers.csv")}
    ended_kind = {r["code"]: r["kind"] for r in lay.read_csv(lay.FIXTURES / "ended-codes.csv")}
    ended = set(ended_kind)
    auths = defaultdict(list)
    for a in _one(drop, "_um_authorizations.csv"):
        auths[a["member_id"], a["servicing_provider_npi"], a["procedure_code"]].append((_day(a["approved_from_date"]), _day(a["approved_to_date"])))
    auth_code, as_of = summary["authorization_code"], _day(summary["as_of"])

    problems: list[str] = []

    def say(number: str, what: str) -> None:
        problems.append(f"{number} ({key[number]['error'] or key[number]['group'] if number in key else 'not in the key'}): {what}")

    if set(claims) != set(key):
        problems.append(f"{len(set(claims) ^ set(key))} claims are only in the claim file or only in the key")
        return problems
    planted = Counter(r["error"] for r in key.values() if r["group"] == lay.PLANTED)
    if {k: v for k, v in summary["planted"].items() if v} != dict(planted):
        problems.append("The key and the summary disagree on how many errors were planted")
    if len(set(planted.values())) > 1:
        problems.append(f"Error types have different counts: {dict(planted)}")

    # Every claim, looked at on its own: which rules does it break?
    same_service, visits = defaultdict(list), defaultdict(list)
    for n, c in claims.items():
        for code, units, charge, _ in c["lines"]:
            same_service[c["member"], c["start"], c["end"], code].append((c["received"], n, c["billing"], units, charge))
        if any(line[0] in lay.VISITS for line in c["lines"]):
            visits[c["member"], c["billing"], c["rendering"]].append((c["start"], c["end"], n))

    for n, c in claims.items():
        entry, error = key[n], key[n]["error"]
        codes = [line[0] for line in c["lines"]]
        breaks: set[str] = set()

        prices_wrong = [(code, units, paid) for code, units, _, paid in c["lines"] if paid != rates.get(code, -1) * units]
        if c["denial"]:
            breaks.add("wrongly-denied")
            if c["total"] or not _authorized(auths, c, auth_code) or auth_code not in codes:
                say(n, "denied, but not with an approved authorization on file and nothing paid")
        elif len(prices_wrong) == 1:
            code, units, paid = prices_wrong[0]
            breaks.add("wrong-units" if paid == rates.get(code, 0) * (units + 1) else "price")
        elif prices_wrong:
            say(n, "more than one line has a wrong price")
        if auth_code in codes and not _authorized(auths, c, auth_code):
            breaks.add("no-authorization")
        if c["start"] > coverage[c["member"]]:
            breaks.add("coverage-ended")
        if (c["received"] - c["end"]).days > lay.FILING_LIMIT_DAYS:
            breaks.add("filed-late")
        if ended & (set(codes) | set(c["diagnoses"])):
            breaks.add("invalid-code")
            if c["start"] < lay.SUPPLY_CODES_FROM and any(ended_kind.get(code) == "supply" for code in codes):
                say(n, "has an ended supply code on a day before CHO's first supply code release")
        if len(codes) != len(set(codes)):
            breaks.add("same-line-twice")
        if set(codes) & lay.NEW_PATIENT and any(end < c["start"] and (c["start"] - end).days <= lay.NEW_PATIENT_DAYS
                                                for _, end, other in visits[c["member"], c["billing"], c["rendering"]] if other != n):
            breaks.add("new-patient-visit")
        earlier = [[x for x in same_service[c["member"], c["start"], c["end"], code] if x[1] != n and x[0] < c["received"]] for code in codes]
        if all(any(x[2] == c["billing"] and x[3:] == line[1:3] for x in found) for found, line in zip(earlier, c["lines"])):
            breaks.add("whole-repeat")
        elif all(earlier):
            breaks.add("changed-repeat")
        elif any(earlier):
            breaks.add("partial-repeat")

        if entry["group"] == lay.PLANTED:
            expected = {"old-rate": "price", "paid-too-little": "price"}.get(error, error)
            by_table = {"bundled-codes", "too-many-units", "follow-up-in-surgery-period"}  # need the licensed files
            if breaks != (set() if error in by_table else {expected}):
                say(n, f"breaks {sorted(breaks) or 'no rule'}")
            wrong_by = c["total"] - cents(entry["correct_paid"])
            direction = lay.BY_KEY[error].direction
            if wrong_by == 0 or (direction == lay.OVER and wrong_by < 0) or (direction == lay.UNDER and wrong_by > 0):
                say(n, "the correct payment in the key is not on the side the error should give")
        elif entry["group"] in (lay.CLEAN, lay.SETUP) and breaks:
            say(n, f"should be correct, but breaks {sorted(breaks)}")
        if entry["group"] != lay.PLANTED and cents(entry["correct_paid"]) != c["total"]:
            say(n, "unplanted, but the key gives another payment")
        if cents(entry["core_paid"]) != c["total"] or c["total"] != sum(line[3] for line in c["lines"]):
            say(n, "paid amounts in the claim and the key differ")
        if entry["group"] == lay.PLANTED and error in ("whole-repeat", "changed-repeat", "partial-repeat", "new-patient-visit",
                                                       "follow-up-in-surgery-period"):
            other = claims.get(entry["related_claim_number"])
            if not other or other["member"] != c["member"] or key[entry["related_claim_number"]]["group"] not in (lay.CLEAN, lay.SETUP):
                say(n, "the related claim is missing, someone else's or itself an error")
        if not c["start"] <= c["end"] <= c["received"] <= c["paid_on"] <= as_of:
            say(n, "dates are out of order or in the future")
        if not c["diagnoses"] or not c["lines"] or any(charge <= 0 or units <= 0 for _, units, charge, _ in c["lines"]):
            say(n, "has no diagnosis, no line, or a line with no charge or units")
        if not {c["billing"], c["rendering"]} <= providers or any(int(p) >= 1003000000 for p in (c["billing"], c["rendering"])):
            say(n, "provider number is missing from providers.csv or could be real")

    # Nobody has two errors on one day. A repeat and its original share a day by design.
    days = Counter((claims[n]["member"], claims[n]["start"]) for n, r in key.items() if r["group"] == lay.PLANTED)
    problems += [f"{member} has {count} errors on {day}" for (member, day), count in days.items() if count > 1]
    if len(claims) > lay.MAX_CLAIMS_PER_RUN:
        problems.append(f"{len(claims):,} claims is more than one CHO run takes")
    leaked = [p for p in (out / "cho").rglob("*") if p.is_file() and b"added-" in p.read_bytes()]
    problems += [f"{p.name} gives away which claims were added" for p in leaked]
    return problems


def _authorized(auths: dict, c: dict, code: str) -> bool:
    return any(first <= c["start"] <= last for first, last in auths[c["member"], c["rendering"], code])


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    problems = check(Path(sys.argv[1]))
    print("\n".join(problems) if problems else "Every claim is what its key says it is.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
