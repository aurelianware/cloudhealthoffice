"""Tests for load.py, against a stand-in for CHO on this machine. Nothing here runs or reaches CHO."""

import csv
import io
import json
import re
import shutil
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import layout as lay  # noqa: E402
import load  # noqa: E402
import make_test_files  # noqa: E402
import plant  # noqa: E402

SERVICES = lay.REPO / "src/services"
TENANT = "accuracy-test-1"


def form(body: bytes, content_type: str) -> dict[str, bytes]:
    edge = content_type.split("boundary=")[1].encode()
    parts = {}
    for part in body.split(b"--" + edge)[1:-1]:
        head, _, content = part.strip(b"\r\n").partition(b"\r\n\r\n")
        parts[re.search(rb'name="([^"]+)"', head).group(1).decode()] = content
    return parts


class StandIn:
    """Answers the way CHO's controllers do for the calls load.py makes, and keeps what it was sent."""

    def __init__(self):
        self.networks, self.providers, self.approved, self.plans, self.mapped = [], {}, set(), [], False
        self.rates, self.tables, self.settings, self.shadow = {}, {}, None, False
        self.codes, self.log, self.tenants = "invalid", [], set()

    def answer(self, method, path, query, headers, body):
        self.log.append((method, path))
        claims = json.loads(unbase64(headers["Authorization"].split(".")[1]))
        self.tenants.add(claims["tenant_id"])
        data = json.loads(body) if body and "json" in headers.get("Content-Type", "") else None
        parts = form(body, headers["Content-Type"]) if "multipart" in headers.get("Content-Type", "") else {}
        if path == "/api/v1/networks":
            if method == "GET":
                return 200, {"items": self.networks}
            self.networks.append({"organizationId": "net-1", "name": data["name"]})
            return 201, self.networks[-1]
        if path == "/api/v1/providers/import/network-roster":
            rows = list(csv.DictReader(io.StringIO(parts["file"].decode())))
            unknown = [r for r in rows if r["NPI"] not in self.providers]
            new = {r["NPI"] for r in rows if r["Credentialed"] == "yes"} - self.approved - {r["NPI"] for r in unknown}
            self.approved |= new
            return 200, {"credentialed": len(new), "rejected": len(unknown), "errors": ["NPPES has no such NPI"] * bool(unknown)}
        if m := re.fullmatch(r"/api/v1/providers/npi/(\d+)", path):
            return (200, self.providers[m[1]]) if m[1] in self.providers else (404, {})
        if path == "/api/v1/providers":
            if data["npi"] in self.providers:
                return 400, "already exists"
            self.providers[data["npi"]] = dict(data, providerId="p" + data["npi"])
            return 201, self.providers[data["npi"]]
        if m := re.fullmatch(r"/api/v1/networks/net-1/members/(\d+)", path):
            return (200, {"isActiveMember": True}) if m[1] in self.providers else (404, {})
        if m := re.fullmatch(r"/api/v1/providers/p(\d+)/credentialing/status-as-of", path):
            return 200, {"status": "Approved" if m[1] in self.approved else "Pending"}
        if path == "/api/v1/plans":
            if method == "GET":
                return 200, self.plans
            self.plans.append(data)
            return 201, data
        if path.startswith("/api/v1/plan-code-mappings"):
            if method == "GET":
                return (200, {}) if self.mapped else (404, {})
            was, self.mapped = self.mapped, True
            return (409 if was else 201), {}
        if path == "/api/v1/fee-schedules/import/csv":
            assert query["dryRun"] == "false" and query["replace"] == "true"
            self.rates = {r["Procedure Code"]: r["Non-Facility Fee"] for r in csv.DictReader(io.StringIO(parts["file"].decode()))}
            return 200, {"linesLoaded": len(self.rates), "errors": []}
        if path == "/api/v1/fee-schedules":
            return 200, [{"id": "t:plan-default:x", "defaultForPlanId": "x", "effectiveDate": "2025-01-01T00:00:00Z"}] if self.rates else []
        if path == "/api/v1/fee-schedules/schedule":
            page = sorted(self.rates)[int(query["skip"]):][:int(query["take"])]
            return 200, {"lines": [{"procedureCode": c, "amount": float(self.rates[c]), "facilityAmount": float(self.rates[c])} for c in page]}
        if path == "/api/v1/ncci/cms-load":
            assert (parts["quarter"], parts["setting"]) == (b"2025Q4", b"practitioner")
            again = self.tables.get(parts["kind"], b"") == parts["file"]
            self.tables[parts["kind"]] = parts["file"]
            return 200, {"rowsLoaded": 5, "alreadyLoaded": again}
        if path == "/api/v1/ncci/version":
            return 200, {"quarter": "2025Q4" if self.tables else "2025Q1", "ptpSettings": ["PRACTITIONER"] * (b"ptp" in self.tables),
                         "mueSettings": ["PRACTITIONER"] * (b"mue" in self.tables)}
        if path == "/fhir/CodeSystem/$batch-validate-code":
            return 200, [{"status": self.codes} for _ in data]
        if path == "/api/v1/claims/import/cpcds/drops/settings":
            self.settings = data if method == "PUT" else self.settings
            return 200, {"loading": bool(self.settings), "settings": self.settings}
        if path == "/api/v1/claims/shadow-adjudication/settings":
            self.shadow = data["enabled"] if method == "PUT" else self.shadow
            return 200, {"running": self.shadow}
        return 500, f"load.py called something the stand-in doesn't know: {method} {path}"


