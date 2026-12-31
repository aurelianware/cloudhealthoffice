"""Tests for the paid-claims accuracy scripts, on made-up files. Nothing here runs CHO.

    python3 -m pytest scripts/accuracy/paid-claims
"""

import csv
import json
import re
import shutil
import sys
from collections import Counter
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import cms  # noqa: E402
import layout as lay  # noqa: E402
import make_test_files  # noqa: E402
import plant  # noqa: E402
import score  # noqa: E402
import verify  # noqa: E402

CLAIMS_SERVICE = lay.REPO / "src/services/claims-service"
SHADOW = CLAIMS_SERVICE / "Services/Adjudication/Shadow"
PER_TYPE = 20


@pytest.fixture(scope="module")
def source(tmp_path_factory):
    folder = tmp_path_factory.mktemp("cms")
    make_test_files.write(folder, 3_600)
    return folder


def rehearse(source, out, *more, seed=7):
    tables = ["--pairs", str(source / "pairs.txt"), "--units", str(source / "units.csv"), "--follow-up-days", str(source / "follow-up-days.csv")]
    return plant.main(["plant", "--cms", str(source), "--out", str(out), "--rehearsal", "--seed", str(seed),
                       "--claims", "2500", "--per-type", str(PER_TYPE), *(more or tables)])


@pytest.fixture(scope="module")
def files(source, tmp_path_factory):
    out = tmp_path_factory.mktemp("run") / "files"
    assert rehearse(source, out) == 0
    return out


@pytest.fixture(scope="module")
def key(files):
    return {r["claim_number"]: r for r in lay.read_csv(files / "key" / "answer-key.csv")}


# ── planting ─────────────────────────────────────────────────────────────────


def test_every_type_is_planted_the_same_number_of_times(key):
    planted = Counter(r["error"] for r in key.values() if r["group"] == lay.PLANTED)
    assert planted == {t.key: PER_TYPE for t in lay.ERROR_TYPES}
    assert len(lay.ERROR_TYPES) == 16


@pytest.mark.parametrize("seed", range(20, 28))
def test_the_checker_agrees_with_the_key_for_other_seeds(source, tmp_path, seed):
    rehearse(source, tmp_path / "out", seed=seed)
    assert verify.check(tmp_path / "out") == []


def _edit(path, change):
    rows = lay.read_csv(path)
    change(rows)
    lay.write_csv(path, list(rows[0]), rows)


@pytest.mark.parametrize("spoil", ["price", "coverage", "late", "authorization", "repeat"])
def test_the_checker_notices_a_clean_claim_that_is_not_clean(files, key, tmp_path, spoil):
    out = tmp_path / "copy"
    shutil.copytree(files, out)
    drop = out / "cho" / "drop"
    claims, clean = next(drop.glob("*_medical_claims.csv")), next(n for n, r in key.items() if r["group"] == lay.CLEAN)

    def on_claim(change):
        _edit(claims, lambda rows: [change(r) for r in rows if r["Claim unique identifier"] == clean])

    if spoil == "price":
        on_claim(lambda r: r["Line number"] == "1" and r.update({"Line payment amount": "0.01"}))
    elif spoil == "late":
        on_claim(lambda r: r.update({"Claim received date": "2026-12-01", "Claim service start date": "2025-10-01", "Claim service end date": "2025-10-01"}))
    elif spoil == "coverage":
        _edit(next(drop.glob("*_coverages.csv")), lambda rows: [r.update({"End date": "2025-09-01"}) for r in rows])
    elif spoil == "authorization":
        _edit(next(drop.glob("*_um_authorizations.csv")), lambda rows: rows.__delitem__(slice(1, None)))
    else:
        _edit(claims, lambda rows: rows.extend(dict(r, **{"Claim unique identifier": "ACC9999999"}) for r in list(rows) if r["Claim unique identifier"] == clean))
    assert verify.check(out)


def test_the_same_seed_gives_the_same_files_and_another_does_not(source, files, tmp_path):
    rehearse(source, tmp_path / "again")
    rehearse(source, tmp_path / "other", seed=8)
    same, again, other = ((d / "fingerprints.json").read_text() for d in (files, tmp_path / "again", tmp_path / "other"))
    assert same == again
    assert json.loads(same)["key"] != json.loads(other)["key"]


