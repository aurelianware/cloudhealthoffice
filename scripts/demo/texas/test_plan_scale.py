"""Tests for the plan-scale synthetic claims (plan_scale.py).

    python3 -m pytest scripts/demo/texas/test_plan_scale.py
"""

import csv
import datetime as dt
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import plan_scale  # noqa: E402
import tx_demo  # noqa: E402

REPO = HERE.parents[2]
START = dt.date(2026, 7, 1)


def _read(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


@pytest.fixture(scope="module")
def drop(tmp_path_factory):
    out = tmp_path_factory.mktemp("plan-scale")
    summary = plan_scale.generate(out, START, months=2, members_count=2_000, seed=7)
    months = {}
    for m in summary["perMonth"]:
        folder = out / m["folder"]
        months[m["folder"]] = {f.name.split("_", 1)[1].rsplit(".", 1)[0]: _read(f) for f in folder.glob("*.csv")}
    return out, summary, months, _read(out / "answer-key.csv")


def test_one_drop_per_month_with_files_the_drop_recognizes(drop):
    out, summary, months, _ = drop
    assert sorted(months) == ["20260731", "20260831"]
    for name, files in months.items():
        assert set(files) == {"members", "coverages", "medical_claims", "um_authorizations"}
        for kind in files:
            assert f"{name}_{kind}.csv" in {p.name for p in (out / name).iterdir()}
    # Nothing outside the month folders is ever dropped: the key is not a drop file.
    assert sorted(p.name for p in out.iterdir() if p.is_file()) == ["answer-key.csv", "summary.json"]


def test_a_default_month_stays_under_the_background_run_limit():
    target = round(25_000 * 1.5)
    worst = target * (1 + plan_scale.RATES["er"] + plan_scale.RATES["duplicate"])
    assert worst < 50_000


def test_volume_follows_members_and_claims_per_member_month(drop):
    _, summary, _, _ = drop
    for m in summary["perMonth"]:
        # 3,000 professional claims, plus ER facility claims and duplicates.
        assert 3_000 <= m["claims"] <= 3_000 * 1.05


def test_generation_is_deterministic(tmp_path, drop):
    _, summary, _, key = drop
    again = plan_scale.generate(tmp_path, START, months=2, members_count=2_000, seed=7)
    assert again == summary
    assert _read(tmp_path / "answer-key.csv") == key


def test_every_identity_is_synthetic(drop):
    _, _, months, _ = drop
    for p in plan_scale.PROVIDERS:
        assert tx_demo.is_valid_npi(p["npi"]) and int(p["npi"]) < 1003000000
        assert p["name"].endswith("(synthetic)")
    assert len({p["npi"] for p in plan_scale.PROVIDERS}) == len(plan_scale.PROVIDERS)
    known = {p["npi"] for p in plan_scale.PROVIDERS}
    for files in months.values():
        assert {r["Claim billing provider NPI"] for r in files["medical_claims"]} <= known


def test_every_answer_key_claim_is_in_the_drop_as_described(drop):
    _, _, months, key = drop
    claims = defaultdict(list)
    for files in months.values():
        for r in files["medical_claims"]:
            claims[r["Claim unique identifier"]].append(r)
    for a in key:
        rows = claims[a["claim_id"]]
        assert rows, a["claim_id"]
        assert float(a["core_paid"]) == pytest.approx(sum(float(r["Line payment amount"]) for r in rows))
        assert float(a["expected_difference"]) == pytest.approx(float(a["schedule_paid"]) - float(a["core_paid"]))
    assert {a["pattern"] for a in key} == set(plan_scale.LABEL)


def test_stale_rates_stay_with_one_therapy_provider(drop):
    _, _, months, key = drop
    stale = {a["claim_id"] for a in key if a["pattern"] == "stale-rate"}
    assert stale
    for files in months.values():
        for r in files["medical_claims"]:
            if r["Procedure code"] != "97110":
                continue
            at_old_rate = float(r["Line allowed amount"]) == pytest.approx(2 * tx_demo.CORE_STALE_RATES["97110"])
            assert at_old_rate == (r["Claim billing provider NPI"] == plan_scale.STALE_RATE_NPI)
            if r["Claim unique identifier"] in stale:
                assert at_old_rate


def test_mri_authorizations_match_the_planted_patterns(drop):
    _, _, months, key = drop
    auths = defaultdict(set)
    for files in months.values():
        for a in files["um_authorizations"]:
            assert a["status"] == "approved" and a["procedure_code"] == "70553"
            auths[a["member_id"]].add((a["approved_from_date"], a["approved_to_date"]))
    by_pattern = defaultdict(set)
    for a in key:
        by_pattern[a["pattern"]].add(a["claim_id"])

    def covered(row):
        day = row["Claim service start date"]
        return any(lo <= day <= hi for lo, hi in auths[row["Member id"]])

    for files in months.values():
        for r in files["medical_claims"]:
            if r["Procedure code"] != "70553":
                continue
            cid = r["Claim unique identifier"]
            if cid in by_pattern["auth-denied"]:
                assert r["Claim payment status code"] == "denied" and r["Claim payment denial code"] == "197"
                assert covered(r)
            elif cid in by_pattern["no-auth"]:
                assert r["Claim payment status code"] == "paid" and not covered(r)
            elif cid not in by_pattern["duplicate"]:
                assert r["Claim payment status code"] == "paid" and covered(r)


def test_duplicates_are_exact_copies_paid_again(drop):
    _, _, months, key = drop
    claims = defaultdict(list)
    for files in months.values():
        for r in files["medical_claims"]:
            claims[r["Claim unique identifier"]].append(r)
    same = ["Member id", "Claim service start date", "Claim billing provider NPI", "Procedure code",
            "Number of units", "Line submitted amount", "Line payment amount"]
    dups = [a for a in key if a["pattern"] == "duplicate"]
    assert dups
    for a in dups:
        original = a["note"].removeprefix("exact copy of ")
        assert [[r[c] for c in same] for r in claims[a["claim_id"]]] == [[r[c] for c in same] for r in claims[original]]


def test_bundled_pairs_are_edits_in_chos_ncci_seed_table():
    seed = (REPO / "src/engines/CloudHealthOffice.NcciEngine/Data/NcciSeedData.cs").read_text()
    pairs = set(re.findall(r'\("(\w{5})",\s*"(\w{5})"', seed))
    assert {("99213", "36415"), ("99214", "36415"), ("97110", "97010")} <= pairs


def test_fee_schedule_prices_every_professional_code_at_the_generator_rate():
    rows = list(csv.reader((plan_scale.FIXTURES / "fee-schedule.csv").read_text().splitlines()[2:]))
    schedule = {r[0]: float(r[3]) for r in rows}
    for code, (_desc, rate, _dx) in plan_scale.SERVICES.items():
        assert schedule[code] == pytest.approx(rate), code


def test_plan_fixture_flags_the_mri_for_prior_authorization():
    plans = json.loads((plan_scale.FIXTURES / "benefit-plans.json").read_text())
    small = json.loads((tx_demo.FIXTURES / "benefit-plans.json").read_text())
    assert [p["planId"] for p in plans] == [p["planId"] for p in small]
    for plan in plans:
        flagged = [b for b in plan["benefits"] if b.get("priorAuthRequired")]
        assert [b["cptCodes"] for b in flagged] == [["70553"]]


def test_categories_use_the_shadow_reports_plain_words():
    source = REPO / "src/services/claims-service/Services/Adjudication/Shadow/ShadowFindingCategory.cs"
    if not source.exists():
        pytest.skip("the shadow report's plain-language categories are not on this branch yet")
    text = source.read_text()
    for label in plan_scale.LABEL.values():
        assert f'"{label}"' in text, label