def unbase64(text: str) -> bytes:
    import base64
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


@pytest.fixture
def cho(monkeypatch):
    stand_in = StandIn()

    class Handler(BaseHTTPRequestHandler):
        def handle_any(self):
            url = urllib.parse.urlsplit(self.path)
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            status, answer = stand_in.answer(self.command, url.path, dict(urllib.parse.parse_qsl(url.query)), self.headers, body)
            content = json.dumps(answer).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        do_GET = do_POST = do_PUT = handle_any

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    stand_in.url = f"http://127.0.0.1:{server.server_port}"
    for name in ("PROVIDER_URL", "BENEFIT_URL", "CLAIMS_URL"):
        monkeypatch.setattr(load.tx_demo, name, stand_in.url)
    for module in (load.tx_demo, load.cho_demo):        # load.py sets these; put them back
        monkeypatch.setattr(module, "TENANT", module.TENANT)
    for proxy in ("http_proxy", "HTTP_PROXY"):
        monkeypatch.delenv(proxy, raising=False)
    yield stand_in
    server.shutdown()


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    source, out = tmp_path_factory.mktemp("cms"), tmp_path_factory.mktemp("files") / "out"
    make_test_files.write(source, 3_600)
    plant.main(["plant", "--cms", str(source), "--out", str(out), "--rehearsal", "--seed", "7", "--claims", "2500", "--per-type", "20",
                "--pairs", str(source / "pairs.txt"), "--units", str(source / "units.csv"), "--follow-up-days", str(source / "follow-up-days.csv")])
    return source, out


@pytest.fixture
def tables(made, tmp_path):
    source, _ = made
    (tmp_path / "decisions.json").write_text(json.dumps({"cms_code_license_accepted_by": "Made-up owner"}))
    return ["--pairs", str(source / "pairs.txt"), "--units", str(source / "units.csv"), "--decisions", str(tmp_path / "decisions.json")]


def run(cho, folder, *more, tenant=TENANT):
    return load.main([str(folder), "--tenant", tenant, "--terminology-url", cho.url, *more])


def test_without_send_nothing_is_contacted(cho, made, capsys):
    assert run(cho, made[1]) == 0
    assert cho.log == [] and "Nothing was sent" in capsys.readouterr().out