def test_what_cho_may_see_gives_nothing_away(files, key):
    text = "\n".join(p.read_text() for p in (files / "cho").rglob("*") if p.is_file())
    for word in [*(t.key for t in lay.ERROR_TYPES), lay.PLANTED, "answer", "added-", "-20000"]:
        assert word not in text, word
    # Claim numbers are given out in random order: planted claims sit all through the file.
    numbers = sorted(key)
    where = [numbers.index(n) / len(numbers) for n, r in key.items() if r["group"] == lay.PLANTED]
    assert 0.45 < sum(where) / len(where) < 0.55


def test_ended_supply_codes_are_on_days_cho_has_supply_codes_for(files, key):
    ended = {r["code"] for r in lay.read_csv(lay.FIXTURES / "ended-codes.csv") if r["kind"] == "supply"}
    days = [r["Service (from) date"] for r in lay.read_csv(next((files / "cho/drop").glob("*_medical_claims.csv"))) if r["Procedure code"] in ended]
    assert len(days) == PER_TYPE // 2 and min(days) >= "2026-01-01"


def test_no_real_provider_number_or_cms_payment_is_used(files):
    for r in lay.read_csv(files / "cho" / "setup" / "providers.csv"):
        assert lay.tx_demo.is_valid_npi(r["npi"]) and int(r["npi"]) < 1003000000
    rates = {r["Procedure Code"]: r["Non-Facility Fee"] for r in lay.read_csv(files / "cho" / "setup" / "fee-schedule.csv")}
    assert "12.34" not in rates.values()        # make_test_files' LINE_NCH_PMT_AMT


def test_without_the_licensed_tables_three_types_are_left_out_and_said_so(source, tmp_path, capsys):
    rehearse(source, tmp_path / "out", "--claims", "2500")
    summary = json.loads((tmp_path / "out" / "key" / "summary.json").read_text())
    assert summary["left_out"] == ["bundled-codes", "too-many-units", "follow-up-in-surgery-period"]
    assert "can't be published" in capsys.readouterr().out


@pytest.mark.parametrize("answers, still_open", [
    (None, "--decisions"),
    ({}, "error_list_approved_on, publish_first_score_whatever_it_says, cms_code_license_accepted_by"),
    ({"error_list_approved_on": "2027-01-04", "cms_code_license_accepted_by": "Owner"}, "publish_first_score_whatever_it_says"),
    ({"error_list_approved_on": "2027-01-04", "publish_first_score_whatever_it_says": "maybe", "cms_code_license_accepted_by": "Owner"}, "publish_first"),
    ({"error_list_approved_on": "2027-01-04", "publish_first_score_whatever_it_says": True}, "cms_code_license_accepted_by"),
])
def test_an_official_run_stops_until_the_owner_has_decided(source, tmp_path, answers, still_open):
    args = ["plant", "--cms", str(source), "--out", str(tmp_path / "out"), "--official"]
    if answers is not None:
        (tmp_path / "decisions.json").write_text(json.dumps(answers))
        args += ["--decisions", str(tmp_path / "decisions.json")]
    with pytest.raises(SystemExit, match=re.escape(still_open)):
        plant.main(args)
    assert not (tmp_path / "out").exists()


def test_the_example_decisions_decide_nothing():
    with pytest.raises(SystemExit, match="Still to decide"):
        plant.check_decisions(str(lay.FIXTURES / "decisions.example.json"))


def test_a_rehearsal_cannot_use_the_official_seed(source, tmp_path):
    with pytest.raises(SystemExit, match="its own --seed"):
        rehearse(source, tmp_path / "out", seed=plant.OFFICIAL_SEED)


def test_odd_claims_already_in_the_file_are_set_aside():
    day = plant.WINDOW[0]
    line = cms.Line("36415", 1, 1200)
    base = cms.Claim("a", "p", "b", "b", day, day, "11", ("I10",), (line,))
    from dataclasses import replace
    again, changed = replace(base, ref="b"), replace(base, ref="c", person="q")
    near = replace(changed, ref="d", lines=(cms.Line("36415", 1, 1300),))
    alone = replace(base, ref="e", person="r")
    twice = replace(base, ref="f", person="s", lines=(line, line))
    found = plant.existing_oddities([base, again, changed, near, alone, twice], cms.Tables(), set())
    assert {k: v.split()[-1] for k, v in found.items()} == {"a": "again", "b": "again", "c": "difference", "d": "difference", "f": "claim"}


