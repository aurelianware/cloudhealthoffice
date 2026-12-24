"""Tests for the Texas Medicaid demo generator and clock mirror.

    python3 -m pytest scripts/demo/texas/test_tx_demo.py
"""

import csv
import datetime as dt
import json
import random
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tx_demo  # noqa: E402

UTC = dt.timezone.utc
CT = tx_demo.CENTRAL


def _read(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _drop(tmp_path, day=dt.date(2026, 11, 23)):
    tx_demo.generate(tmp_path, day)
    stamp = day.strftime("%Y%m%d")
    return {kind: _read(tmp_path / f"{stamp}_{kind}.csv")
            for kind in ("members", "coverages", "medical_claims", "pharmacy_claims", "um_authorizations")}


def _kind(name):
    """The drop's naming rule (CpcdsDropFileKinds; trial.sh kind())."""
    n = name.rsplit(".", 1)[0].lower()
    for word, kind in (("balance", "balances"), ("roster", "rosters"), ("auth", "authorizations"),
                       ("278", "authorizations"), ("coverage", "coverages"), ("member", "members"),
                       ("claim", "claims")):
        if word in n:
            return kind
    return "unknown"


def test_file_names_route_to_the_right_import(tmp_path):
    summary = tx_demo.generate(tmp_path, dt.date(2026, 11, 23))
    kinds = sorted(_kind(name) for name in summary["files"])
    assert kinds == ["authorizations", "claims", "claims", "coverages", "members"]


def test_same_date_gives_the_same_files(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    tx_demo.generate(a, dt.date(2026, 11, 23))
    tx_demo.generate(b, dt.date(2026, 11, 23))
    for f in a.iterdir():
        assert f.read_bytes() == (b / f.name).read_bytes()


def test_required_columns_are_filled(tmp_path):
    d = _drop(tmp_path)
    for row in d["medical_claims"] + d["pharmacy_claims"]:
        for col in ("Claim unique identifier", "Member id", "Claim type", "Claim service start date",
                    "Claim billing provider NPI"):
            assert row[col], col
    for row in d["coverages"]:
        assert row["Member id"] and row["Plan identifier"] and row["Group id"] == tx_demo.GROUP_ID
        assert row["Plan identifier"] in tx_demo.PROGRAMS


def test_every_claim_names_a_loaded_member(tmp_path):
    d = _drop(tmp_path)
    members = {m["Member id"] for m in d["members"]}
    assert {c["Member id"] for c in d["coverages"]} == members
    for row in d["medical_claims"] + d["pharmacy_claims"]:
        assert row["Member id"] in members
    assert {a["member_id"] for a in d["um_authorizations"]} <= members


def test_claim_totals_are_the_sum_of_their_lines(tmp_path):
    lines = defaultdict(list)
    for row in _drop(tmp_path)["medical_claims"]:
        lines[row["Claim unique identifier"]].append(row)
    assert len(lines) > 100
    for rows in lines.values():
        head = rows[0]
        for total, line in (("Claim total allowed amount", "Line allowed amount"),
                            ("Claim payment amount", "Line payment amount"),
                            ("Claim total submitted amount", "Line submitted amount")):
            assert abs(float(head[total]) - sum(float(r[line]) for r in rows)) < 0.005
        assert {r["Member id"] for r in rows} == {head["Member id"]}


def test_the_core_pays_the_stale_therapy_rate(tmp_path):
    rows = [r for r in _drop(tmp_path)["medical_claims"] if r["Procedure code"] == "97110"]
    assert len({r["Claim unique identifier"] for r in rows}) >= 15, "the shadow run needs enough claims with the stale rate to show"
    for r in rows:
        assert float(r["Line allowed amount"]) == round(tx_demo.CORE_STALE_RATES["97110"] * int(r["Number of units"]), 2)


def test_pharmacy_claims_meet_the_import_rules(tmp_path):
    rows = _drop(tmp_path)["pharmacy_claims"]
    assert rows
    for r in rows:
        assert int(r["Days supply"]) > 0
        assert len(r["National drug code"].replace("-", "")) in (10, 11) and "-" in r["National drug code"]


def test_npis_are_valid_and_below_the_issued_range():
    npis = [p["npi"] for p in tx_demo.PROVIDERS] + [tx_demo.PHARMACY_NPI, tx_demo.PRESCRIBER_NPI]
    assert len(set(npis)) == len(npis)
    for npi in npis:
        assert tx_demo.is_valid_npi(npi)
        assert int(npi) < 1003000000  # NPPES issues from 1003000000 up
    assert tx_demo.is_valid_npi("1234567893")  # the CMS documentation example


def test_providers_fit_provider_service_field_limits():
    # src/services/provider-service/Models/Provider.cs: PrimarySpecialty 20, TaxonomyCode 10, OrganizationName 300
    for p in tx_demo.PROVIDERS:
        assert len(p["specialty"]) <= 20, p["specialty"]
        assert len(p["taxonomy"]) == 10, p["taxonomy"]
        assert len(p["name"]) <= 300, p["name"]


def test_one_business_day_skips_the_weekend():
    friday_noon = dt.datetime(2026, 11, 20, 12, 0, tzinfo=CT).astimezone(UTC)
    due = tx_demo.texas_due(friday_noon, "Hospitalized", set())
    assert due.astimezone(CT) == dt.datetime(2026, 11, 23, 12, 0, tzinfo=CT)


def test_three_business_days_skip_configured_holidays():
    tuesday = dt.datetime(2026, 11, 24, 9, 30, tzinfo=CT).astimezone(UTC)
    holidays = {dt.date(2026, 11, 26), dt.date(2026, 11, 27)}
    due = tx_demo.texas_due(tuesday, "NotHospitalized", holidays)
    # Wed 25 (1), Thu and Fri are holidays, weekend, Mon 30 (2), Tue Dec 1 (3)
    assert due.astimezone(CT) == dt.datetime(2026, 12, 1, 9, 30, tzinfo=CT)


def test_a_weekend_request_starts_at_the_next_business_morning():
    saturday = dt.datetime(2026, 11, 21, 15, 0, tzinfo=CT).astimezone(UTC)
    due = tx_demo.texas_due(saturday, "Hospitalized", set())
    assert due.astimezone(CT) == dt.datetime(2026, 11, 24, 0, 0, tzinfo=CT)


def test_hour_clocks_are_wall_clock():
    t = dt.datetime(2026, 11, 21, 3, 0, tzinfo=UTC)
    assert tx_demo.texas_due(t, "PoststabilizationOrLifeThreatening", set()) == t + dt.timedelta(hours=1)
    assert tx_demo.texas_due(t, "InpatientDischarge", set()) == t + dt.timedelta(hours=72)


def test_pa_fixtures_cover_every_scenario_and_never_exceed_the_federal_clock():
    now = dt.datetime(2026, 11, 18, 18, 0, tzinfo=UTC)  # a Wednesday
    members, _ = tx_demo.build_members(random.Random(48), 120, now.date())
    fixtures = tx_demo.build_pa_fixtures(now, members, set())
    scenarios = {fx["_expected"]["scenario"] for fx in fixtures}
    assert {"PoststabilizationOrLifeThreatening", "InpatientDischarge", "Hospitalized", "NotHospitalized",
            "Hospitalized+inferred", "NotHospitalized+inferred"} <= scenarios
    for fx in fixtures:
        assert fx["lineOfBusiness"] == "Medicaid"
        assert len({f["authorizationNumber"] for f in fixtures}) == len(fixtures)
        texas, federal = fx["_expected"]["texasDue"], fx["_expected"]["federalDue"]
        assert min(texas, federal) <= federal
    overdue = next(fx for fx in fixtures if fx["authorizationNumber"].endswith("OVERDUE"))
    assert overdue["_expected"]["texasDue"] < now < overdue["_expected"]["federalDue"]


def _string_limits(model: Path) -> dict:
    """[StringLength(n)] limits by JSON property name, from a C# model file."""
    import re
    limits = {}
    for m in re.finditer(r"\[StringLength\((\d+)[^\]]*\)\][^;{]*?public\s+[\w<>?\[\]]+\s+(\w+)", model.read_text(), re.S):
        name = m.group(2)[0].lower() + m.group(2)[1:]
        limits[name] = min(limits.get(name, 10**6), int(m.group(1)))
    return limits


def test_seed_pa_fields_fit_authorization_service_limits():
    model = Path(__file__).resolve().parents[3] / "src/services/authorization-service/Models/Authorization.cs"
    limits = _string_limits(model)
    assert limits["codeQualifier"] == 2
    now = dt.datetime(2026, 11, 23, 15, 0, tzinfo=UTC)
    members, _ = tx_demo.build_members(random.Random(48), 120, now.date())

    def walk(value, path=""):
        if isinstance(value, dict):
            for key, item in value.items():
                if key.startswith("_"):
                    continue
                if isinstance(item, str) and key in limits:
                    assert len(item) <= limits[key], f"{path}{key}={item!r} over {limits[key]}"
                walk(item, f"{path}{key}.")
        elif isinstance(value, list):
            for item in value:
                walk(item, path)

    for fixture in tx_demo.build_pa_fixtures(now, members, set()):
        walk(fixture)


def _fake_drop(monkeypatch, runs_by_poll):
    """drop-run against a claims-service whose run list changes per poll."""
    polls = iter(runs_by_poll)
    monkeypatch.setattr(tx_demo.cho_demo, "mint_token", lambda tenant: "t")
    monkeypatch.setattr(tx_demo.time, "sleep", lambda s: None)

    def call(method, url, token, body=None):
        if method == "POST":
            return 204, {}, None
        return 200, {}, next(polls)
    monkeypatch.setattr(tx_demo, "_call", call)


def _run(run_id, names, started, status="Succeeded"):
    return {"id": run_id, "status": status, "startedAt": started.isoformat().replace("+00:00", "Z"),
            "completedAt": started.isoformat(), "files": [{"name": n} for n in names],
            "steps": [{"name": "claims", "status": status, "counts": {"created": 1}}]}


def test_drop_run_waits_for_every_file_even_when_the_worker_split_the_drop(monkeypatch, capsys):
    import argparse
    now = dt.datetime.now(UTC)
    names = ["d_members.csv", "d_coverages.csv", "d_medical_claims.csv"]
    earlier = _run("old", names, now - dt.timedelta(hours=2))
    worker = _run("worker", ["d_medical_claims.csv"], now)
    manual = _run("manual", ["d_members.csv", "d_coverages.csv"], now)
    _fake_drop(monkeypatch, [[earlier], [worker, earlier], [manual, worker, earlier]])
    assert tx_demo.cmd_drop_run(argparse.Namespace(expect=names, wait=60)) == 0
    out = capsys.readouterr().out
    assert "Run worker" in out and "Run manual" in out and "Run old" not in out
    assert "2 runs" in out


def test_drop_run_fails_when_a_run_failed(monkeypatch):
    import argparse
    now = dt.datetime.now(UTC)
    _fake_drop(monkeypatch, [[_run("r", ["a_members.csv"], now, status="Failed")]])
    assert tx_demo.cmd_drop_run(argparse.Namespace(expect=["a_members.csv"], wait=60)) == 1


def test_thanksgiving_week_the_earlier_federal_clock_stands():
    # The live seed on Sun 2026-11-22: three Texas business days from Saturday skip
    # Thanksgiving and the day after, past the federal 7 days. CHO keeps the federal one.
    now = dt.datetime(2026, 11, 22, 17, 42, tzinfo=UTC)
    members, _ = tx_demo.build_members(random.Random(48), 120, now.date())
    holidays = {dt.date.fromisoformat(d) for d in tx_demo.DEMO_HOLIDAYS}
    mri = next(fx for fx in tx_demo.build_pa_fixtures(now, members, holidays)
               if fx["authorizationNumber"].endswith("OUTPATIENT-MRI"))
    exp = mri["_expected"]
    assert exp["texasDue"] == dt.datetime(2026, 11, 30, 0, 0, tzinfo=CT)
    assert exp["federalDue"].astimezone(CT) == dt.datetime(2026, 11, 28, 9, 42, tzinfo=CT)
    stored = exp["federalDue"]
    assert tx_demo.clock_agrees(exp, stored, "cho-receipt-v1+tx-gc-540-v1:NotHospitalized")
    assert not tx_demo.clock_agrees(exp, exp["texasDue"], "cho-receipt-v1+tx-gc-540-v1:NotHospitalized")
    assert not tx_demo.clock_agrees(exp, stored, "cho-receipt-v1")  # no Texas policy: not on the Texas clock


def test_every_claim_npi_is_a_loaded_network_provider(tmp_path):
    # Shadow adjudication checks billing and rendering NPIs against the network;
    # an NPI the setup does not load is denied CO-242 and hides every other finding.
    loaded = {p["npi"] for p in tx_demo.PROVIDERS}
    for r in _drop(tmp_path)["medical_claims"]:
        assert r["Claim billing provider NPI"] in loaded
        assert r["Claim performing provider NPI"] in ("", r["Claim billing provider NPI"])


def test_tidy_closes_earlier_runs_and_long_overdue_requests_only():
    now = dt.datetime(2026, 11, 22, 18, 0, tzinfo=UTC)
    iso = lambda d: d.isoformat().replace("+00:00", "Z")
    open_requests = [
        {"id": "txpa-poststab-11221142", "decisionDueAt": iso(now + dt.timedelta(hours=1))},   # an earlier run
        {"id": "CMS0057-E05", "decisionDueAt": iso(now - dt.timedelta(days=38))},              # old demo load
        {"id": "story-pa-expedited-open", "decisionDueAt": iso(now + dt.timedelta(hours=40))},  # still on time
        {"id": "recent-late", "decisionDueAt": iso(now - dt.timedelta(hours=3))},              # late today: kept
        {"id": "no-clock"},
    ]
    closed = {a["id"] for a in tx_demo.stale_open_requests(open_requests, now)}
    assert closed == {"txpa-poststab-11221142", "CMS0057-E05"}


# ── appeals and the sample letter ────────────────────────────────────────────

def _appeal_inputs(day=dt.date(2026, 12, 18)):
    members, _ = tx_demo.build_members(random.Random(48), 120, day)
    claims = {m["Member id"]: [{"id": f"claim-{i}", "claimNumber": f"TXC-{i:05d}", "totalChargeAmount": 181.5,
                                "billingProviderNPI": tx_demo.PROVIDERS[i % len(tx_demo.PROVIDERS)]["npi"]}]
              for i, m in enumerate(members[:8])}
    return day, members, claims


def test_appeal_fixtures_fit_appeals_service_limits_and_cover_every_scenario():
    day, members, claims = _appeal_inputs()
    fixtures = tx_demo.build_appeal_fixtures(day, members, claims)
    assert len(fixtures) == len(tx_demo.APPEAL_SCENARIOS)
    numbers = [fx["body"]["appealNumber"] for fx in fixtures]
    assert len(set(numbers)) == len(numbers) and all(n.startswith("TXA-20261218-") for n in numbers)
    assert len({fx["body"]["memberId"] for fx in fixtures}) == len(fixtures), "one member per case"
    limits = {"appealNumber": 50, "claimId": 50, "claimNumber": 50, "memberId": 50, "patientName": 200,
              "providerNPI": 10, "providerName": 300, "denialReasonCode": 5, "grievanceCategory": 80,
              "denialReason": 4000, "appealReason": 8000, "state": 2}
    for fx in fixtures:
        body = fx["body"]
        for field, limit in limits.items():
            assert len(body.get(field) or "") <= limit, (field, body.get(field))
        assert tx_demo.is_valid_npi(body["providerNPI"])
        assert body["lineOfBusiness"] == "Medicaid" and body["state"] == "TX"
        # appeals-service refuses a grievance category on anything but a grievance.
        assert ("grievanceCategory" in body) == (body["appealType"] == "Grievance")
        assert set(fx["advance"]) <= {"submit", "begin-review"}
    assert any(fx["body"]["isUrgent"] for fx in fixtures)
    assert any(fx["body"]["appealType"] == "Grievance" for fx in fixtures)


def test_an_expedited_appeal_is_against_a_denied_authorization_of_that_member():
    day, members, claims = _appeal_inputs()
    auths = {a["authorization_number"]: a for a in tx_demo.build_authorization_history(random.Random(49), members, day)}
    fixtures = tx_demo.build_appeal_fixtures(day, members, claims)
    urgent = [fx["body"] for fx in fixtures if fx["body"]["isUrgent"]]
    assert urgent, "the walkthrough opens the expedited case"
    for body in urgent:
        auth = auths[body["claimNumber"]]  # an expedited appeal is pre-service: never a paid claim
        assert auth["status"] == "denied" and auth["member_id"] == body["memberId"]
        assert body["denialReason"] == auth["denial_reason"]
    # Every case against a claim is one the core paid, so it is a payment dispute, not a denial.
    for fx in fixtures:
        body = fx["body"]
        if body["claimNumber"] not in auths and body["appealType"] != "Grievance":
            assert body["denialReasonCode"] in ("45", "59")


def test_appeal_fixtures_skip_members_without_claims():
    day, members, claims = _appeal_inputs()
    del claims[members[0]["Member id"]]
    fixtures = tx_demo.build_appeal_fixtures(day, members, claims)
    assert members[0]["Member id"] not in {fx["body"]["memberId"] for fx in fixtures}


def _fk_grade(text):
    """correspondence-service's Readability.FleschKincaidGrade, restated."""
    import re

    def syllables(word):
        w = word.lower()
        if len(w) <= 3:
            return 1
        w = w[:-2] if w.endswith(("es", "ed")) else (w[:-1] if w.endswith("e") else w)
        return max(1, len(re.findall(r"[aeiouy]+", w)))

    words = re.findall(r"[A-Za-z][A-Za-z'-]*", text)
    sentences = max(1, len(re.findall(r"[.!?]+(\s|$)", text)))
    return round(0.39 * len(words) / sentences + 11.8 * sum(map(syllables, words)) / len(words) - 15.59, 1)


def test_acknowledgment_template_meets_the_draft_rules_and_its_own_reading_level():
    import re
    template = tx_demo.ack_template_body(dt.date(2026, 1, 1))
    ids = [b["id"] for b in template["blocks"]]
    assert len(set(ids)) == len(ids) and all(re.fullmatch(r"[A-Za-z0-9_-]{1,64}", i) for i in ids)
    assert set(template["requiredBlocks"]) <= set(ids)
    assert template["kind"] == "PlanAuthored", "a State-prescribed kind would claim to be HHSC's form"
    locked = [b for b in template["blocks"] if b.get("locked")]
    assert locked and "sample" in locked[0]["text"].lower()
    # The fields the seed supplies, plus letter.date which the service fills.
    fields = set(re.findall(r"{{\s*([a-zA-Z.]+)\s*}}", " ".join(b.get("text", "") for b in template["blocks"])))
    assert fields <= {"letter.date", "member.name", "appeal.id", "appeal.receivedDate", "appeal.dueDate"}
    measured = " ".join(b["text"] for b in template["blocks"]
                        if not b.get("locked") and b.get("kind", "Paragraph") == "Paragraph")
    rendered = (measured.replace("{{ letter.date }}", "December 18, 2026")
                .replace("{{ member.name }}", "Valentina Villarreal").replace("{{ appeal.id }}", "TXA-20261218-01")
                .replace("{{ appeal.receivedDate }}", "December 18, 2026").replace("{{ appeal.dueDate }}", "January 17, 2027"))
    assert _fk_grade(rendered) <= template["readingLevelMax"]


class _FakeServices:
    """Answers the calls seed-appeals makes, remembering what it was asked to create."""

    def __init__(self, claims):
        self.claims, self.appeals, self.calls, self.templates, self.letters = claims, {}, [], [], []

    def __call__(self, method, url, token, body=None):
        self.calls.append((method, url.split("/api/", 1)[1], token))
        path = url.split("/api/", 1)[1]
        if path.startswith("claims/search"):
            member = url.split("memberId=")[1].split("&")[0]
            return 200, {}, self.claims.get(member, [])
        if path.startswith("appeals/number/"):
            found = self.appeals.get(path.rsplit("/", 1)[1])
            return (200, {}, found) if found else (404, {}, "")
        if path == "appeals":
            appeal = {"id": f"id-{len(self.appeals) + 1}", "appealNumber": body["appealNumber"],
                      "targetResponseDate": "2027-01-17T18:00:00Z", "rulePackVersion": "medicaid/tx@2026-10-17"}
            self.appeals[body["appealNumber"]] = appeal
            return 201, {}, appeal
        if path.startswith("appeals/"):
            return 200, {}, {}
        if path.endswith("letter-types"):
            return 201, {}, {}
        if "templates?letterType" in path:
            return 200, {}, list(self.templates)
        if path.endswith("/templates"):
            self.templates.append({"templateId": "t1", "version": 1, "name": body["name"], "status": "Draft", "author": token})
            return 201, {}, self.templates[-1]
        if path.endswith("/approve"):
            if token == self.templates[-1]["author"]:
                return 422, {}, "A template version must be approved by someone other than its author."
            self.templates[-1]["status"] = "Approved"
            return 200, {}, self.templates[-1]
        if path.endswith("/letters"):
            # The service upper-cases a type's code when it is created and looks it up exactly.
            if body["letterTypeCode"] != body["letterTypeCode"].upper():
                return 422, {}, f"Letter type '{body['letterTypeCode']}' does not exist."
            self.letters.append(body)
            return 201, {}, {"id": "letter-1", "status": "Rendered"}
        raise AssertionError(f"unexpected call {method} {url}")


def test_seed_appeals_creates_the_cases_and_one_letter_then_changes_nothing_on_a_rerun(monkeypatch, capsys):
    _, members, claims = _appeal_inputs()
    fake = _FakeServices(claims)
    monkeypatch.setattr(tx_demo, "_call", fake)
    assert tx_demo.cmd_seed_appeals(None) == 0
    assert len(fake.appeals) == len(tx_demo.APPEAL_SCENARIOS)
    assert len(fake.letters) == 1
    letter = fake.letters[0]
    assert [s["kind"] for s in letter["subjects"]] == ["Member", "Appeal"]
    assert letter["subjects"][1]["id"] == "id-1", "the Documents panel on the appeal reads by appeal id"
    assert letter["recipient"]["postalCode"] and letter["recipient"]["addressLine1"]
    assert fake.templates[-1]["status"] == "Approved"
    out = capsys.readouterr().out
    assert "approved by another" in out and "/appeals/id-1" in out

    creates = sum(1 for m, p, _ in fake.calls if (m, p) == ("POST", "appeals"))
    assert tx_demo.cmd_seed_appeals(None) == 0
    assert sum(1 for m, p, _ in fake.calls if (m, p) == ("POST", "appeals")) == creates, "a rerun the same day adds no cases"
    assert "already approved" in capsys.readouterr().out


def test_seed_appeals_says_to_run_the_drop_when_there_are_no_claims(monkeypatch, capsys):
    monkeypatch.setattr(tx_demo, "_call", _FakeServices({}))
    assert tx_demo.cmd_seed_appeals(None) == 1
    assert "demo.sh drop" in capsys.readouterr().out


def test_the_rate_change_raises_one_code_and_leaves_the_rest():
    original = (tx_demo.FIXTURES / "fee-schedule.csv").read_bytes()
    changed = tx_demo.rate_change_csv(original)
    before, after = original.decode().splitlines(), changed.decode().splitlines()
    assert len(before) == len(after)
    differing = [(b, a) for b, a in zip(before, after) if b != a]
    assert len(differing) == 1
    old, new = (row.split(",") for row in differing[0])
    assert old[0] == new[0] == tx_demo.RATE_CHANGE["code"]
    assert float(new[3]) > float(old[3]) and float(new[4]) > float(old[4])


class _FakeDocumentServices(_FakeServices):
    """seed-appeals' services plus the attachment and document catalogs seed-documents uses."""

    def __init__(self, claims):
        super().__init__(claims)
        self.documents, self.attachments, self.links = {}, [], []

    def __call__(self, method, url, token, body=None):
        path = url.split("/api/", 1)[1]
        if path.startswith("v1/documents?"):
            subject = url.split("subjectId=")[1]
            return 200, {}, {"documents": self.documents.get(subject, []), "withheld": 0}
        if path.startswith("v1/documents/") and path.split("?")[0].endswith("/links"):
            self.links.append((url, body))
            return 200, {}, {}
        if path == "attachments/unmatched":
            return 200, {}, [a for a in self.attachments if a["status"] == "Unmatched"]
        if path.endswith("/letters"):
            subject = body["subjects"][1]["id"]
            self.documents.setdefault(subject, []).append({"source": {"channel": "Generated"}})
        return super().__call__(method, url, token, body)

    def post_form(self, url, token, fields, file=None):
        assert url.endswith("/api/attachments") and file and file[1].startswith(b"%PDF-")
        held = not fields.get("AppealId")
        attachment = {"id": f"att-{len(self.attachments) + 1}", "documentId": f"doc-{len(self.attachments) + 1}",
                      "status": "Unmatched" if held else "Validated", "providerId": fields["ProviderId"],
                      "subscriberId": fields["SubscriberId"], "fields": fields}
        self.attachments.append(attachment)
        if not held:
            self.documents.setdefault(fields["AppealId"], []).append({"source": {"channel": "X12-275"}})
        return 201, attachment


def test_seed_documents_files_the_dispute_records_and_holds_one_275_then_changes_nothing(monkeypatch, capsys):
    _, members, claims = _appeal_inputs()
    fake = _FakeDocumentServices(claims)
    monkeypatch.setattr(tx_demo, "_call", fake)
    monkeypatch.setattr(tx_demo, "_post_form", fake.post_form)
    assert tx_demo.cmd_seed_appeals(None) == 0
    capsys.readouterr()

    assert tx_demo.cmd_seed_documents(None) == 0, capsys.readouterr().out
    dispute, held = fake.attachments
    number = next(n for n in fake.appeals if n.endswith("-04"))
    assert dispute["fields"]["AppealId"] == fake.appeals[number]["id"]
    assert dispute["fields"]["RawX12"].startswith("ISA*"), "a 275 is filed with channel X12-275"
    (link_url, link_body), = fake.links
    assert link_body["link"].startswith("Claim:claim-") and "subjectKind=Appeal" in link_url
    assert held["status"] == "Unmatched" and held["subscriberId"] == tx_demo.DOCUMENTS_MEMBER
    first_claim = claims[tx_demo.DOCUMENTS_MEMBER][0]
    assert held["providerId"] == first_claim["billingProviderNPI"], "only a claim from the same provider can take it"
    assert len(fake.letters) == 2, "the dispute gets its own acknowledgment letter"
    assert f"id {first_claim['id']}" in capsys.readouterr().out

    assert tx_demo.cmd_seed_documents(None) == 0
    assert len(fake.attachments) == 2 and len(fake.letters) == 2, "a rerun with one still held adds nothing"


def test_demo_pdf_is_a_well_formed_pdf():
    pdf = tx_demo.demo_pdf("Progress notes (synthetic)", ["Line one", "A \\ backslash"])
    assert pdf.startswith(b"%PDF-1.4") and pdf.rstrip().endswith(b"%%EOF")
    xref = int(pdf.rsplit(b"startxref\n", 1)[1].split(b"\n")[0])
    assert pdf[xref:].startswith(b"xref")
    offsets = [int(line[:10]) for line in pdf[xref:].split(b"\n")[3:8]]
    for n, offset in enumerate(offsets, start=1):
        assert pdf[offset:].startswith(b"%d 0 obj" % n)


def test_seed_documents_after_midnight_utc_uses_the_appeals_seeded_the_day_before(monkeypatch, capsys):
    _, members, claims = _appeal_inputs()
    fake = _FakeDocumentServices(claims)
    monkeypatch.setattr(tx_demo, "_call", fake)
    monkeypatch.setattr(tx_demo, "_post_form", fake.post_form)
    assert tx_demo.cmd_seed_appeals(None) == 0
    today = dt.datetime.now(dt.timezone.utc).date()
    yesterday = today - dt.timedelta(days=1)
    # The appeals were loaded "yesterday" (UTC): same cases, yesterday's numbers.
    fake.appeals = {n.replace(f"{today:%Y%m%d}", f"{yesterday:%Y%m%d}"): a for n, a in fake.appeals.items()}
    capsys.readouterr()

    assert tx_demo.cmd_seed_documents(None) == 0, capsys.readouterr().out
    dispute = next(a for a in fake.attachments if a["fields"].get("AppealId"))
    assert dispute["fields"]["AppealId"] == fake.appeals[f"TXA-{yesterday:%Y%m%d}-04"]["id"]


def test_each_dispute_gets_its_own_file_so_the_catalog_does_not_merge_it_with_an_earlier_one(monkeypatch, capsys):
    _, members, claims = _appeal_inputs()
    fake = _FakeDocumentServices(claims)
    pdfs = []
    real_post = fake.post_form
    def post_form(url, token, fields, file=None):
        pdfs.append(file[1])
        return real_post(url, token, fields, file)
    monkeypatch.setattr(tx_demo, "_call", fake)
    monkeypatch.setattr(tx_demo, "_post_form", post_form)
    assert tx_demo.cmd_seed_appeals(None) == 0
    assert tx_demo.cmd_seed_documents(None) == 0
    number = next(n for n in fake.appeals if n.endswith("-04"))
    assert f"Appeal {number}".encode() in pdfs[0]


def test_check_providers_show_the_exclusion_check_both_ways():
    verified, flagged = tx_demo.VERIFIED_FACILITY, tx_demo.FLAGGED_FACILITY
    # A real organization's NPI, in NPPES's issued range; the flagged one is invented,
    # below it, so the registry can never find it.
    assert tx_demo.is_valid_npi(verified["npi"]) and int(verified["npi"]) >= 1003000000
    assert tx_demo.is_valid_npi(flagged["npi"]) and int(flagged["npi"]) < 1003000000
    daily = {p["npi"] for p in tx_demo.PROVIDERS} | {tx_demo.PHARMACY_NPI, tx_demo.PRESCRIBER_NPI}
    assert not daily & {verified["npi"], flagged["npi"]}  # never billed by the daily drop
    for p in tx_demo.CHECK_PROVIDERS:
        assert len(p["specialty"]) <= 20 and len(p["taxonomy"]) == 10 and len(p["name"]) <= 300


def test_caught_claim_is_one_office_visit_from_the_provider_under_check():
    template = {"memberId": "M1", "patientFirstName": "Ana", "billingProviderNPI": "1000010012",
                "billingProviderName": "someone else"}
    claim = tx_demo.build_caught_claim(template, tx_demo.FLAGGED_FACILITY["npi"],
                                       tx_demo.FLAGGED_FACILITY["name"], "2026-12-18", "CHECKDEMO-1")
    assert claim["billingProviderNPI"] == claim["serviceProviderNPI"] == tx_demo.FLAGGED_FACILITY["npi"]
    assert claim["billingProviderName"] == tx_demo.FLAGGED_FACILITY["name"]
    assert claim["memberId"] == "M1"
    assert [line["procedureCode"] for line in claim["claimLines"]] == ["99213"]
    assert claim["totalChargeAmount"] == claim["claimLines"][0]["chargeAmount"]


def test_the_fee_schedule_prices_the_ai_examiner_claim():
    # Without a rate the AI demo claim pends NOCONTRACT before the NCCI edit.
    codes = {row.split(",")[0] for row in (tx_demo.FIXTURES / "fee-schedule.csv").read_text().splitlines()[2:]}
    assert {code for code, *_ in tx_demo.cho_demo.AI_DEMO_LINES} <= codes


def test_the_ai_claims_service_type_has_a_benefit_on_every_plan():
    # CHO's default service categories (schemas/service-category-mappings/system-defaults.json)
    # map a surgery code at POS 21, 22 or 23 to Inpatient Hospital; without that
    # benefit the AI demo claim is denied CO-96 before the NCCI edit.
    assert tx_demo.AI_CLAIM_POS in ("21", "22", "23")
    defaults = json.loads((Path(__file__).resolve().parents[3] / "schemas/service-category-mappings/system-defaults.json").read_text())
    inpatient = next(m for m in defaults["mappings"] if m["serviceTypeCode"] == "Inpatient Hospital")
    assert any(r.get("codePattern") == "10000" and r.get("placeOfServiceCode") == tx_demo.AI_CLAIM_POS
               for r in inpatient["rules"])
    plans = json.loads((tx_demo.FIXTURES / "benefit-plans.json").read_text())
    for plan in plans:
        benefit = next(b for b in plan["benefits"] if b["serviceCategory"] == "Inpatient Hospital")
        assert benefit["priorAuthRequired"] is False, plan["planId"]


def test_a_new_ai_take_sets_aside_only_earlier_ai_demo_claims(monkeypatch):
    # The recording's work queue should show only the new take's claim; any
    # other pended claim (another walkthrough's) is left alone.
    calls = []

    def fake_call(method, url, token, body=None):
        calls.append((method, url, body))
        if method == "GET":
            return 200, {}, [
                {"claimId": "a1", "claimNumber": "AIDEMO-20261223203551"},
                {"claimId": "b2", "claimNumber": "TXM-CLAIM-0007"},
            ]
        return 200, {}, {}

    monkeypatch.setattr(tx_demo, "_call", fake_call)
    s = tx_demo.Steps()
    tx_demo._set_aside_earlier_ai_claims(s, "t")
    posts = [(url, body) for method, url, body in calls if method == "POST"]
    assert len(posts) == 1
    assert posts[0][0].endswith("/api/claims/work-queue/a1/resolve")
    assert posts[0][1]["disposition"] == "Deny"
    assert s.failed == 0


def test_the_ai_claim_never_carries_a_real_providers_name():
    # The AI examiner video's work queue shows the claim's billing provider
    # name, and its title card says every record shown is invented.
    assert tx_demo.AI_CLAIM_BILLING_NAME != tx_demo.VERIFIED_FACILITY["name"]
    assert "(synthetic)" in tx_demo.AI_CLAIM_BILLING_NAME
    source = Path(tx_demo.__file__).read_text()
    assert 'provider_name=VERIFIED_FACILITY["name"]' not in source
