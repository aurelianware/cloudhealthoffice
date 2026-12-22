#!/usr/bin/env bash
# Open security testing for Cloud Health Office.
#
#   tools/open-security-testing/run.sh <suite> [<suite> ...]
#
# Suites:
#   sast    Semgrep static analysis of the source tree
#   iac     Trivy misconfiguration scan of Kubernetes, Helm, Terraform and Dockerfiles
#   images  Build the target service images, scan them with Trivy, write SBOMs
#   dast    Start the disposable stack, run OWASP ZAP API scans against it
#   fuzz    Start the disposable stack, run Schemathesis API fuzzing against it
#   all     Every suite above, in that order
#
# Results go to $CHO_OST_OUT (default: ./open-security-testing-results), one
# folder per suite, as SARIF plus each tool's raw report. Those files describe
# unfixed weaknesses: keep them private. Never commit them or attach them to a
# public issue. Report anything real to security@cloudhealthoffice.com.
#
# Needs: bash, Docker (with compose v2), openssl and python3. Every scanner runs
# from a container image pinned by digest below, so a rerun uses the same tool
# versions as CI. The dynamic suites take no target URL on purpose: they only
# ever scan the stack in compose.yml, which this script builds from the current
# checkout and binds to 127.0.0.1.
#
# Method, scope and limits: docs/security/open-security-testing.md

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
OUT="${CHO_OST_OUT:-$PWD/open-security-testing-results}"
COMPOSE=(docker compose --project-directory "$HERE" -f "$HERE/compose.yml")

# Scanner images, pinned by digest (multi-arch index). Bump deliberately and
# record the change in docs/security/open-security-testing.md.
SEMGREP_IMAGE="semgrep/semgrep:1.190.0@sha256:7addb2e70ff1a67e571b3b5ace219c6148b3cb0ba533008a6e1cf5d6ef164402"
TRIVY_IMAGE="ghcr.io/aquasecurity/trivy:0.70.0@sha256:be1190afcb28352bfddc4ddeb71470835d16462af68d310f9f4bca710961a41e"
ZAP_IMAGE="ghcr.io/zaproxy/zaproxy:2.16.1@sha256:7840969c7c9fead565bf9734b12f49f6886db90b1d35b1f74d79710bbd081dab"
SCHEMATHESIS_IMAGE="schemathesis/schemathesis:4.36.5@sha256:99257264f68626e01d55a07478fc8a58f4f6a4a09d1899c1ddc5a98fb3239ba4"

# Semgrep rule packs from the public registry.
SEMGREP_CONFIGS=(p/csharp p/javascript p/typescript p/python p/dockerfile p/github-actions)

# The services the dynamic suites scan: name, loopback port, auth mode.
# "token" calls carry a development TenantAdmin token for a synthetic tenant;
# "none" scans the service unauthenticated (fhir-service expects SMART tokens
# from an issuer this stack does not run, so the scan tests that it refuses).
TARGETS=(
  "claims-service 5001 token"
  "member-service 5003 token"
  "authorization-service 5005 token"
  "fhir-service 5023 none"
)

ZAP_MAX_SCAN_MINUTES="${CHO_OST_ZAP_MINUTES:-15}"
FUZZ_MAX_SECONDS="${CHO_OST_FUZZ_SECONDS:-300}"
FUZZ_SEED="${CHO_OST_FUZZ_SEED:-20261222}"
SYNTHETIC_TENANT="cho-open-testing"

STACK_STARTED=0

log() { printf '\n==> %s\n' "$*" >&2; }
as_me=(--user "$(id -u):$(id -g)" -e HOME=/tmp)

suite_dir() { mkdir -p "$OUT/$1"; chmod 0777 "$OUT/$1"; printf '%s' "$OUT/$1"; }

run_sast() {
  local dir; dir="$(suite_dir sast)"
  log "Semgrep: ${SEMGREP_CONFIGS[*]}"
  local configs=()
  for c in "${SEMGREP_CONFIGS[@]}"; do configs+=(--config "$c"); done
  # Findings never fail this step; they are reported, not gated (see docs).
  # Semgrep prints every finding to stdout. On a public repository the CI log
  # is public, so stdout goes to a file in the (private) results folder.
  docker run --rm "${as_me[@]}" -v "$REPO:/src:ro" -v "$dir:/out" -w /src "$SEMGREP_IMAGE" \
    semgrep scan "${configs[@]}" --metrics=off --disable-version-check \
      --exclude node_modules --exclude 'docs/archive' --exclude '**/bin' --exclude '**/obj' \
      --sarif-output /out/semgrep.sarif >"$dir/semgrep.log"
}