def test_cms_tables_are_read_in_their_own_layouts(source):
    pairs = cms.read_pairs([source / "pairs.txt"], {"99213", "36415"})
    tables = cms.Tables(pairs=pairs)
    day = plant.WINDOW[0]
    assert tables.bundled("99213", "94760", day) and tables.bundled("94760", "99213", day)
    assert not tables.bundled("99213", "93000", day)        # ended in 2015
    assert not tables.bundled("36415", "80053", day)        # indicator 9 is not an edit
    assert cms.read_units(source / "units.csv")["97110"] == 8
    assert cms.read_global_days(source / "follow-up-days.csv") == {"10060": 10, "17110": 10, "29881": 90, "66984": 90}
    samples = lay.REPO / "tests/CloudHealthOffice.NcciEngine.Tests/Fixtures/cms"
    assert cms.read_units(samples / "MCR_MUE_PractitionerServices_sample_2026Q4.csv")["97110"] == 6
    assert "45378" in {p[0] for p in cms.read_pairs([samples / "ccipra-sample-2026Q4-f1.txt"], {"45380"})["45380"]}


# ── scoring ──────────────────────────────────────────────────────────────────


def header():
    text = (SHADOW / "ShadowDiscrepancyCsv.cs").read_text()
    return re.findall(r'"(\w+)"', text[text.index("Header ="):text.index("];")])


def row(number, kind, difference=0, **more):
    return {**dict.fromkeys(header(), ""), "ClaimNumber": number, "Kind": kind, "PaidVariance": cms.money(difference), **more}


FORECAST = {     # CHO's answer to each error type, as the plan forecasts it from the code
    "old-rate": dict(kind="AllowedVariance"), "paid-too-little": dict(kind="AllowedVariance"), "wrong-units": dict(kind="AllowedVariance"),
    "whole-repeat": dict(kind="OutcomeMismatch", ChoDenialCode="18", ChoFindings="DuplicateClaim: Exact duplicate of claim X (CARC 18)."),
    "changed-repeat": dict(kind="ChoUndecided", ChoPendCode="DUPLICATE", ChoFindings="DuplicateClaim: Suspect duplicate"),
    "partial-repeat": dict(kind="ChoUndecided", ChoPendCode="DUPLICATE", ChoFindings="DuplicateClaim: Suspect duplicate"),
    "no-authorization": dict(kind="OutcomeMismatch", ChoDenialCode="197", AuthorizationFinding="Core paid, CHO denies for authorization"),
    "wrongly-denied": dict(kind="OutcomeMismatch", CoreDenialCode="197", AuthorizationFinding="Core denied for authorization, CHO would pay"),
    "coverage-ended": dict(kind="OutcomeMismatch", ChoDenialCode="27", ChoFindings="BenefitCalculation: not eligible"),
    "filed-late": dict(kind="OutcomeMismatch", ChoDenialCode="29", ChoFindings="TimelyFiling: late"),
    "bundled-codes": dict(kind="ChoUndecided", ChoPendCode="NCCI", ChoFindings="NcciEdits: pended for NCCI/MUE review"),
    "too-many-units": dict(kind="ChoUndecided", ChoPendCode="MUE", ChoFindings="NcciEdits: pended for NCCI/MUE review"),
    "invalid-code": dict(kind="Match", CodesNotValidOnDateOfService="Diagnosis ICD-10-CM M545: not-billable"),
}
CAUGHT_KEYS = {"old-rate", "paid-too-little", "wrong-units", "whole-repeat", "no-authorization", "wrongly-denied", "coverage-ended", "filed-late"}
MISSED_KEYS = {"same-line-twice", "new-patient-visit", "follow-up-in-surgery-period"}


def cho_answers(key, forecast=FORECAST):
    rows = []
    for number, r in key.items():
        if r["error"] in forecast:
            answer = dict(forecast[r["error"]])
            kind = answer.pop("kind")
            difference = cms.cents(r["correct_paid"]) - cms.cents(r["core_paid"]) if kind in score.LISTED else 0
            rows.append(row(number, kind, difference, **answer))
    return rows


def run_for(key, rows):
    counts = Counter({r["ClaimNumber"]: r["Kind"] for r in rows}.values())
    counts["Match"] = len(key) - sum(n for kind, n in counts.items() if kind != "Match")
    return {"id": "run-1", "status": "Completed", "claimsRequested": len(key), "claimsCompared": len(key), "failed": [], "skipped": [],
            "countsByKind": dict(counts), "completedAtUtc": "2027-01-10T00:00:00Z"}


