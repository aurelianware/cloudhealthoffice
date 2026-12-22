#!/usr/bin/env python3
"""SARIF helpers for open security testing (standard library only).

  sarif_tools.py merge        --output OUT.sarif IN.sarif [IN.sarif ...]
  sarif_tools.py zap          --output OUT.sarif SERVICE=zap-report.json [...]
  sarif_tools.py schemathesis --output OUT.sarif SERVICE=junit.xml [...]
  sarif_tools.py summary      RESULTS_DIR

`merge` folds several SARIF files into one run per tool, because GitHub code
scanning rejects an upload holding two runs of the same tool and category.
`zap` and `schemathesis` turn those tools' reports into SARIF so that their
findings land in the repository's code scanning alerts, which only maintainers
can list, instead of in a public log or artifact. A dynamic finding has no
source line, so it is located at the service's Program.cs and the message names
the HTTP method and path.

`summary` prints counts only (tool and severity), never finding details: on a
public repository the workflow's job summary is readable by anyone.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlsplit

SCHEMA = "https://json.schemastore.org/sarif-2.1.0.json"
DOC = "docs/security/open-security-testing.md"


def _sarif(runs: list[dict]) -> dict:
    return {"$schema": SCHEMA, "version": "2.1.0", "runs": runs}


def _write(path: str, doc: dict) -> None:
    Path(path).write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")


def _fingerprint(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def _service_location(service: str) -> dict:
    program = f"src/services/{service}/Program.cs"
    return {
        "physicalLocation": {
            "artifactLocation": {"uri": program, "uriBaseId": "%SRCROOT%"},
            "region": {"startLine": 1},
        }
    }


def _pairs(values: list[str]) -> list[tuple[str, Path]]:
    pairs = []
    for v in values:
        service, _, path = v.partition("=")
        if not service or not path:
            sys.exit(f"expected SERVICE=PATH, got {v!r}")
        pairs.append((service, Path(path)))
    return pairs


# --------------------------------------------------------------------- merge
def cmd_merge(args: argparse.Namespace) -> None:
    runs: dict[str, dict] = {}
    for p in args.inputs:
        try:
            doc = json.loads(Path(p).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"warning: skipping {p}: {exc}", file=sys.stderr)
            continue
        for run in doc.get("runs", []):
            driver = run.get("tool", {}).get("driver", {})
            key = driver.get("name", "unknown")
            target = runs.setdefault(key, {"tool": {"driver": dict(driver, rules=[])}, "results": []})
            seen = {r.get("id") for r in target["tool"]["driver"]["rules"]}
            for rule in driver.get("rules", []):
                if rule.get("id") not in seen:
                    target["tool"]["driver"]["rules"].append(rule)
                    seen.add(rule.get("id"))
            # ruleIndex points into the source run's rule list; drop it and keep ruleId.
            # The same finding in several images (a shared base layer) is kept once.
            for result in run.get("results", []):
                result.pop("ruleIndex", None)
                key = json.dumps([result.get("ruleId"), result.get("message"), result.get("locations")], sort_keys=True)
                if key in target.setdefault("_seen", set()):
                    continue
                target["_seen"].add(key)
                target["results"].append(result)
    for run in runs.values():
        run.pop("_seen", None)
    _write(args.output, _sarif(list(runs.values())))


# ----------------------------------------------------------------------- zap
ZAP_LEVEL = {"3": ("error", "8.0"), "2": ("warning", "5.5"), "1": ("note", "3.0")}


def cmd_zap(args: argparse.Namespace) -> None:
    rules: dict[str, dict] = {}
    results: list[dict] = []
    for service, path in _pairs(args.inputs):
        report = json.loads(path.read_text(encoding="utf-8"))
        for site in report.get("site", []):
            for alert in site.get("alerts", []):
                risk = str(alert.get("riskcode", "0"))
                if risk not in ZAP_LEVEL:  # informational alerts are not findings
                    continue
                level, severity = ZAP_LEVEL[risk]
                rule_id = f"zap/{alert.get('pluginid', 'unknown')}"
                name = alert.get("name") or alert.get("alert") or rule_id
                rules.setdefault(rule_id, {
                    "id": rule_id,
                    "name": name,
                    "shortDescription": {"text": name},
                    "fullDescription": {"text": _strip(alert.get("desc", name))},
                    "help": {"text": _strip(alert.get("solution", "")) or name},
                    "helpUri": f"https://www.zaproxy.org/docs/alerts/{alert.get('pluginid', '')}/",
                    "defaultConfiguration": {"level": level},
                    "properties": {
                        "security-severity": severity,
                        "tags": ["security", "dast", f"CWE-{alert.get('cweid', '')}"],
                    },
                })
                for inst in alert.get("instances", []) or [{}]:
                    method = inst.get("method", "")
                    route = urlsplit(inst.get("uri", "")).path or "/"
                    param = inst.get("param", "")
                    where = f"{method} {route}".strip() + (f" (parameter {param})" if param else "")
                    results.append({
                        "ruleId": rule_id,
                        "level": level,
                        "message": {"text": f"{name}: {service} {where}. Found by an OWASP ZAP scan of the disposable test stack; see {DOC}."},
                        "locations": [_service_location(service)],
                        "partialFingerprints": {
                            "primaryLocationLineHash": _fingerprint("zap", service, rule_id, method, route, param),
                        },
                    })
    run = {
        "tool": {"driver": {"name": "OWASP ZAP", "informationUri": "https://www.zaproxy.org/", "rules": list(rules.values())}},
        "results": results,
    }
    _write(args.output, _sarif([run]))


def _strip(text: str) -> str:
    # ZAP descriptions are small HTML fragments.
    out, depth = [], 0
    for ch in text or "":
        if ch == "<":
            depth += 1
        elif ch == ">" and depth:
            depth -= 1
            out.append(" ")
        elif not depth:
            out.append(ch)
    return " ".join("".join(out).split())


# -------------------------------------------------------------- schemathesis
FUZZ_RULES = {
    "schemathesis/ignored_auth": ("Authentication not enforced", "error", "8.0",
                                  "The operation answered successfully to a request without valid credentials."),
    "schemathesis/not_a_server_error": ("Server error on generated input", "warning", "5.0",
                                        "Generated input made the service answer 5xx: unhandled input is a robustness and possible denial-of-service weakness."),
    "schemathesis/other": ("API check failed", "warning", "4.0", "A Schemathesis check failed for this operation."),
}


FUZZ_CODES = {"ST401": "schemathesis/ignored_auth", "ST101": "schemathesis/not_a_server_error"}


def _fuzz_rule(text: str) -> str:
    for code, rule_id in FUZZ_CODES.items():
        if code in text:
            return rule_id
    t = text.lower()
    if "without authentication" in t or "ignored_auth" in t:
        return "schemathesis/ignored_auth"
    if "server error" in t or "not_a_server_error" in t:
        return "schemathesis/not_a_server_error"
    return "schemathesis/other"


def cmd_schemathesis(args: argparse.Namespace) -> None:
    used: set[str] = set()
    results: list[dict] = []
    for service, path in _pairs(args.inputs):
        root = ET.parse(path).getroot()
        for case in root.iter("testcase"):
            operation = case.get("name", "unknown operation")
            for problem in list(case.findall("failure")) + list(case.findall("error")):
                text = " ".join(filter(None, [problem.get("message"), problem.text]))
                rule_id = _fuzz_rule(text)
                used.add(rule_id)
                title, level, _, _ = FUZZ_RULES[rule_id]
                results.append({
                    "ruleId": rule_id,
                    "level": level,
                    "message": {"text": f"{title}: {service} {operation}. Found by Schemathesis against the disposable test stack; rerun with the seed in {DOC}."},
                    "locations": [_service_location(service)],
                    "partialFingerprints": {
                        "primaryLocationLineHash": _fingerprint("schemathesis", service, rule_id, operation),
                    },
                })
    rules = []
    for rule_id in sorted(used):
        title, level, severity, desc = FUZZ_RULES[rule_id]
        rules.append({
            "id": rule_id,
            "name": title,
            "shortDescription": {"text": title},
            "fullDescription": {"text": desc},
            "helpUri": "https://schemathesis.readthedocs.io/",
            "defaultConfiguration": {"level": level},
            "properties": {"security-severity": severity, "tags": ["security", "api-fuzzing"]},
        })
    run = {"tool": {"driver": {"name": "Schemathesis", "informationUri": "https://schemathesis.io/", "rules": rules}}, "results": results}
    _write(args.output, _sarif([run]))


# ------------------------------------------------------------------- summary
def cmd_summary(args: argparse.Namespace) -> None:
    root = Path(args.results)
    rows: list[tuple[str, str, int, int, int]] = []
    for sarif in sorted(root.glob("*/*.sarif")):
        try:
            doc = json.loads(sarif.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            rows.append((sarif.parent.name, sarif.name, -1, -1, -1))
            continue
        for run in doc.get("runs", []):
            driver = run.get("tool", {}).get("driver", {})
            defaults = {r.get("id"): r.get("defaultConfiguration", {}).get("level", "warning") for r in driver.get("rules", [])}
            counts = {"error": 0, "warning": 0, "note": 0}
            for res in run.get("results", []):
                level = res.get("level") or defaults.get(res.get("ruleId"), "warning")
                if level in counts:
                    counts[level] += 1
            rows.append((sarif.parent.name, driver.get("name", "unknown"), counts["error"], counts["warning"], counts["note"]))
    lines = [
        "## Open security testing",
        "",
        "Counts only. Details are in the repository's code scanning alerts (maintainers) or in your local results folder.",
        "",
        "| Suite | Tool | High (error) | Medium (warning) | Low (note) |",
        "| --- | --- | ---: | ---: | ---: |",
    ]
    if not rows:
        lines.append("| (none) | no SARIF produced | | | |")
    for suite, tool, e, w, n in rows:
        if e < 0:
            lines.append(f"| {suite} | {tool} (unreadable) | | | |")
        else:
            lines.append(f"| {suite} | {tool} | {e} | {w} | {n} |")
    lines += ["", f"Method, scope and limits: `{DOC}`. Not an independent penetration test.", ""]
    text = "\n".join(lines)
    print(text)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(text + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name, fn in (("merge", cmd_merge), ("zap", cmd_zap), ("schemathesis", cmd_schemathesis)):
        p = sub.add_parser(name)
        p.add_argument("--output", required=True)
        p.add_argument("inputs", nargs="+")
        p.set_defaults(fn=fn)
    p = sub.add_parser("summary")
    p.add_argument("results")
    p.set_defaults(fn=cmd_summary)
    args = parser.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