run_iac() {
  local dir; dir="$(suite_dir iac)"
  log "Trivy misconfiguration scan (Kubernetes, Helm, Terraform, Dockerfile)"
  docker run --rm "${as_me[@]}" -e TRIVY_CACHE_DIR=/tmp/trivy-cache \
    -v "$REPO:/src:ro" -v "$dir:/out" -w /src "$TRIVY_IMAGE" \
    config --quiet --exit-code 0 --severity CRITICAL,HIGH,MEDIUM \
      --ignorefile /src/.trivyignore.yaml \
      --skip-dirs '**/node_modules' --skip-dirs 'docs/archive' \
      --format sarif --output /out/trivy-config.sarif .
}

build_stack() {
  log "Building the target service images from this checkout"
  "${COMPOSE[@]}" build
}

run_images() {
  local dir; dir="$(suite_dir images)"
  build_stack
  local sarifs=()
  for t in "${TARGETS[@]}"; do
    read -r name _ _ <<<"$t"
    local image="cho-open-testing/$name:local"
    log "Trivy image scan: $image"
    docker run --rm -e TRIVY_CACHE_DIR=/tmp/trivy-cache \
      -v /var/run/docker.sock:/var/run/docker.sock:ro -v "$REPO:/src:ro" -v "$dir:/out" "$TRIVY_IMAGE" \
      image --quiet --exit-code 0 --severity CRITICAL,HIGH --ignore-unfixed \
        --ignorefile /src/.trivyignore.yaml \
        --format sarif --output "/out/$name.trivy.sarif" "$image"
    log "SBOM (CycloneDX): $image"
    docker run --rm -e TRIVY_CACHE_DIR=/tmp/trivy-cache \
      -v /var/run/docker.sock:/var/run/docker.sock:ro -v "$dir:/out" "$TRIVY_IMAGE" \
      image --quiet --format cyclonedx --output "/out/$name.cdx.json" "$image"
    sarifs+=("$dir/$name.trivy.sarif")
  done
  # One SARIF run per tool: GitHub code scanning rejects an upload that holds
  # several runs of the same tool under one category.
  python3 "$HERE/sarif_tools.py" merge --output "$dir/trivy-images.sarif" "${sarifs[@]}"
  rm -f "${sarifs[@]}"
}

stack_up() {
  if (( STACK_STARTED )); then return; fi
  build_stack
  log "Starting the disposable stack on 127.0.0.1"
  "${COMPOSE[@]}" up --detach --wait --wait-timeout 600 || {
    "${COMPOSE[@]}" ps >&2 || true
    "${COMPOSE[@]}" logs --no-color --tail 80 >&2 || true
    echo "::error::The disposable target stack did not become healthy." >&2
    exit 3
  }
  STACK_STARTED=1
  trap stack_down EXIT
}

stack_down() {
  # Service logs can mention routes and inputs the scans used: keep them in the
  # private results folder, not the CI log.
  "${COMPOSE[@]}" logs --no-color >"$OUT/stack.log" 2>&1 || true
  log "Removing the disposable stack and its data"
  "${COMPOSE[@]}" down --volumes --remove-orphans >&2 || true
}

wait_for_schema() {
  local name="$1" port="$2" code=000
  for _ in $(seq 1 60); do
    code="$(curl -sS -o /dev/null -w '%{http_code}' "http://127.0.0.1:$port/swagger/v1/swagger.json" || true)"
    if [[ "$code" == 200 ]]; then return 0; fi
    # A 5xx will not clear by waiting: the service could not build its document.
    if [[ "$code" == 5* ]]; then break; fi
    sleep 2
  done
  echo "::warning::No OpenAPI document from $name (HTTP $code); skipping that service. Its container log is in the results folder." >&2
  # Say why the document failed to build: a Swashbuckle error names the
  # controller or type, which is public source, not a finding.
  "${COMPOSE[@]}" logs --no-color "$name" 2>/dev/null \
    | grep -oE '(Swashbuckle[A-Za-z.]*Exception|SwaggerGeneratorException|InvalidOperationException)[^|]{0,300}' \
    | head -n 3 >&2 || true
  return 1
}

dev_token() {
  "$REPO/scripts/dev-token.sh" --tenant "$SYNTHETIC_TENANT" --hours 2
}