def scored(files, key, rows, tmp_path, run=None):
    path = tmp_path / "discrepancies.csv"
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=header())
        writer.writeheader()
        writer.writerows(rows)
    return score.score(files, run or run_for(key, rows), score.read_results(path))[0]


def test_the_forecast_scores_as_the_plan_says(files, key, tmp_path):
    result = scored(files, key, cho_answers(key), tmp_path)
    for e in result["errors"]:
        expected = "caught" if e["key"] in CAUGHT_KEYS else "missed" if e["key"] in MISSED_KEYS else "held"
        count = e["missed"] if expected == "missed" else e[expected]["count"]
        assert count == PER_TYPE, e["key"]
    assert result["unplanted"]["wrongly_flagged"]["count"] == 0
    assert result["unplanted"]["claims"] + result["already_there"]["claims"] + 16 * PER_TYPE == len(key)
    assert "Rehearsal, not a result" in score.as_markdown(result)


def test_a_cho_that_finds_nothing_scores_nothing(files, key, tmp_path):
    result = scored(files, key, [], tmp_path)
    assert all(e["missed"] == PER_TYPE and e["caught"]["count"] == e["held"]["count"] == 0 for e in result["errors"])


@pytest.mark.parametrize("error, expected, answer, result", [
    ("old-rate", -100, row("x", "AllowedVariance", -100), "caught"),
    ("old-rate", -100, row("x", "AllowedVariance", -99), "wrong amount"),
    ("old-rate", -100, row("x", "AllowedVariance", 100), "wrong reason"),
    ("old-rate", -100, row("x", "OutcomeMismatch", -100, ChoDenialCode="18"), "wrong reason"),
    ("whole-repeat", -900, row("x", "ChoUndecided", ChoPendCode="DUPLICATE", ChoFindings="DuplicateClaim: Suspect"), "held"),
    ("whole-repeat", -900, row("x", "ChoUndecided", ChoPendCode="PLANUNAVAIL"), "missed"),
    ("bundled-codes", -300, row("x", "ChoUndecided", ChoPendCode="MUE", ChoFindings="NcciEdits: pended"), "missed"),
    ("too-many-units", -300, row("x", "ChoUndecided", ChoPendCode="NCCI", ChoFindings="NcciEdits: pended"), "missed"),
    ("coverage-ended", -900, row("x", "OutcomeMismatch", -900, ChoDenialCode="29"), "wrong reason"),
    ("invalid-code", -900, row("x", "Match"), "missed"),
    ("same-line-twice", -500, row("x", "ChoUndecided", ChoPendCode="MUE", ChoFindings="NcciEdits: pended"), "held"),
    ("wrongly-denied", 900, row("x", "OutcomeMismatch", 900, CoreDenialCode="197", AuthorizationFinding="Core denied for authorization, CHO would pay"), "caught"),
])
def test_how_one_planted_error_is_counted(tmp_path, error, expected, answer, result):
    path = tmp_path / "one.csv"
    lay.write_csv(path, header(), [answer])
    assert score.judge(lay.BY_KEY[error], expected, score.read_results(path)["x"]) == result


def test_wrong_flags_and_holds_on_correct_claims_are_counted(files, key, tmp_path):
    clean = [n for n, r in key.items() if r["group"] in (lay.CLEAN, lay.SETUP)]
    rows = [row(clean[0], "AllowedVariance", -5), row(clean[1], "ChoUndecided", ChoPendCode="MEDREVIEW")]
    u = scored(files, key, rows, tmp_path)["unplanted"]
    assert (u["wrongly_flagged"]["count"], u["wrong_flags_by_reason"]) == (1, {"Pricing": 1})
    assert (u["correct_but_held"]["count"], u["holds_by_reason"]) == (1, {"MEDREVIEW": 1})


@pytest.mark.parametrize("change", [
    {"status": "Running"}, {"claimsCompared": 5}, {"failed": ["ACC0000001"]}, {"skipped": ["ACC0000001"]},
    {"countsByKind": {"NotComparable": 1}}, {"countsByKind": {"ChoUndecided": 3}},
])
def test_an_incomplete_run_is_not_scored(files, key, tmp_path, change):
    with pytest.raises(SystemExit, match="can't be scored"):
        scored(files, key, [], tmp_path, {**run_for(key, []), **change})


def test_a_changed_answer_key_is_not_scored(files, key, tmp_path):
    out = tmp_path / "copy"
    shutil.copytree(files, out)
    _edit(out / "key" / "answer-key.csv", lambda rows: rows[0].update({"detail": "changed"}))
    with pytest.raises(SystemExit, match="not the one fingerprinted"):
        scored(out, key, [], tmp_path)


