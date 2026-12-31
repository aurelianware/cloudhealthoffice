#!/usr/bin/env python3
"""Scores one CHO paid-claims run against the answer key.

  score.py DIR --run run.json --results discrepancies.csv --out NEW_DIR
           [--rate-change claims.csv]

  DIR            as plant.py wrote it (key/ and fingerprints.json)
  run.json       GET /api/v1/claims/shadow-adjudication/runs/{runId}
  discrepancies  GET .../runs/{runId}/discrepancies.csv?includeUndecided=true
  claims.csv     GET /api/v1/claims/retro-rate/impact-runs/{runId}/claims.csv

Writes results.json, results.md and per-claim.csv. It publishes nothing.

How a planted error is counted (the rules are in layout.py, set before any run):

  caught          CHO lists the claim as a payment difference, in the right
                  direction and for the right reason. For error types 1 to 4
                  the amount must also match the key to the cent.
  wrong amount    right claim, direction and reason, another amount
  wrong reason    CHO lists the claim, but for something else
  held            CHO sets the claim aside and names the right problem. For an
                  invalid code, a note naming the code counts as held.
  missed          CHO agrees with the payment, or holds it for something else

Only "caught" is ever called caught. An unplanted claim CHO lists is a wrong
flag; one it can't decide is "correct but held". Claims that already looked
odd in CMS's file are counted on their own.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path

import layout as lay
from cms import cents, money

LISTED = {"OutcomeMismatch", "DenialCodeMismatch", "AllowedVariance", "PaidVariance", "MemberLiabilityVariance"}
CAUGHT, WRONG_AMOUNT, WRONG_REASON, HELD, MISSED = "caught", "wrong amount", "wrong reason", "held", "missed"
RESULTS = [CAUGHT, WRONG_AMOUNT, WRONG_REASON, HELD, MISSED]

# The same two tables as ShadowFindingCategory.cs; a test compares them with it.
BY_DENIAL_CODE = {"18": "Duplicate", "236": "Bundling", "97": "Bundling", "22": "OtherPayer", "119": "BenefitLimit",
                  "27": "Eligibility", "31": "Eligibility", "29": "TimelyFiling", "242": "Network", "B7": "Network",
                  "146": "CodeValidity", "181": "CodeValidity", "96": "NotCovered", **{c: "Authorization" for c in ("15", "39", "62", "197", "198")}}
BY_STAGE = {"Pricing": "Pricing", "DuplicateClaim": "Duplicate", "NcciEdits": "Bundling", "CoordinationOfBenefits": "OtherPayer",
            "ThirdPartyLiability": "OtherPayer", "TimelyFiling": "TimelyFiling", "NetworkCredentialing": "Network",
            "ProviderIntegrity": "Network", "CodeValidity": "CodeValidity", "PlanEdits": "PlanEdit", "BenefitCalculation": "Benefits"}


def read_results(path: Path) -> dict[str, dict]:
    """CHO's CSV, one entry per claim. Several differing lines of a claim are added up."""
    claims: dict[str, dict] = {}
    for r in lay.read_csv(path):
        c = claims.setdefault(r["ClaimNumber"], {
            "kind": r["Kind"], "difference": 0, "core_denial": "", "cho_denial": "", "pend": r["ChoPendCode"],
            "stages": [f.split(":")[0].strip() for f in r["ChoFindings"].split(" | ") if f.strip()],
            "code_note": r["CodesNotValidOnDateOfService"], "authorization": ""})
        c["difference"] += cents(r["PaidVariance"])
        c["core_denial"] = c["core_denial"] or r["CoreDenialCode"]
        c["cho_denial"] = c["cho_denial"] or r["ChoDenialCode"]
        c["authorization"] = c["authorization"] or r["AuthorizationFinding"]
    return claims


def reason(c: dict) -> str:
    """The plain-language category CHO's own report would put a listed claim in."""
    if c["authorization"]:
        return "Authorization"
    code = c["cho_denial"] if c["difference"] < 0 else c["core_denial"]
    if code in BY_DENIAL_CODE:
        return BY_DENIAL_CODE[code]
    stages = [s for s in c["stages"] if not (c["pend"] == "PROVIDERSCREEN" and s == "ProviderIntegrity")]
    if stages:
        return BY_STAGE.get(stages[0], "Other")
    return {"AllowedVariance": "Pricing", "PaidVariance": "Benefits", "MemberLiabilityVariance": "Benefits"}.get(c["kind"], "Other")


def named_holds(c: dict) -> set[str]:
    """The problems CHO named when it set a claim aside."""
    named = {BY_STAGE[s] for s in c["stages"] if s in BY_STAGE and s != "NcciEdits"}
    if c["pend"] == "DUPLICATE":
        named.add("Duplicate")
    if c["pend"] == "MUE":
        named.add("Units")
    elif c["pend"] == "NCCI":
        named.add("Bundling")
    elif "NcciEdits" in c["stages"]:
        named |= {"Bundling", "Units"}      # held for something else first, so the CSV doesn't say which edit
    if c["code_note"]:
        named.add("CodeValidity")
    return named


