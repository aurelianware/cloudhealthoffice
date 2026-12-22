# Security One-Pager — Cloud Health Office Layer 1 Pilot

**Status as of:** October 20, 2026 (verified against `main` at `a17c9f3`; see [AUDIT/repository-verification-2026-10.md](../../AUDIT/repository-verification-2026-10.md))
**Audience:** payer CISO / security architecture review
**Scope:** CMS-0057-F Compliance Accelerator (Layer 1), founding-partner pilot

For the Aurelianware-hosted environment on Google Cloud (customer-managed keys, private cluster, Cloud Armor, IAP; written, not yet applied), see [GCP-HOSTED-HIPAA.md](../deploy/GCP-HOSTED-HIPAA.md) and the [security review readiness plan](../compliance/security-readiness/README.md). This page predates it and describes the Azure and plan-hosted paths.

This is a current-state architecture note. It is not a SOC 2 Type II, HITRUST, or pentest letter. Those artifacts are produced per pilot, not claimed as already in hand.

## What you are reviewing

A Kubernetes-native FHIR / SMART / prior-authorization / audit layer that deploys **beside** an existing core admin system. The pilot default is a **synthetic demo tenant**. Production PHI is out of scope until a BAA is signed and the adapter-status report shows Live (or Hybrid with named live resources) for the resources in play.

## Controls that exist in the repository today

| Control | How it is implemented | Evidence |
| --- | --- | --- |
| Tenant isolation | Tenant comes only from the validated token: `TenantMiddleware` answers 401 when the token carries no tenant and 403 when an `X-Tenant-ID` header disagrees with it; there is no default tenant and no header fallback. Repositories filter every query by tenant in a shared MongoDB database (database-per-tenant mode is not supported by the claim, accumulator and authorization background workers). | `src/services/shared/CloudHealthOffice.Infrastructure/Middleware/TenantMiddleware.cs`; tenant-isolation tests across services |
| AuthN / AuthZ | Every service requires a CHO token (`AddChoAuthentication`) and every endpoint is permission-gated: an endpoint with no stated permission requires the service's default read or write permission, and is refused if the service sets none. Service-to-service calls carry the calling service's own identity. External FHIR clients use SMART on FHIR via `smart-auth-service`; `fhir-service` enforces scopes and patient binding and never forwards a SMART token to CHO services. | `ChoAuthenticationExtensions`, `DefaultPermissionConvention`, `SmartCallerOutboundHandler`; per-service auth pipeline tests |
| Secrets | Azure Key Vault configuration provider; no production secrets in git; gitleaks secret scanning in CI | `AddAzureKeyVaultConfiguration`; `docs/security/CREDENTIAL-ROTATION.md`; `SECURITY.md` |
| Encryption in transit | TLS on ingress; service-mesh / cluster policy is a deployment choice | Helm / AKS path |
| Encryption at rest | Store and Key Vault managed keys on Azure deployments; field-level encryption on appeals PHI. Customer-managed key module available; not yet wired into default deployment. | appeals-service (Layer 2, already shipped) |
| PHI in telemetry | OpenTelemetry with PHI-scrubbing span processor | Infrastructure observability |
| Audit | Record access log (who read which member's record, allowed or denied) in member, authorization, provider and payment services; tenant and correlation propagation; authorization and consent services emit events | `AuditRecordAccessAttribute`, `RecordAccessAudit.cs`; access-log endpoints need `audit:read` |
| Dependency and code scanning | Dependabot + Trivy + gitleaks in GitHub Actions; CodeQL static analysis via GitHub code scanning **default setup** (actions, csharp, javascript, javascript-typescript, python, typescript; default query suite; weekly plus per-PR) | Three different locations, deliberately listed separately: **Dependabot** schedules live in `.github/dependabot.yml` (only the auto-merge step is an Action); **Trivy and gitleaks** run in `.github/workflows/security-scan.yml`; **CodeQL** is configured in repository Security settings via code scanning default setup and so appears in no workflow file — verify with `gh api repos/aurelianware/cloudhealthoffice/code-scanning/default-setup` |
| License / production use | BSL 1.1; production PHI or live operations require a commercial license | `COMMERCIAL-LICENSING.md` |

## What is explicitly not claimed

| Item | Status |
| --- | --- |
| Independent penetration test letter | Not on file. Scoped as a pilot deliverable or customer-funded exercise. |
| SOC 2 Type II / HITRUST | Not on file. |
| Production reference customer | None. |
| Tested backup / DR for a named RTO/RPO | Designed; not a completed customer DR test. |
| Consumer self-serve identity (Google / email OTP) | Not wired. Pilot identity is Entra ID / SMART issuer configured per tenant. |
| “Zero vulnerabilities” | False. Dependencies are scanned; residual findings are tracked, not advertised as zero. |

## Tenant and data-class model

1. **Synthetic (default).** Demo tenant `demo-tenant`. No PHI. Adapter mode Demo or Hybrid.
2. **Limited PHI (after BAA).** Named extract, named environment, named operators.
3. **Production PHI.** Only after BAA, security review, adapter-status Live/Hybrid for in-scope resources, and commercial license.

Adapter inventory is machine-readable:

```http
GET /fhir/r4/adapter-status
X-CHO-Adapter-Mode: Hybrid
X-CHO-Data-Class: synthetic
X-CHO-Adapter-Label: Pilot wiring in progress; source labels shown per resource.
```

## Deployment shape we will agree in week 2

- Customer-managed AKS (or equivalent Kubernetes) **or** a CHO-hosted sandbox with no PHI.
- Private cluster endpoints. No public FHIR without SMART.
- Customer identity issuer registered in `smart-auth-service`.
- Break-glass and admin access listed; standing privileged access is a finding, not a design goal.

## Open items a CISO should put on the pilot RAID log

1. Pen test / vulnerability assessment schedule and who pays.
2. Log retention (HIPAA suggests 6 years for some documentation; confirm with counsel).
3. Incident contacts and after-hours path — see [INCIDENT-AND-SUPPORT.md](INCIDENT-AND-SUPPORT.md).
4. Subprocessor list for the chosen cloud (Azure default).
5. Whether CHO staff will ever see PHI (default: no; customer operates the cluster).

## Related

- [DATA-HANDLING.md](DATA-HANDLING.md)
- [BAA-TEMPLATE.md](BAA-TEMPLATE.md)
- [docs/security/SECURITY-HARDENING.md](../security/SECURITY-HARDENING.md)
- [docs/security/open-security-testing.md](../security/open-security-testing.md): open, rerunnable automated security testing (Semgrep, IaC, image, ZAP, API fuzzing; added December 2026, report-only, not a pentest)
- [SECURITY.md](../../SECURITY.md)
