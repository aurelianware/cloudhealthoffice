# Open security testing tools

Scripts for the method in
[docs/security/open-security-testing.md](../../docs/security/open-security-testing.md).

- `run.sh`: runs the suites (`sast`, `iac`, `images`, `dast`, `fuzz`, `all`).
- `compose.yml`: the disposable, loopback-only stack the dynamic suites scan.
- `sarif_tools.py`: turns ZAP and Schemathesis reports into SARIF, merges SARIF, prints counts.
- `ai_triage.py`: optional local triage of the results with Claude.

Results describe unfixed weaknesses. Keep them private and report anything real
to security@cloudhealthoffice.com.