def judge(error: lay.ErrorType, expected: int, c: dict | None) -> str:
    """How CHO did on one planted error. `expected` is the correct payment minus what the core paid."""
    if c is None:
        return MISSED
    if c["kind"] in LISTED and c["difference"]:
        if (c["difference"] < 0) == (expected < 0) and reason(c) in error.reasons:
            return CAUGHT if not error.dollars_must_match or c["difference"] == expected else WRONG_AMOUNT
        return WRONG_REASON
    if (c["kind"] == "ChoUndecided" or c["code_note"]) and named_holds(c) & error.holds:
        return HELD
    return WRONG_REASON if c["kind"] in LISTED else MISSED


def likely_range(hits: int, total: int) -> tuple[float, float]:
    """95% Wilson score interval, as percentages."""
    if not total:
        return 0.0, 0.0
    z, p = 1.959964, hits / total
    middle = (p + z * z / (2 * total)) / (1 + z * z / total)
    half = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / (1 + z * z / total)
    return round(100 * max(0.0, middle - half), 1), round(100 * min(1.0, middle + half), 1)


def share(hits: int, total: int) -> dict:
    low, high = likely_range(hits, total)
    return {"count": hits, "of": total, "percent": round(100 * hits / total, 1) if total else None, "low": low, "high": high}


def check_run(run: dict, results: dict[str, dict], key: dict[str, dict]) -> None:
    """Refuses a run that didn't cover every claim: a claim CHO never looked at must not read as "agreed"."""
    problems = []
    if run.get("status") != "Completed":
        problems.append(f"the run is {run.get('status')}, not Completed")
    if run.get("claimsRequested") != len(key) or run.get("claimsCompared") != len(key):
        problems.append(f"the run has {run.get('claimsRequested')} claims and compared {run.get('claimsCompared')}, the key has {len(key)}")
    for name in ("failed", "skipped"):
        if run.get(name):
            problems.append(f"{len(run[name])} claims {name}")
    counts = run.get("countsByKind") or {}
    if counts.get("NotComparable"):
        problems.append(f"{counts['NotComparable']} claims were not comparable")
    listed = Counter(c["kind"] for c in results.values())
    for kind in LISTED | {"ChoUndecided"}:
        if counts.get(kind, 0) != listed[kind]:
            problems.append(f"the run counts {counts.get(kind, 0)} {kind} claims, the CSV has {listed[kind]}. Was includeUndecided=true set?")
    unknown = set(results) - set(key)
    if unknown:
        problems.append(f"{len(unknown)} claims in the CSV are not in the key")
    if problems:
        raise SystemExit("This run can't be scored:\n  " + "\n  ".join(problems))


def score(folder: Path, run: dict, results: dict[str, dict]) -> tuple[dict, list[dict]]:
    prints = json.loads((folder / "fingerprints.json").read_text(encoding="utf-8"))
    if prints["key"] != lay.fingerprints(folder / "key"):
        raise SystemExit("The answer key is not the one fingerprinted when the files were made. Nothing was scored.")
    key = {r["claim_number"]: r for r in lay.read_csv(folder / "key" / "answer-key.csv")}
    summary = json.loads((folder / "key" / "summary.json").read_text(encoding="utf-8"))
    check_run(run, results, key)

    rows, tally = [], defaultdict(Counter)
    holds, wrong_flags = Counter(), Counter()
    for number, entry in key.items():
        c = results.get(number)
        expected = cents(entry["correct_paid"]) - cents(entry["core_paid"])
        if entry["group"] == lay.PLANTED:
            result = judge(lay.BY_KEY[entry["error"]], expected, c)
            tally[entry["error"]][result] += 1
        else:
            result = ("agreed" if c is None else "listed" if c["kind"] in LISTED else "held" if c["kind"] == "ChoUndecided" else "noted")
            group = lay.ALREADY_THERE if entry["group"] == lay.ALREADY_THERE else lay.CLEAN
            tally[group][result] += 1
            if group == lay.CLEAN and result == "listed":
                wrong_flags[reason(c)] += 1
            if group == lay.CLEAN and result == "held":
                holds[c["pend"] or "no reason given"] += 1
        rows.append({
            "claim_number": number, "group": entry["group"], "error": entry["error"], "result": result,
            "expected_difference": money(expected), "cho_difference": money(c["difference"]) if c and c["kind"] in LISTED else "",
            "cho_kind": c["kind"] if c else "Match", "cho_reason": reason(c) if c and c["kind"] in LISTED else "",
            "cho_hold": c["pend"] if c and c["kind"] == "ChoUndecided" else "", "detail": entry["detail"]})

    errors = []
    for t in lay.ERROR_TYPES:
        total = sum(tally[t.key].values())
        if total:
            errors.append({"number": t.number, "key": t.key, "name": t.name, "planted": total,
                           "caught": share(tally[t.key][CAUGHT], total), "held": share(tally[t.key][HELD], total),
                           **{name.replace(" ", "_"): tally[t.key][name] for name in (WRONG_AMOUNT, WRONG_REASON, MISSED)}})
    clean = tally[lay.CLEAN]
    return {
        "official": summary["official"], "seed": summary["seed"], "claims": len(key), "run_id": run.get("id"),
        "run_completed": run.get("completedAtUtc"), "key_fingerprint": prints["key"]["answer-key.csv"],
        "synthetic": "Synthetic claims with errors planted by the people who make CHO. No dollar figure or catch rate here predicts a real plan's.",
        "left_out": summary["left_out"], "errors": errors,
        "unplanted": {"claims": sum(clean.values()), "wrongly_flagged": share(clean["listed"], sum(clean.values())),
                      "wrong_flags_by_reason": dict(wrong_flags.most_common()), "correct_but_held": share(clean["held"], sum(clean.values())),
                      "holds_by_reason": dict(holds.most_common()), "noted": clean["noted"]},
        "already_there": {"claims": sum(tally[lay.ALREADY_THERE].values()), **{k: tally[lay.ALREADY_THERE][k] for k in ("agreed", "listed", "held", "noted")}},
    }, rows