def test_what_is_loaded_passes_its_own_check(cho, made, tables, capsys):
    _, out = made
    assert run(cho, out, "--send", *tables) == 0, capsys.readouterr().out
    assert cho.tenants == {TENANT}
    assert set(cho.providers) == cho.approved == {r["npi"] for r in lay.read_csv(out / "cho/setup/providers.csv")}
    member = cho.providers[min(cho.providers)]["networkParticipations"][0]
    assert (member["networkId"], member["planId"], member["effectiveDate"]) == ("net-1", lay.PLAN_ID, "2025-01-01T00:00:00Z")
    assert cho.plans[0]["networkTiers"][0]["networkId"] == "net-1" and cho.plans[0]["tenantId"] == TENANT
    assert cho.settings["shadowAfterImport"] is False
    writes = [x for x in cho.log if x[0] != "GET"]
    assert run(cho, out, "--check") == 0, capsys.readouterr().out
    assert [x for x in cho.log if x[0] != "GET"][len(writes):] == [("POST", "/fhir/CodeSystem/$batch-validate-code")]     # a read, though posted


def test_loading_twice_changes_nothing(cho, made, tables):
    assert run(cho, made[1], "--send", *tables) == 0
    before = json.dumps([cho.networks, cho.providers, cho.plans, cho.rates], sort_keys=True)
    assert run(cho, made[1], "--send", *tables) == 0
    assert json.dumps([cho.networks, cho.providers, cho.plans, cho.rates], sort_keys=True) == before


@pytest.mark.parametrize("spoil, says", [
    (lambda c: c.rates.update({min(c.rates): "1.00"}), "rates don't match"),
    (lambda c: c.rates.pop(min(c.rates)), "rates don't match"),
    (lambda c: c.approved.pop(), "not credentialed"),
    (lambda c: c.providers.popitem(), "providers not in the network"),
    (lambda c: c.plans[0]["benefits"].pop(), "from other files"),
    (lambda c: setattr(c, "mapped", False), "isn't mapped"),
    (lambda c: setattr(c, "codes", "unknown"), "doesn't call invalid"),
    (lambda c: c.tables.clear(), "CMS edit tables for 2025Q4 not loaded"),
    (lambda c: setattr(c, "shadow", False), "checks are off"),
    (lambda c: c.settings.update(shadowAfterImport=True), "won't load as the test needs"),
])
def test_the_check_notices_what_is_missing(cho, made, tables, capsys, spoil, says):
    assert run(cho, made[1], "--send", *tables) == 0
    spoil(cho)
    assert run(cho, made[1], "--check") == 1
    out = capsys.readouterr().out
    assert says in out and "1 step(s) failed" in out


def test_part_two_raises_one_rate_and_send_puts_it_back(cho, made):
    assert run(cho, made[1], "--send") == 0
    first = dict(cho.rates)
    assert run(cho, made[1], "--raise-rate") == 0
    code = json.loads((made[1] / "key/summary.json").read_text())["rate_change"]["code"]
    assert code and [c for c in first if cho.rates[c] != first[c]] == [code]
    assert run(cho, made[1], "--send") == 0 and cho.rates == first


@pytest.mark.parametrize("tenant", ["demo", "demo-plan", "accuracy-", "accuracy-A", "accuracy-x/../demo", "my-accuracy-1"])
def test_only_a_tenant_made_for_the_test_is_used(cho, made, tenant):
    with pytest.raises(SystemExit, match="made for this test"):
        run(cho, made[1], "--send", tenant=tenant)
    assert cho.log == []


def test_only_this_machines_ports_are_used(cho, made, monkeypatch):
    monkeypatch.setattr(load.tx_demo, "BENEFIT_URL", "https://benefit.example.com")
    with pytest.raises(SystemExit, match="only talks to this machine"):
        run(cho, made[1], "--send")
    assert cho.log == []


def test_edited_files_are_not_loaded(cho, made, tmp_path):
    shutil.copytree(made[1], tmp_path / "copy")
    with (tmp_path / "copy/cho/setup/fee-schedule.csv").open("a") as f:
        f.write("99999,,x,1.00,1.00\n")
    with pytest.raises(SystemExit, match="never load edited files"):
        run(cho, tmp_path / "copy", "--send")


