#!/usr/bin/env python3
"""Loads what a test needs into a CHO tenant made for it, and checks it is there.

  load.py DIR --tenant accuracy-rehearsal-1            say what would be loaded; contacts nothing
  load.py DIR --tenant accuracy-rehearsal-1 --send     load it
  load.py DIR --tenant accuracy-rehearsal-1 --check    read it back and compare; changes nothing
  load.py DIR --tenant accuracy-rehearsal-1 --raise-rate
                                                       part two, after the first run is scored: the one raised rate

  with the CMS edit tables the files were planted from (--send):
    --pairs FILE... --units FILE --decisions decisions.json

DIR is what plant.py wrote. Only DIR/cho is read, and only if it still matches
DIR/fingerprints.json; the answer key is never opened. Loading twice changes
nothing. Claims are not loaded and no run is started here: README.md, "Before a
run", has those steps.

It talks to the local ports that `scripts/demo/texas/demo.sh connect` opens,
with the public development key, so it refuses any other address. The tenant
name must start with "accuracy-", so it can't touch the demo's own tenants.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import json
import re
import sys
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path

import layout as lay
from layout import tx_demo

cho_demo = tx_demo.cho_demo

NETWORK = "Accuracy test network (synthetic)"
SCHEDULE = "Accuracy test rates"
SOURCE_SYSTEM = "accuracy-test"
EFFECTIVE = "2025-01-01"
TABLES_QUARTER = "2025Q4"       # unit limits carry no dates of their own, so theirs must start the test's window
WINDOW_DAYS = ("2025-10-01", "2026-09-30")
ROSTER_ROWS = 250               # providers per request
WORKERS = 8
CODE_SYSTEMS = {"diagnosis": "http://hl7.org/fhir/sid/icd-10-cm",
                "supply": "http://www.cms.gov/Medicare/Coding/HCPCSReleaseCodeSets"}


class Cho:
    """The services, for one tenant. Every call goes through here."""

    def __init__(self, tenant: str, urls: dict[str, str]):
        self.tenant, self.urls = tenant, urls
        for name, url in urls.items():
            if urllib.parse.urlsplit(url).hostname not in ("localhost", "127.0.0.1"):
                raise SystemExit(f"{name} is at {url}. This uses the public development key, so it only talks to this machine's own ports.")
        # Both helpers send their module's tenant in a header; the token's is the one that counts.
        cho_demo.TENANT = tx_demo.TENANT = tenant
        self.token = cho_demo.mint_token(tenant, name="Accuracy test loader")

    def call(self, method: str, service: str, path: str, body=None):
        status, _, answer = cho_demo.request(method, self.urls[service] + path, self.token, body)
        return status, answer

    def upload(self, service: str, path: str, name: str, content: bytes):
        return tx_demo._multipart(self.urls[service] + path, self.token, "file", name, content)


class Setup:
    """DIR/cho/setup, checked against the fingerprints before anything uses it."""

    def __init__(self, folder: Path):
        prints = json.loads((folder / "fingerprints.json").read_text(encoding="utf-8"))
        if lay.fingerprints(folder / "cho") != prints["cho"]:
            raise SystemExit(f"{folder / 'cho'} is not what plant.py wrote. Plant again; never load edited files.")
        setup = folder / "cho" / "setup"
        self.official, self.cms_files = prints["official"], prints["cms_files"]
        self.drop = folder / "cho" / "drop"
        self.plan = json.loads((setup / "benefit-plan.json").read_text(encoding="utf-8"))
        self.providers = lay.read_csv(setup / "providers.csv")
        self.schedule = (setup / "fee-schedule.csv").read_bytes()
        raised = setup / "fee-schedule-raised.csv"
        self.raised = raised.read_bytes() if raised.exists() else None
        self.rates = {r["Procedure Code"]: Decimal(r["Non-Facility Fee"]) for r in lay.read_csv(setup / "fee-schedule.csv")}


def quoted(text: str) -> str:
    return urllib.parse.quote(text, safe="")


# ── loading ──────────────────────────────────────────────────────────────────


def participation(network_id: str) -> dict:
    return {"networkId": network_id, "planId": lay.PLAN_ID, "lineOfBusiness": "Commercial", "networkTier": "Tier1",
            "effectiveDate": f"{EFFECTIVE}T00:00:00Z"}


def find_network(cho: Cho) -> str | None:
    status, body = cho.call("GET", "provider", "/api/v1/networks?pageSize=200")
    if status != 200 or not isinstance(body, dict):
        raise SystemExit(f"Networks could not be read (HTTP {status}: {str(body)[:200]}). Is 'scripts/demo/texas/demo.sh connect' running?")
    return next((n.get("organizationId") for n in body.get("items", []) if n.get("name") == NETWORK), None)


def load_network(cho: Cho, s) -> str:
    network_id = find_network(cho)
    if network_id:
        s.ok("network already there")
        return network_id
    status, body = cho.call("POST", "provider", "/api/v1/networks", {"name": NETWORK, "networkType": "PPO", "lineOfBusiness": "Commercial"})
    if status != 201 or not isinstance(body, dict) or not body.get("organizationId"):
        s.fail("network not created", status, body)
        raise SystemExit("Stopped: nothing else can load without the network.")
    s.ok("network created")
    return body["organizationId"]


def load_providers(cho: Cho, s, setup: Setup, network_id: str) -> None:
    """Each provider in the network from the first covered day, then their credentialing approvals in bulk."""

    def one(p: dict):
        status, body = cho.call("GET", "provider", f"/api/v1/providers/npi/{p['npi']}")
        if status == 200:
            return "there", None
        if status != 404:
            return "failed", (p["npi"], status, body)
        status, body = cho.call("POST", "provider", "/api/v1/providers", {
            "npi": p["npi"], "providerType": "Organization", "organizationName": p["name"], "taxonomyCode": "261QM1300X",
            "primarySpecialty": "Multi-Specialty", "networkParticipations": [participation(network_id)]})
        return ("created", None) if status == 201 else ("failed", (p["npi"], status, body))

    with ThreadPoolExecutor(WORKERS) as pool:
        results = list(pool.map(one, setup.providers))
    count = {what: sum(r == what for r, _ in results) for what in ("created", "there", "failed")}
    if count["failed"]:
        npi, status, body = next(why for r, why in results if r == "failed")
        s.fail(f"{count['failed']:,} providers not created; the first is {npi}", status, body)
    s.ok(f"providers: {count['created']:,} created, {count['there']:,} already there")

    # The roster records the approval. It creates nobody: made-up provider numbers aren't in the national registry.
    credentialed = 0
    for i in range(0, len(setup.providers), ROSTER_ROWS):
        rows = io.StringIO()
        writer = csv.writer(rows, lineterminator="\n")
        writer.writerow(["NPI", "Network", "Plan", "Line of Business", "Tier", "Effective Date", "Credentialed", "Credentialed Date"])
        for p in setup.providers[i:i + ROSTER_ROWS]:
            writer.writerow([p["npi"], network_id, lay.PLAN_ID, "Commercial", "Tier1", EFFECTIVE, "yes", EFFECTIVE])
        status, body = cho.upload("provider", "/api/v1/providers/import/network-roster", "roster.csv", rows.getvalue().encode())
        if status != 200 or not isinstance(body, dict) or body.get("rejected"):
            s.fail(f"credentialing not recorded from provider {i + 1:,}", status, body.get("errors") if isinstance(body, dict) else body)
            return
        credentialed += body.get("credentialed", 0)
    s.ok(f"credentialing: {credentialed:,} approvals recorded, from {EFFECTIVE}")


def load_plan(cho: Cho, s, setup: Setup, network_id: str) -> None:
    status, plans = cho.call("GET", "benefit", "/api/v1/plans")
    if isinstance(plans, list) and any(p.get("planId") == lay.PLAN_ID for p in plans):
        s.ok("plan already there (--check compares it with the files)")
    else:
        plan = dict(setup.plan, tenantId=cho.tenant, networkTiers=[{"tierName": "In-Network", "tierLevel": 1, "networkId": network_id}])
        status, body = cho.call("POST", "benefit", "/api/v1/plans", plan)
        s.ok("plan created") if status == 201 else s.fail("plan not created", status, body)
    status, body = cho.call("POST", "benefit", "/api/v1/plan-code-mappings", {
        "groupNumber": lay.GROUP_ID, "insuranceLineCode": "HLT", "externalPlanCode": lay.PLAN_CODE, "planId": lay.PLAN_ID})
    s.ok(f"{lay.PLAN_CODE} in group {lay.GROUP_ID} means this plan") if status in (201, 409) else s.fail("plan code not mapped", status, body)


def load_schedule(cho: Cho, s, setup: Setup, raised: bool = False) -> None:
    """replace=true, so --send also undoes the raised rate of part two. dryRun is CHO's default, so it's turned off by name."""
    status, body = cho.upload("benefit", f"/api/v1/fee-schedules/import/csv?name={quoted(SCHEDULE)}&effectiveDate={EFFECTIVE}&type=Commercial"
                                         f"&planId={lay.PLAN_ID}&dryRun=false&replace=true", "fee-schedule.csv", setup.raised if raised else setup.schedule)
    loaded = body.get("linesLoaded") if isinstance(body, dict) else None
    if status == 200 and loaded == len(setup.rates) and not body.get("errors"):
        s.ok(f"fee schedule: {loaded:,} made-up rates from {EFFECTIVE}" + (", one of them raised" if raised else ""))
    else:
        s.fail(f"fee schedule: {loaded} of {len(setup.rates):,} rates loaded", status, body)


def load_settings(cho: Cho, s) -> None:
    # No run follows the import by itself: the run is started once --check passes.
    status, body = cho.call("PUT", "claims", "/api/v1/claims/import/cpcds/drops/settings", {
        "enabled": True, "sourceSystem": SOURCE_SYSTEM, "lineOfBusiness": "Commercial", "shadowAfterImport": False,
        "expectedEveryHours": 24, "staleGraceHours": 6})
    s.ok("claim files accepted for this tenant") if status == 200 else s.fail("claim file settings not saved", status, body)
    status, body = cho.call("PUT", "claims", "/api/v1/claims/shadow-adjudication/settings", {"enabled": True})
    s.ok("paid-claims checks on for this tenant") if status == 200 else s.fail("paid-claims checks not turned on", status, body)


def license_accepted(path: str | None) -> None:
    """The edit tables carry CPT codes. Only the owner can accept the license they come with."""
    said = json.loads(Path(path).read_text(encoding="utf-8")) if path and Path(path).exists() else {}
    if not said.get("cms_code_license_accepted_by"):
        raise SystemExit("The CMS edit tables need --decisions with cms_code_license_accepted_by filled in by the owner.")


def check_tables(setup: Setup, files: list[Path]) -> None:
    for f in files:
        if setup.cms_files.get(f.name) != lay.sha256(f):
            raise SystemExit(f"{f.name} is not the file the errors were planted from. Load the same tables, or plant again.")


def load_tables(cho: Cho, s, pairs: list[Path], units: Path | None) -> None:
    for kind, part, f in [*(("ptp", f"f{i}", f) for i, f in enumerate(pairs, start=1)), *([("mue", "", units)] if units else [])]:
        status, body = upload_table(cho, f, kind, part)
        if status == 200 and isinstance(body, dict):
            s.ok(f"{f.name}: " + ("already loaded" if body.get("alreadyLoaded") else f"{body.get('rowsLoaded', 0):,} rows"))
        else:
            s.fail(f"{f.name} not loaded", status, body)


def upload_table(cho: Cho, f: Path, kind: str, part: str):
    """Multipart with form fields, which the shared helper doesn't send."""
    import urllib.error
    import urllib.request
    import uuid
    edge = uuid.uuid4().hex
    fields = {"quarter": TABLES_QUARTER, "kind": kind, "setting": "practitioner", **({"part": part} if part else {})}
    head = "".join(f'--{edge}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n' for k, v in fields.items())
    head += f'--{edge}\r\nContent-Disposition: form-data; name="file"; filename="{f.name}"\r\nContent-Type: text/plain\r\n\r\n'
    request = urllib.request.Request(cho.urls["benefit"] + "/api/v1/ncci/cms-load", method="POST",
                                     data=head.encode() + f.read_bytes() + f"\r\n--{edge}--\r\n".encode(),
                                     headers={"Authorization": f"Bearer {cho.token}", "Content-Type": f"multipart/form-data; boundary={edge}"})
    try:
        with urllib.request.urlopen(request, timeout=1_800) as answer:
            return answer.status, json.loads(answer.read())
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")
    except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
        return 0, str(e)