def score_rate_change(folder: Path, path: Path) -> dict:
    """Part two: did CHO list exactly the claims with the changed code, to the cent?"""
    key = {r["claim_number"]: r for r in lay.read_csv(folder / "key" / "rate-change-key.csv")}
    listed = {r["claim_number"]: r for r in lay.read_csv(path)}
    scored = {n: r for n, r in key.items() if r["expected_difference"]}
    result = Counter()
    for number, entry in scored.items():
        row = listed.get(number)
        if row is None:
            result["not listed"] += 1
        elif row["pend_code"]:
            result["held"] += 1
        elif cents(row["net_paid_delta"]) == cents(entry["expected_difference"]):
            result["right to the cent"] += 1
        else:
            result["unchanged" if not cents(row["net_paid_delta"]) else "wrong amount"] += 1
    return {"claims": len(scored), "right_to_the_cent": share(result["right to the cent"], len(scored)),
            **{k.replace(" ", "_"): result[k] for k in ("held", "unchanged", "wrong amount", "not listed")},
            "listed_without_the_code": len(set(listed) - set(key)), "not_scored_because_planted_or_odd": len(key) - len(scored)}


def as_markdown(r: dict) -> str:
    def pct(s):
        return f"{s['count']} of {s['of']}, {s['percent']:g}% (likely {s['low']:g}% to {s['high']:g}%)" if s["of"] else "none"

    out = [f"# {'First scored result' if r['official'] else 'Rehearsal, not a result'}", "", r["synthetic"], "",
           f"Run {r['run_id']}, {r['claims']:,} claims, seed {r['seed']}.", "",
           "| # | Error | Planted | Caught | Held | Wrong amount | Wrong reason | Missed |", "|---|---|---|---|---|---|---|---|"]
    out += [f"| {e['number']} | {e['name']} | {e['planted']} | {pct(e['caught'])} | {e['held']['count']} | {e['wrong_amount']} | {e['wrong_reason']} | {e['missed']} |"
            for e in r["errors"]]
    u = r["unplanted"]
    out += ["", f"Correct claims wrongly flagged: {pct(u['wrongly_flagged'])}.", f"Correct claims held: {pct(u['correct_but_held'])}.",
            f"Claims that already looked odd in CMS's file, counted apart: {r['already_there']['claims']}."]
    if r["left_out"]:
        out += ["", f"Left out of this run: {', '.join(lay.BY_KEY[k].name for k in r['left_out'])}."]
    if r.get("rate_change"):
        out += ["", f"Rate change: {pct(r['rate_change']['right_to_the_cent'])} right to the cent, "
                    f"{r['rate_change']['listed_without_the_code']} listed that don't have the code."]
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder")
    parser.add_argument("--run", required=True)
    parser.add_argument("--results", required=True)
    parser.add_argument("--rate-change")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    folder, out = Path(args.folder), Path(args.out)
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} is not empty. A score is never written over another one.")
    run = json.loads(Path(args.run).read_text(encoding="utf-8"))
    result, rows = score(folder, run.get("run", run), read_results(Path(args.results)))
    if args.rate_change:
        result["rate_change"] = score_rate_change(folder, Path(args.rate_change))
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    (out / "results.md").write_text(as_markdown(result), encoding="utf-8")
    with (out / "per-claim.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(as_markdown(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