def test_the_answer_key_is_never_opened(cho, made, tables, tmp_path):
    shutil.copytree(made[1], tmp_path / "copy")
    shutil.rmtree(tmp_path / "copy/key")
    assert run(cho, tmp_path / "copy", "--send", *tables) == 0


def test_edit_tables_wait_for_the_license_and_must_be_the_planted_ones(cho, made, tables, tmp_path):
    with pytest.raises(SystemExit, match="cms_code_license_accepted_by"):
        run(cho, made[1], "--send", *tables[:-2])
    with pytest.raises(SystemExit, match="cms_code_license_accepted_by"):
        run(cho, made[1], "--send", *tables[:-1], str(lay.FIXTURES / "decisions.example.json"))
    other = tmp_path / "units.csv"
    other.write_text("another quarter's table")
    with pytest.raises(SystemExit, match="not the file the errors were planted from"):
        run(cho, made[1], "--send", "--units", str(other), *tables[-2:])
    assert cho.log == []


def test_every_call_is_one_cho_has():
    """The stand-in is only as good as its likeness: the routes and fields it uses are in CHO's code."""
    def has(path, *texts):
        code = (SERVICES / path).read_text()
        for text in texts:
            assert text in code, (path, text)

    has("provider-service/Controllers/NetworksController.cs", '[Route("api/v1/networks")]', '[HttpGet("{id}/members/{npi}")]', "DateTime? asOf")
    has("provider-service/Controllers/ProvidersController.cs", '[Route("api/v1/providers")]', '[HttpGet("npi/{npi}")]')
    has("provider-service/Controllers/CredentialingController.cs", '[HttpGet("status-as-of")]', "asOfDate")
    has("provider-service/Controllers/NetworkRosterImportController.cs", '[Route("api/v1/providers/import/network-roster")]')
    has("provider-service/Models/NetworkMembershipResponse.cs", "bool IsActiveMember")
    has("benefit-plan-service/Controllers/PlanCodeMappingsController.cs", '[HttpGet("resolve")]', "GroupNumber", "InsuranceLineCode", "ExternalPlanCode")
    has("benefit-plan-service/Controllers/FeeScheduleLibraryController.cs", '[HttpGet("api/v1/fee-schedules")]', '[HttpGet("api/v1/fee-schedules/schedule")]')
    has("benefit-plan-service/Import/FeeSchedules/FeeScheduleLibraryService.cs", "Math.Clamp(take, 1, 500)", "decimal? FacilityAmount", "string? DefaultForPlanId")
    has("benefit-plan-service/Controllers/NcciController.cs", '[HttpPost("cms-load")]', '[HttpGet("version")]')
    has("claims-service/Import/Cpcds/Drop/CpcdsDropSettingsContracts.cs", "bool Loading", "bool ShadowAfterImport")
    has("claims-service/Services/Adjudication/Shadow/ShadowAdjudicationTenants.cs", "bool Running")
    has("claims-service/Models/Adjudication/PriorAuthAdjudicationOptions.cs", '"ClaimsAdjudication:PriorAuth"', "bool UsePlanFlaggedCodes")
    roster = (SERVICES / "provider-service/Services/Roster/NetworkRosterImporter.cs").read_text()
    for column in ("npi", "network", "plan", "lineofbusiness", "tier", "effectivedate", "credentialed", "credentialeddate"):
        assert f'["{column}"]' in roster, column
    releases = json.loads((lay.REPO / "scripts/terminology/cms-code-sets.json").read_text())["releases"]
    assert min(r["effectiveFrom"] for r in releases if r["system"] == load.CODE_SYSTEMS["supply"]) == lay.SUPPLY_CODES_FROM.isoformat()
    assert {r["system"] for r in releases} >= set(load.CODE_SYSTEMS.values())