def test_the_likely_range_is_the_one_the_plan_quotes():
    assert score.likely_range(270, 300) == (86.1, 92.9)
    assert score.likely_range(0, 300) == (0.0, 1.3)
    assert score.likely_range(300, 300)[1] == 100.0


def test_the_rate_change_is_scored_to_the_cent(files, tmp_path):
    rate_key = [r for r in lay.read_csv(files / "key" / "rate-change-key.csv") if r["expected_difference"]]
    columns = ["claim_number", "pend_code", "net_paid_delta"]
    rows = [{"claim_number": r["claim_number"], "pend_code": "", "net_paid_delta": r["expected_difference"]} for r in rate_key]
    rows[0]["net_paid_delta"], rows[1]["net_paid_delta"], rows[2]["pend_code"] = "0.00", "0.01", "NCCI"
    lay.write_csv(tmp_path / "claims.csv", columns, [*rows[:-1], {"claim_number": "ACC9999999", "pend_code": "", "net_paid_delta": "1.00"}])
    result = score.score_rate_change(files, tmp_path / "claims.csv")
    assert result["right_to_the_cent"]["count"] == len(rate_key) - 4
    assert [result[k] for k in ("unchanged", "wrong_amount", "held", "not_listed", "listed_without_the_code")] == [1, 1, 1, 1, 1]


# ── the scripts and CHO's code say the same thing ────────────────────────────


def test_reasons_match_chos_own_report():
    text = (SHADOW / "ShadowFindingCategory.cs").read_text()
    stages = "\n".join(p.read_text() for p in (CLAIMS_SERVICE / "Services/Adjudication/Stages").glob("*.cs"))
    names = dict(re.findall(r'const string (\w+(?:Carc|StageName)?) = "([^"]+)"', stages))
    by_code = text[text.index("ByDenialCode(string? code)"):text.index("A plan reader's name")]
    for group, category in re.findall(r"^\s+((?:\"\w+\"|Stages\.\w+\.\w+)(?: or (?:\"\w+\"|Stages\.\w+\.\w+))*) => (\w+),", by_code, re.M):
        for code in group.split(" or "):
            value = code.strip('"') if code.startswith('"') else names[code.rsplit(".", 1)[1]]
            assert score.BY_DENIAL_CODE[value] == category, code
    stage_names = {p.stem: re.search(r'const string StageName = "([^"]+)"', p.read_text()) for p in (CLAIMS_SERVICE / "Services/Adjudication/Stages").glob("*Stage.cs")}
    by_stage = text[text.index("DrivingStage(result) switch"):text.index("private static string? ByDenialCode")]
    found = re.findall(r"^\s+(Stages[^=]+) => (\w+),", by_stage, re.M)
    assert len(found) >= 9
    for group, category in found:
        for stage in group.split(" or "):
            assert score.BY_STAGE[stage_names[stage.split(".")[1]].group(1)] == category, stage
    carcs = (SHADOW / "ShadowAuthorizationMismatch.cs").read_text()
    for code in re.findall(r'"(\d+)"', carcs[carcs.index("AuthorizationCarcs ="):carcs.index("IsAuthorizationCarc")]):
        assert score.BY_DENIAL_CODE[code] == "Authorization"


def test_columns_and_limits_match_chos_code():
    used = set(re.findall(r'r\["(\w+)"\]', (HERE / "score.py").read_text().split("def reason")[0]))
    assert used and used <= set(header())
    rate_change = (CLAIMS_SERVICE / "Controllers/RetroRateImpactController.cs").read_text()
    assert "claim_number,claim_id" in rate_change and "net_paid_delta" in rate_change and "pend_code" in rate_change
    models = (SHADOW / "ShadowAdjudicationModels.cs").read_text()
    assert "MaxClaimsPerBackgroundRun { get; set; } = 50_000" in models and lay.MAX_CLAIMS_PER_RUN == 50_000
    for name in ["Status", "ClaimsRequested", "ClaimsCompared", "CountsByKind", "Failed", "Skipped"]:
        assert re.search(rf"\b{name} {{ get; set; }}", models), name
    kinds = set(re.findall(r'const string \w+ = "(\w+)"', models[:models.index("class ShadowOutcome")]))
    assert kinds == score.LISTED | {"NotComparable", "ChoUndecided", "Match"}
