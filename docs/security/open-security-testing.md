# Open Security Testing

**Status:** automated, report-only. Added December 2026. Findings are triaged by
the maintainers; no scan in this method gates a merge yet (see
[Gating plan](#gating-plan)).

This is the method Cloud Health Office uses to test its own code, configuration
and running services with widely used open-source security tools, in a way
anyone can rerun from this repository and get the same tool versions, scope and
settings as CI.

> **This is not a penetration test.** It is automated testing that CHO runs on
> itself. It does not replace an independent, third-party penetration test or a
> SOC 2 examination, and no result here should be presented as one. Its job is
> to find and fix the findings that automated tools can find, so that the
> independent test can spend its time on what they can't. See
> [THIRD-PARTY-AUDIT-PROCESS.md](THIRD-PARTY-AUDIT-PROCESS.md).

## How it fits with CHO's other security checks

| Layer | What it covers | Where |
| --- | --- | --- |
| Secret scanning | gitleaks over the tree and history | `.github/workflows/security-scan.yml` |
| Dependency scanning | npm audit, NuGet vulnerable packages, Trivy filesystem scan, Dependabot, Dependency Review | `security-scan.yml`, `dependency-review.yml`, `.github/dependabot.yml` |
| CodeQL | GitHub code scanning default setup | Repository settings (no workflow file) |
| Authorization abuse cases | Tenant, member, provider and role isolation through real service processes | [Open Security Challenge](../security-challenge/README.md) |
| **Open security testing (this page)** | Semgrep, IaC misconfiguration, container images and SBOMs, OWASP ZAP API scans, API fuzzing | `.github/workflows/open-security-testing*.yml`, `tools/open-security-testing/` |
| Independent penetration test | Human-led testing of a deployed environment, signed letter | Not yet performed; see [THIRD-PARTY-AUDIT-PROCESS.md](THIRD-PARTY-AUDIT-PROCESS.md) |

## Scope

### What is tested

| Suite | Tool | Target | Runs |
| --- | --- | --- | --- |
| `sast` | Semgrep (registry packs `p/csharp`, `p/javascript`, `p/typescript`, `p/python`, `p/dockerfile`, `p/github-actions`) | The whole source tree, minus `node_modules` and `docs/archive` | Every pull request, every push to `main`, weekly |
| `iac` | Trivy `config`, honouring the reviewed exceptions in `.trivyignore.yaml` | Kubernetes manifests, Helm charts, Terraform, Dockerfiles | Every pull request, every push to `main`, weekly |
| `images` | Trivy `image`, plus a CycloneDX SBOM per image | Images for claims, member, authorization and FHIR services, built from the commit under test | Weekly, on demand, and on pull requests that touch those services or this tooling |
| `dast` | OWASP ZAP API scan (passive and active rules, driven by each service's OpenAPI document) | The disposable stack below | Same as `images` |
| `fuzz` | Schemathesis (`not_a_server_error`, `ignored_auth`) | The disposable stack below | Same as `images` |

The four runtime targets were chosen because they hold the most sensitive
data and decisions (claims, members, prior authorizations) and front the public
FHIR APIs. Other services can be added to `TARGETS` in
`tools/open-security-testing/run.sh` and to `compose.yml`.

### The disposable stack, and the only thing the dynamic scans touch

`tools/open-security-testing/compose.yml` builds the target services from the
checkout being tested and starts them with a throwaway MongoDB:

- Bound to `127.0.0.1` only. Nothing listens on another interface.
- Synthetic data only. Scans create their own records; the database lives in
  memory and is removed with the stack at the end of the run.
- Every downstream service URL points at a closed loopback port, and Kafka and
  telemetry export are off, so a scan cannot reach any other system.
- `ASPNETCORE_ENVIRONMENT=Development`, so each service publishes its OpenAPI
  document and trusts the repository's **public development signing key**.
  Authenticated scans use a `TenantAdmin` token for the synthetic tenant
  `cho-open-testing`, minted by `scripts/dev-token.sh`. Services refuse that key
  on every non-Development host, which is also why this stack must never be
  exposed beyond loopback.
- `fhir-service` is scanned without credentials. It expects SMART tokens from
  an issuer the stack does not run, so the scan checks that it refuses.

**Rules of engagement.** No script in this method accepts a target URL or host.
Do not modify it to point at a hosted, shared, demo or production environment,
or at any system CHO does not own. Testing a deployed environment is the
independent penetration test's job, under a written scope and authorization.

### What is not tested

- Any deployed environment: the hosted GKE environment, `demo.cloudhealthoffice.com`,
  Cloudflare, Cloud Armor, IAP, ingress, TLS, DNS, or a plan's own cluster.
- Production identity: Entra ID or another customer issuer, `smart-auth-service`
  flows, token-service key custody, workload identity.
- Runtime network policy, service mesh mTLS and Kubernetes RBAC as applied.
  The `iac` suite checks the manifests, not a running cluster.
- The other services, the portals and the marketing site (only their source is
  covered, by `sast`).
- Business-logic and authorization abuse cases. Those are the
  [Open Security Challenge](../security-challenge/README.md)'s job.
- Denial of service, social engineering, physical security.

## Rerun it yourself

Requirements: Docker with Compose v2, bash, openssl, python3. Every scanner runs
from a container image pinned by digest, so no scanner needs installing.

```sh
git clone https://github.com/aurelianware/cloudhealthoffice
cd cloudhealthoffice
tools/open-security-testing/run.sh all            # or any of: sast iac images dast fuzz
```

Results land in `./open-security-testing-results/<suite>/` (change with
`CHO_OST_OUT`) as SARIF, plus SBOMs for `images`. A counts-only summary prints
at the end. Settings:

| Variable | Default | Meaning |
| --- | --- | --- |
| `CHO_OST_OUT` | `./open-security-testing-results` | Results folder |
| `CHO_OST_ZAP_MINUTES` | `15` | Active scan time limit per service |
| `CHO_OST_FUZZ_SECONDS` | `300` | Fuzzing time budget per service |
| `CHO_OST_FUZZ_SEED` | `20261222` | Schemathesis seed, so a run can be repeated |

The runtime suites take 30 to 60 minutes, most of it building images and the
active ZAP scans. The stack is removed when the script exits.

## Where results go, and what is published

The method is public. Unfixed findings are not.

- **In CI**, every suite writes SARIF and uploads it to GitHub code scanning
  under the category `open-security-testing/<suite>`. GitHub lists a
  repository's code scanning alerts only for people with write access
  ([GitHub docs](https://docs.github.com/en/code-security/how-tos/manage-security-alerts/manage-code-scanning-alerts/assess-alerts)).
  Anyone who can read the repository does see an alert as an annotation on a
  pull request when it falls on a line that pull request changes, so a fix for
  a sensitive finding is best reviewed before the alert is uploaded from it.
  The job summary, which anyone can read, shows counts by tool and severity only.
- **Scanner console output stays out of the CI log.** Semgrep, ZAP and
  Schemathesis print findings as they go, so `run.sh` sends their output to
  log files in the results folder, which CI does not upload.
- **No raw reports are uploaded as workflow artifacts**, because artifacts on a
  public repository can be downloaded by anyone signed in to GitHub. The one
  exception is the image SBOMs, which list components and versions, not
  findings.
- **Local reruns** keep everything in the results folder on your machine. Treat
  it as private. If you find something real, report it to
  `security@cloudhealthoffice.com` as described in [SECURITY.md](../../SECURITY.md);
  do not open a public issue.
- **After a fix ships**, a finding can be described publicly, the same way the
  Open Security Challenge publishes reviewed evidence.

Reviewed exceptions are not counted as open findings: Trivy reads
`.trivyignore.yaml` (each entry's reason is recorded there or in
[DEPENDENCY-AUDIT-EXCEPTIONS.md](DEPENDENCY-AUDIT-EXCEPTIONS.md)), and a
commented `nosemgrep` suppression in source is carried into the SARIF as a
suppression and left out of the counts.

Operations that are anonymous by design are published as such, not suppressed.
A service's OpenAPI document puts the bearer requirement on each operation and
leaves it off actions marked `[AllowAnonymous]`
(`ChoBearerSecurityRequirementFilter`), so `ignored_auth` only retries the
operations that must refuse a caller without a token. Reviewed anonymous
operations in the scanned services:

| Service | Operation | Why it is anonymous |
| --- | --- | --- |
| authorization-service | `GET /api/authorizations/backend-status` | Readiness and mode check. An anonymous caller gets `{"status": "ok"}` or `"misconfigured"` only; mode and backend go to authenticated callers. Covered by `BackendStatus_Anonymous_IsStatusOnly`. |

A new `[AllowAnonymous]` action in authorization-service fails
`SwaggerDocument_RequiresBearer_ExceptOnAnonymousOperations` until it is added
to that test and this table with its reason.

Dynamic findings have no source line, so their alerts are placed at the
service's `Program.cs` and the alert message names the HTTP method, route and
parameter.

## AI-assisted triage (optional)

`tools/open-security-testing/ai_triage.py` sends the findings from a results
folder to Claude, with a few lines of source around each static finding, and
writes `ai-triage.md` next to them: likely real, likely false positive or needs a
human, with a reason, plus a short list of what to fix first.

```sh
pip install --upgrade anthropic
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
python3 tools/open-security-testing/ai_triage.py open-security-testing-results
```

- It is advisory. A person confirms every verdict before an alert is dismissed
  or a fix is skipped.
- It runs locally, not in CI, so the project holds no API key for it.
- What is sent: rule ids, severities, messages, file paths and short excerpts of
  this public repository's source. Run it only on results from the disposable
  synthetic stack.
- The default model is `claude-opus-5-6` (set `CHO_TRIAGE_MODEL` to change it).
  That model requires an organization with 30-day data retention; under zero
  data retention, use `claude-opus-5-5`.

## Gating plan

Nothing here fails a pull request today, because a first baseline has to be
triaged before a gate means anything. The plan:

1. Triage the first full run: fix, or dismiss in code scanning with a written
   reason. Record accepted risks the same way as
   [DEPENDENCY-AUDIT-EXCEPTIONS.md](DEPENDENCY-AUDIT-EXCEPTIONS.md).
2. Add the static checks (`Semgrep static analysis`, `Kubernetes, Helm, Terraform
   and Dockerfile checks`) to the `main` ruleset as required, with a code
   scanning merge protection rule for new High and Critical alerts.
3. Once the runtime suite is stable, fail it on any High ZAP alert and any
   `ignored_auth` or `not_a_server_error` failure.

## Tool versions

Pinned in `tools/open-security-testing/run.sh` by digest. Change them there, on
purpose, and note the change here.

| Tool | Version |
| --- | --- |
| Semgrep | 1.190.0 |
| Trivy | 0.70.0 (same version as `security-scan.yml`) |
| OWASP ZAP | 2.16.1 |
| Schemathesis | 4.36.5 |

## Handing off to the independent penetration test

Give the testing firm this page, the latest counts and the list of open and
dismissed code scanning alerts. Ask them to treat automated coverage as done and
to focus on the deployed environment, identity and token handling, tenant
isolation under real configuration, and business logic. Their signed letter is
the artifact for health plan security reviews; this method is the evidence of
how CHO keeps the easy findings out between tests.