# ── checking ─────────────────────────────────────────────────────────────────


def check(cho: Cho, s, setup: Setup) -> None:
    """Reads everything back. A gap here would show up later as CHO "finding" errors that aren't there."""

    def expect(good: bool, right: str, wrong: str, status, body) -> None:
        s.ok(right) if good else s.fail(wrong, status, body)

    # Providers: in the network and credentialed on the first and last day of the test.
    network_id = find_network(cho)
    if not network_id:
        s.fail("the network isn't there", 200, "run with --send first")
    else:
        def ready(npi: str) -> bool:
            for day in WINDOW_DAYS:
                status, member = cho.call("GET", "provider", f"/api/v1/networks/{quoted(network_id)}/members/{npi}?asOf={day}T12:00:00Z")
                if status != 200 or not isinstance(member, dict) or not member.get("isActiveMember"):
                    return False
            status, provider = cho.call("GET", "provider", f"/api/v1/providers/npi/{npi}")
            if status != 200 or not isinstance(provider, dict):
                return False
            status, approved = cho.call("GET", "provider", f"/api/v1/providers/{provider.get('providerId')}/credentialing/status-as-of"
                                                           f"?asOfDate={WINDOW_DAYS[0]}T12:00:00Z")
            return status == 200 and isinstance(approved, dict) and approved.get("status") == "Approved"

        npis = [p["npi"] for p in setup.providers]
        with ThreadPoolExecutor(WORKERS) as pool:
            missing = [npi for npi, good in zip(npis, pool.map(ready, npis)) if not good]
        expect(not missing, f"all {len(npis):,} providers in the network and credentialed for the whole test",
               f"{len(missing):,} of {len(npis):,} providers not in the network or not credentialed", 200, missing[:3])

    # The plan, and the one code it wants an authorization for.
    status, plans = cho.call("GET", "benefit", "/api/v1/plans")
    plan = next((p for p in plans if p.get("planId") == lay.PLAN_ID), None) if isinstance(plans, list) else None
    expect(plan is not None, "the plan is there", "the plan isn't there", status, plans)
    if plan:
        def needing_authorization(benefits):
            return sorted(code for b in benefits or [] if b.get("priorAuthRequired") for code in b.get("cptCodes") or [])
        want, have = needing_authorization(setup.plan["benefits"]), needing_authorization(plan.get("benefits"))
        expect(want == have, f"the plan wants an authorization for {', '.join(want)} only",
               "the plan is from other files; use a new tenant", status, f"wants an authorization for {have}, the files say {want}")
        tiers = [t.get("networkId") for t in plan.get("networkTiers") or []]
        expect(network_id in tiers, "the plan uses the test network", "the plan doesn't use the test network", status, tiers)
    status, mapping = cho.call("GET", "benefit", f"/api/v1/plan-code-mappings/resolve?groupNumber={lay.GROUP_ID}&insuranceLineCode=HLT"
                                                 f"&externalPlanCode={lay.PLAN_CODE}")
    expect(status == 200, "the plan code is mapped", "the plan code isn't mapped", status, mapping)

    # Every rate, to the cent.
    status, listed = cho.call("GET", "benefit", "/api/v1/fee-schedules")
    ours = [x for x in listed if x.get("defaultForPlanId")] if isinstance(listed, list) else []
    if len(ours) != 1:
        s.fail(f"{len(ours)} fee schedules for the plan, not 1", status, [x.get("name") for x in ours] or listed)
    else:
        rates, skip = {}, 0
        while True:
            status, page = cho.call("GET", "benefit", f"/api/v1/fee-schedules/schedule?id={quoted(ours[0]['id'])}&skip={skip}&take=500")
            lines = page.get("lines", []) if status == 200 and isinstance(page, dict) else []
            rates.update({x["procedureCode"]: (Decimal(str(x.get("amount"))), Decimal(str(x.get("facilityAmount")))) for x in lines})
            skip += 500
            if len(lines) < 500:
                break
        wrong = [code for code in setup.rates.keys() | rates.keys() if rates.get(code) != (setup.rates.get(code),) * 2]
        expect(not wrong, f"all {len(rates):,} rates match the files", f"{len(wrong)} rates don't match the files", status, sorted(wrong)[:5])
        expect(str(ours[0].get("effectiveDate", "")).startswith(EFFECTIVE), f"rates start {EFFECTIVE}", "rates start on another day", status, ours[0])

    # The edit tables, or the small built-in set a rehearsal without them would use.
    status, version = cho.call("GET", "benefit", "/api/v1/ncci/version")
    version = version if status == 200 and isinstance(version, dict) else {}
    planted = [name for name, digest in setup.cms_files.items() if not name.startswith(("carrier.csv", "beneficiary_"))]
    tables = version.get("quarter") == TABLES_QUARTER and all("practitioner" in " ".join(version.get(k) or []).lower() for k in ("ptpSettings", "mueSettings"))
    if planted:
        expect(tables, f"CMS edit tables for {TABLES_QUARTER} loaded", f"CMS edit tables for {TABLES_QUARTER} not loaded", status, version)
    else:
        s.ok("no CMS edit tables: planted without them, so holds for bundling or units in this rehearsal mean nothing")

    # The code sets: each ended code must be invalid, and "unknown" is a gap in what's loaded.
    asked = [{"system": CODE_SYSTEMS[e["kind"]], "code": e["code"], "date": day}
             for e in lay.read_csv(lay.FIXTURES / "ended-codes.csv")
             for day in (WINDOW_DAYS[0] if e["kind"] == "diagnosis" else lay.SUPPLY_CODES_FROM.isoformat(), WINDOW_DAYS[1])]
    status, answers = cho.call("POST", "terminology", "/fhir/CodeSystem/$batch-validate-code", asked)
    answers = answers if status == 200 and isinstance(answers, list) and len(answers) == len(asked) else [{}] * len(asked)
    still = sorted({f"{q['code']} {a.get('status', 'not answered')} on {q['date']}" for q, a in zip(asked, answers) if a.get("status") != "invalid"})
    expect(not still, f"all {len(asked) // 2} ended codes are invalid in the code sets", "ended codes CHO doesn't call invalid", status, still)

    # The claim files and the run.
    status, body = cho.call("GET", "claims", "/api/v1/claims/import/cpcds/drops/settings")
    body = body if isinstance(body, dict) else {}
    expect(body.get("loading") is True and not (body.get("settings") or {}).get("shadowAfterImport"), "claim files will load, and no run follows by itself",
           "claim files won't load as the test needs (demo.sh overlay turns the drop on)", status, body)
    status, body = cho.call("GET", "claims", "/api/v1/claims/shadow-adjudication/settings")
    expect(isinstance(body, dict) and body.get("running") is True, "paid-claims checks are on", "paid-claims checks are off", status, body)
    print("  ? Not readable from here: ClaimsAdjudication__PriorAuth__UsePlanFlaggedCodes must be true on claims-service.\n"
          "    It is one setting for every tenant there. README.md says how to set it and put it back.")


