"""File layouts and the error list shared by plant.py, verify.py and score.py."""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import sys
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
FIXTURES = HERE / "fixtures"

# The Texas demo's writer already produces the plan files CHO's daily drop reads.
sys.path.insert(0, str(REPO / "scripts" / "demo" / "texas"))
import tx_demo  # noqa: E402

CLAIM_COLUMNS = tx_demo.CLAIM_COLUMNS
MEMBER_COLUMNS = tx_demo.MEMBER_COLUMNS
COVERAGE_COLUMNS = tx_demo.COVERAGE_COLUMNS
AUTH_COLUMNS = tx_demo.AUTH_COLUMNS
write_csv = tx_demo.write_csv

PLAN_ID = "ACCURACY-TEST"
PLAN_CODE = "ACC-PPO"
GROUP_ID = "GRP-ACCURACY"
FILING_LIMIT_DAYS = 365
NEW_PATIENT_DAYS = 3 * 365
MAX_CLAIMS_PER_RUN = 50_000       # Adjudication:Shadow:MaxClaimsPerBackgroundRun
MAX_CLAIMS_PER_RATE_CHANGE = 2_000
# The first supply code release CHO loads (scripts/terminology/cms-code-sets.json). It answers
# "unknown" for an earlier day, never "invalid", so an ended supply code is planted from here on.
SUPPLY_CODES_FROM = dt.date(2026, 1, 1)

NEW_PATIENT = {"99202", "99203", "99204", "99205", "99381", "99382", "99383", "99384", "99385", "99386", "99387"}
ESTABLISHED = {"99211", "99212", "99213", "99214", "99215", "99391", "99392", "99393", "99394", "99395", "99396", "99397"}
VISITS = NEW_PATIENT | ESTABLISHED

OVER, UNDER, EITHER = "core paid more", "core paid less", "either"


@dataclass(frozen=True)
class ErrorType:
    number: int
    key: str
    name: str
    direction: str
    reasons: frozenset[str]        # the reason CHO must give for the claim to count as caught
    holds: frozenset[str]          # the hold that names this problem (see score.named_holds)
    dollars_must_match: bool = False
    needs: tuple[str, ...] = ()    # licensed CMS tables


def _t(number, key, name, direction, reasons, holds=(), dollars=False, needs=()):
    return ErrorType(number, key, name, direction, frozenset(reasons), frozenset(holds), dollars, needs)


# Written before any run. Changing a rule after a run changes the test, so it
# needs a new run and a note on the results page.
ERROR_TYPES = [
    _t(1, "old-rate", "Old rate paid", EITHER, ["Pricing"], ["Pricing"], dollars=True),
    _t(2, "paid-too-little", "Paid too little", UNDER, ["Pricing"], ["Pricing"], dollars=True),
    _t(3, "wrong-units", "Wrong units paid", OVER, ["Pricing"], ["Pricing"], dollars=True),
    _t(4, "whole-repeat", "Whole claim repeated", OVER, ["Duplicate"], ["Duplicate"], dollars=True),
    _t(5, "changed-repeat", "Repeat with a change", OVER, ["Duplicate"], ["Duplicate"]),
    _t(6, "partial-repeat", "Partial repeat", OVER, ["Duplicate"], ["Duplicate"]),
    _t(7, "no-authorization", "No authorization", OVER, ["Authorization"], ["Authorization"]),
    _t(8, "wrongly-denied", "Wrongly denied", UNDER, ["Authorization"], ["Authorization"]),
    _t(9, "coverage-ended", "Coverage ended", OVER, ["Eligibility"], ["Eligibility"]),
    _t(10, "filed-late", "Filed late", OVER, ["TimelyFiling"], ["TimelyFiling"]),
    _t(11, "bundled-codes", "Bundled codes paid separately", OVER, ["Bundling"], ["Bundling"], needs=("pairs",)),
    _t(12, "too-many-units", "Too many units in a day", OVER, ["Bundling"], ["Units"], needs=("units",)),
    _t(13, "invalid-code", "Invalid code", OVER, ["CodeValidity"], ["CodeValidity"]),
    # A doubled line can pass a daily unit limit. That hold points at the doubled units, so it counts.
    _t(14, "same-line-twice", "Same line twice", OVER, ["Duplicate"], ["Duplicate", "Units"]),
    # CHO has no reason of its own for these two. A plan edit that says so would count.
    _t(15, "new-patient-visit", "New-patient visit", OVER, ["PlanEdit"], ["PlanEdit"]),
    _t(16, "follow-up-in-surgery-period", "Follow-up inside surgery period", OVER, ["PlanEdit"], ["PlanEdit"], needs=("global_days",)),
]
BY_KEY = {t.key: t for t in ERROR_TYPES}

CLEAN, SETUP, PLANTED, ALREADY_THERE = "clean", "set-up", "planted", "already there"

KEY_COLUMNS = ["claim_number", "group", "error", "related_claim_number", "core_paid", "correct_paid",
               "detail", "cms_claim_id"]
RATE_KEY_COLUMNS = ["claim_number", "group", "core_paid", "correct_paid_at_new_rate", "expected_difference"]


def read_csv(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def fingerprints(folder: Path) -> dict[str, str]:
    return {str(p.relative_to(folder)): sha256(p) for p in sorted(folder.rglob("*")) if p.is_file()}