run_dast() {
  local dir; dir="$(suite_dir dast)"
  stack_up
  local token; token="$(dev_token)"
  local reports=()
  for t in "${TARGETS[@]}"; do
    read -r name port auth <<<"$t"
    wait_for_schema "$name" "$port" || continue
    log "OWASP ZAP API scan: $name ($auth)"
    local env_args=()
    if [[ "$auth" == token ]]; then
      env_args=(-e ZAP_AUTH_HEADER=Authorization -e "ZAP_AUTH_HEADER_VALUE=Bearer $token" -e ZAP_AUTH_HEADER_SITE=127.0.0.1)
    fi
    local rc=0
    # --network host so ZAP reaches the loopback-bound stack. Exit codes:
    # 0 clean, 1 at least one FAIL, 2 at least one WARN, 3 ZAP itself failed.
    # ZAP prints each alert and URL, so its output goes to the private results
    # folder, not to the (public) CI log.
    # ZAP's own proxy listens on the host network too: give each scan its own port.
    docker run --rm --network host "${env_args[@]}" -v "$dir:/zap/wrk:rw" "$ZAP_IMAGE" \
      zap-api-scan.py -t "http://127.0.0.1:$port/swagger/v1/swagger.json" -f openapi -P "$((port + 10000))" \
        -J "$name.zap.json" -I \
        -z "-config scanner.maxScanDurationInMins=$ZAP_MAX_SCAN_MINUTES -config scanner.maxRuleDurationInMins=3" \
      >"$dir/$name.zap.log" 2>&1 || rc=$?
    echo "ZAP finished $name with exit code $rc (0 clean, 1 fail, 2 warn, 3 error)." >&2
    if (( rc == 3 )); then
      echo "::warning::ZAP could not complete the scan of $name." >&2
      # Startup errors carry no findings; show the end of the log to diagnose.
      grep -vE '^(WARN|FAIL|PASS|INFO|IGNORE)|https?:' "$dir/$name.zap.log" | tail -n 15 >&2 || true
      continue
    fi
    [[ -f "$dir/$name.zap.json" ]] && reports+=("$name=$dir/$name.zap.json")
  done
  if (( ${#reports[@]} )); then
    python3 "$HERE/sarif_tools.py" zap --output "$dir/zap.sarif" "${reports[@]}"
  fi
}

run_fuzz() {
  local dir; dir="$(suite_dir fuzz)"
  stack_up
  local token; token="$(dev_token)"
  local reports=()
  for t in "${TARGETS[@]}"; do
    read -r name port auth <<<"$t"
    wait_for_schema "$name" "$port" || continue
    log "Schemathesis: $name ($auth, ${FUZZ_MAX_SECONDS}s, seed $FUZZ_SEED)"
    local hdr=()
    [[ "$auth" == token ]] && hdr=(-H "Authorization: Bearer $token")
    # A failing check exits non-zero; that is a finding, not a broken run.
    # Its console output names failing operations, so it goes to the private
    # results folder rather than the (public) CI log.
    docker run --rm --network host "${as_me[@]}" -v "$dir:/out" "$SCHEMATHESIS_IMAGE" \
      run "http://127.0.0.1:$port/swagger/v1/swagger.json" "${hdr[@]}" \
        --checks not_a_server_error,ignored_auth \
        --phases examples,coverage,fuzzing \
        --max-examples 25 --max-time "$FUZZ_MAX_SECONDS" --seed "$FUZZ_SEED" \
        --request-timeout 10 --workers 4 --no-color \
        --report json --report-json-path "/out/$name.schemathesis.json" \
      >"$dir/$name.schemathesis.log" 2>&1 || true
    [[ -f "$dir/$name.schemathesis.json" ]] && reports+=("$name=$dir/$name.schemathesis.json")
  done
  if (( ${#reports[@]} )); then
    python3 "$HERE/sarif_tools.py" schemathesis --output "$dir/schemathesis.sarif" "${reports[@]}"
  fi
}

main() {
  if (( $# == 0 )); then sed -n '2,24p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 2; fi
  local suites=("$@")
  [[ "${suites[0]}" == all ]] && suites=(sast iac images dast fuzz)
  mkdir -p "$OUT"
  for s in "${suites[@]}"; do
    case "$s" in
      sast|iac|images|dast|fuzz) "run_$s" ;;
      *) echo "unknown suite: $s" >&2; exit 2 ;;
    esac
  done
  python3 "$HERE/sarif_tools.py" summary "$OUT"
}

main "$@"