# ── commands ─────────────────────────────────────────────────────────────────


def describe(setup: Setup, tenant: str, tables: list[Path]) -> None:
    print(f"Would load into tenant '{tenant}' ({'official' if setup.official else 'rehearsal'} files). Nothing was sent.")
    print(f"  Network \"{NETWORK}\" and {len(setup.providers):,} made-up providers, credentialed from {EFFECTIVE}")
    print(f"  Plan {lay.PLAN_ID}, reached by plan code {lay.PLAN_CODE} in group {lay.GROUP_ID}")
    print(f"  {len(setup.rates):,} made-up rates from {EFFECTIVE}")
    print("  Settings: accept claim files, paid-claims checks on, no run by itself after an import")
    print(f"  CMS edit tables: {', '.join(f.name for f in tables) or 'none given'}")
    print("  Not loaded here: claims, members, coverages and authorizations")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path, help="folder plant.py wrote")
    parser.add_argument("--tenant", required=True, help="a tenant made for this test: accuracy-...")
    what = parser.add_mutually_exclusive_group()
    what.add_argument("--send", action="store_true", help="load it")
    what.add_argument("--check", action="store_true", help="read it back; changes nothing")
    what.add_argument("--raise-rate", action="store_true", help="part two: load the schedule with one raised rate")
    parser.add_argument("--pairs", nargs="+", type=Path, default=[], help="the NCCI .txt files the errors were planted from, in order")
    parser.add_argument("--units", type=Path, help="the unit limit .csv the errors were planted from")
    parser.add_argument("--decisions")
    parser.add_argument("--terminology-url", default="http://localhost:5030")
    args = parser.parse_args(argv)

    if not re.fullmatch(r"accuracy-[a-z0-9][a-z0-9-]{0,60}", args.tenant):
        raise SystemExit("--tenant must be a tenant made for this test: \"accuracy-\", then lowercase letters, digits and hyphens.")
    setup = Setup(args.folder)
    tables = [*args.pairs, *([args.units] if args.units else [])]
    if tables:
        license_accepted(args.decisions)
        check_tables(setup, tables)
    if args.raise_rate and setup.raised is None:
        raise SystemExit("These files have no raised rate: no code suited part two. See rate_change in the summary.")
    if not (args.send or args.check or args.raise_rate):
        describe(setup, args.tenant, tables)
        return 0

    cho = Cho(args.tenant, {"provider": tx_demo.PROVIDER_URL, "benefit": tx_demo.BENEFIT_URL, "claims": tx_demo.CLAIMS_URL,
                            "terminology": args.terminology_url})
    s = tx_demo.Steps()
    if args.check:
        print(f"Checking tenant '{args.tenant}' against {args.folder}")
        check(cho, s, setup)
    elif args.raise_rate:
        load_schedule(cho, s, setup, raised=True)
    else:
        print(f"Loading {args.folder} into tenant '{args.tenant}'")
        network_id = load_network(cho, s)
        load_providers(cho, s, setup, network_id)
        load_plan(cho, s, setup, network_id)
        load_schedule(cho, s, setup)
        if tables:
            load_tables(cho, s, args.pairs, args.units)
        load_settings(cho, s)
    print(f"{s.failed} step(s) failed; see above." if s.failed else "Ready." if args.check
          else "Raised. --send puts the first rates back." if args.raise_rate else "Loaded. Now run it again with --check.")
    return 1 if s.failed else 0


if __name__ == "__main__":
    sys.exit(main())
