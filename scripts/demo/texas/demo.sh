#!/usr/bin/env bash
# demo.sh — Turn the Texas Medicaid demo on and off, and load it.
#
# The demo runs on the existing GKE demo cluster (infrastructure/gcp). Off, the
# cluster has no nodes: no VM is billed, the volumes (MongoDB, Kafka, Postgres)
# keep the data, and Google's free tier credits the zonal cluster's management
# fee. On, one e2-standard-8 node runs everything. Runbook, costs and the
# click-through script: docs/deploy/TEXAS-MEDICAID-DEMO.md.
#
#   ./scripts/demo/texas/demo.sh up        # add the node, wait for the services, apply the Texas settings
#   ./scripts/demo/texas/demo.sh connect   # port-forwards for the portal and the APIs (leave running)
#   ./scripts/demo/texas/demo.sh seed      # plans, providers, today's file drop, Texas PA clocks
#   ./scripts/demo/texas/demo.sh fresh-findings  # clear the recovery worklist, then seed (before a recording)
#   ./scripts/demo/texas/demo.sh rate-change  # load a backdated rate increase and measure it (seed undoes it)
#   ./scripts/demo/texas/demo.sh codesets  # CMS ICD-10-CM/PCS and HCPCS releases into terminology-service (seed does this)
#   ./scripts/demo/texas/demo.sh clocks    # today's Texas PA requests only, fresh (before a showing)
#   ./scripts/demo/texas/demo.sh appeals   # sample appeals, a grievance and an acknowledgment letter (seed does this)
#   ./scripts/demo/texas/demo.sh documents # 275 records on the payment dispute, and one 275 held for filing (after seed)
#   ./scripts/demo/texas/demo.sh caught [NPI]  # a claim the federal exclusion check stops: the invented flagged
#                                              # facility, or (live demos only) an NPI from today's exclusion list
#   ./scripts/demo/texas/demo.sh status    # nodes, pods and what it is costing
#   ./scripts/demo/texas/demo.sh down      # remove the node: back to near-zero cost
#
# Other commands (they use kubectl's current context; "up" sets it):
#   overlay        apply only the Texas settings (up does this): the CPCDS drop
#                  folder and shadow adjudication on claims-service, the Texas
#                  decision clock on authorization-service, service categories
#                  on benefit-plan-service, the CRD MRI documentation rule on
#                  fhir-service. Idempotent; rerun after any deploy.
#   drop [DIR]     copy one day's drop into the tenant's inbound folder and load
#                  it (DIR defaults to a freshly generated drop for today)
#
# Settings (environment), defaults match infrastructure/gcp:
#   GCP_PROJECT_ID   the demo project (required for up, down and status)
#   GKE_CLUSTER      cho-demo
#   GKE_LOCATION     us-west1-a
#   GKE_NODE_POOL    demo
#   GKE_NODE_COUNT   nodes for "up" (default 1)
#   NAMESPACE        cloudhealthoffice
#   TENANT_ID        demo
#
# Synthetic data only. The cluster trusts the public development signing key,
# so it is reached by port-forward (or behind Cloudflare Access), never openly.

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
HERE="$ROOT/scripts/demo/texas"
CLUSTER="${GKE_CLUSTER:-cho-demo}"
LOCATION="${GKE_LOCATION:-us-west1-a}"
POOL="${GKE_NODE_POOL:-demo}"
NODES="${GKE_NODE_COUNT:-1}"
NAMESPACE="${NAMESPACE:-cloudhealthoffice}"
TENANT="${TENANT_ID:-demo}"
# e2-standard-8 on-demand in us-west1, plus its 100 GB standard boot disk.
HOURLY_PER_NODE="0.28"

say()  { printf '\033[1;36m▶ %s\033[0m\n' "$*"; }
die()  { printf 'error: %s\n' "$*" >&2; exit 1; }

need() { for c in "$@"; do command -v "$c" >/dev/null || die "$c is required"; done; }

project() { [[ -n "${GCP_PROJECT_ID:-}" ]] || die "set GCP_PROJECT_ID to the demo project"; printf '%s' "$GCP_PROJECT_ID"; }

credentials() {
  need gcloud kubectl
  gcloud container clusters get-credentials "$CLUSTER" --location "$LOCATION" --project "$(project)" >/dev/null
}

cmd_status() {
  credentials
  local ready total nodes
  nodes="$(kubectl get nodes --no-headers 2>/dev/null | wc -l | tr -d ' ')"
  say "Cluster $CLUSTER ($LOCATION): $nodes node(s) running"
  if [[ "$nodes" == 0 ]]; then
    echo "  Off. Idle cost is the volumes and stored images, a few dollars a month."
    echo "  Turn it on with: $0 up"
    return 0
  fi
  total="$(kubectl get pods -n "$NAMESPACE" --no-headers 2>/dev/null | wc -l | tr -d ' ')"
  ready="$(kubectl get pods -n "$NAMESPACE" --no-headers 2>/dev/null | awk '{split($2,a,"/"); if (a[1]==a[2] && $3=="Running") n++} END {print n+0}')"
  echo "  $ready of $total pods ready in $NAMESPACE"
  echo "  Running cost: about \$$(awk -v n="$nodes" -v h="$HOURLY_PER_NODE" 'BEGIN {printf "%.2f", n*h}') an hour. Turn it off with: $0 down"
}

cmd_up() {
  credentials
  say "Adding $NODES node(s) to $POOL (about 2 minutes)"
  gcloud container clusters resize "$CLUSTER" --node-pool "$POOL" --num-nodes "$NODES" \
    --location "$LOCATION" --project "$(project)" --quiet
  kubectl wait --for=condition=Ready nodes --all --timeout=10m
  # Autopilot-style pauses scale workloads to zero instead; bring any back.
  local zero
  zero="$(kubectl get deploy -n "$NAMESPACE" -o jsonpath='{range .items[?(@.spec.replicas==0)]}{.metadata.name}{"\n"}{end}')"
  if [[ -n "$zero" ]]; then
    say "Scaling $(wc -l <<<"$zero" | tr -d ' ') stopped deployments back to 1"
    xargs -r -I{} kubectl scale deploy/{} -n "$NAMESPACE" --replicas=1 <<<"$zero"
  fi
  zero="$(kubectl get statefulset -n "$NAMESPACE" -o jsonpath='{range .items[?(@.spec.replicas==0)]}{.metadata.name}{"\n"}{end}')"
  [[ -z "$zero" ]] || xargs -r -I{} kubectl scale statefulset/{} -n "$NAMESPACE" --replicas=1 <<<"$zero"
  say "Waiting for MongoDB and Kafka"
  kubectl rollout status statefulset/mongodb -n "$NAMESPACE" --timeout=15m || true
  kubectl wait kafka/cloudhealthoffice-kafka -n kafka --for=condition=Ready --timeout=15m 2>/dev/null || true
  cmd_overlay
  say "Waiting for the services (first start after a pause takes 5 to 10 minutes)"
  local d failed=0
  for d in portal claims-service authorization-service benefit-plan-service provider-service \
           enrollment-import-service fhir-service member-service coverage-service; do
    kubectl rollout status "deploy/$d" -n "$NAMESPACE" --timeout=15m >/dev/null || { echo "  $d is not ready"; failed=1; }
  done
  cmd_status
  [[ $failed == 0 ]] || echo "Some services are not ready yet: kubectl get pods -n $NAMESPACE"
  echo "Next: '$0 connect' in its own terminal, then '$0 seed'."
}

cmd_down() {
  credentials
  say "Removing every node from $POOL. Data stays on the volumes."
  # Draining can outlast gcloud's own wait (the nightly run of Nov 23 gave up
  # while GKE was still removing the node), so start the resize without
  # waiting and count the nodes ourselves, for up to 50 minutes. The resize
  # prints no operation name with --async, so there is no operation to poll.
  local nodes i node
  # GKE's own drain honours PodDisruptionBudgets and can hold the node for an
  # hour (the nightly run of Dec 21 still had it after 50 minutes). This is
  # demo data on volumes that outlive the node, so delete the pods ourselves,
  # without eviction, before asking GKE to remove the node.
  for node in $(kubectl get nodes -o name --request-timeout=20s 2>/dev/null); do
    kubectl drain "$node" --ignore-daemonsets --delete-emptydir-data --force \
      --disable-eviction --grace-period=30 --timeout=10m >/dev/null \
      || echo "  $node did not drain cleanly; GKE will finish it" >&2
  done
  gcloud container clusters resize "$CLUSTER" --node-pool "$POOL" --num-nodes 0 \
    --location "$LOCATION" --project "$(project)" --quiet --async
  nodes=unknown
  for i in $(seq 1 100); do
    if nodes="$(kubectl get nodes --no-headers --request-timeout=20s 2>/dev/null | wc -l | tr -d ' ')" \
       && [[ "$nodes" == 0 ]]; then
      break
    fi
    sleep 30
  done
  if [[ "$nodes" != 0 ]]; then
    echo "GKE is still removing the node ($nodes left). Run '$0 status' later to confirm it is off." >&2
    return 1
  fi
  echo "Off. The VM is no longer billed; '$0 up' brings it back with the same data."
}

# strategic-merge patches: containers, env, volumes and mounts merge by name,
# so rerunning changes nothing and causes no restart. Each env entry clears
# valueFrom: where the shared manifests take a setting from a ConfigMap,
# setting "value" alone would leave both, which the API refuses.
cmd_overlay() {
  need kubectl
  say "Applying the Texas Medicaid demo settings"
  local holidays="" i=0 d
  for d in $(python3 -c "import sys; sys.path.insert(0, '$HERE'); import tx_demo; print(' '.join(tx_demo.DEMO_HOLIDAYS))"); do
    holidays+="{\"name\":\"PriorAuthDeadlines__TexasMedicaid__Holidays__$i\",\"value\":\"$d\",\"valueFrom\":null},"; i=$((i + 1))
  done
  kubectl patch deploy/authorization-service -n "$NAMESPACE" --type strategic -p "{
    \"spec\":{\"template\":{\"spec\":{\"containers\":[{\"name\":\"authorization-service\",\"env\":[
      {\"name\":\"PriorAuthDeadlines__TexasMedicaid__Tenants__0\",\"value\":\"$TENANT\",\"valueFrom\":null},
      ${holidays}
      {\"name\":\"PriorAuthDeadlines__TexasMedicaid__TimeZone\",\"value\":\"America/Chicago\",\"valueFrom\":null}]}]}}}}"
  kubectl patch deploy/claims-service -n "$NAMESPACE" --type strategic -p '{
    "spec":{"template":{"spec":{
      "volumes":[{"name":"cpcds-drops","emptyDir":{"sizeLimit":"1Gi"}}],
      "containers":[{"name":"claims-service",
        "volumeMounts":[{"name":"cpcds-drops","mountPath":"/drops"}],
        "env":[
          {"name":"CpcdsDrop__Enabled","value":"true","valueFrom":null},
          {"name":"CpcdsDrop__Store","value":"Folder","valueFrom":null},
          {"name":"CpcdsDrop__Root","value":"/drops","valueFrom":null},
          {"name":"CpcdsDrop__Interval","value":"00:00:30","valueFrom":null},
          {"name":"CpcdsDrop__QuietPeriod","value":"00:00:15","valueFrom":null},
          {"name":"Adjudication__Shadow__Enabled","value":"true","valueFrom":null},
          {"name":"Services__EnrollmentImportService","value":"http://enrollment-import-service","valueFrom":null},
          {"name":"Services__DocumentService","value":"http://document-service","valueFrom":null}]}]}}}}'
  kubectl patch deploy/benefit-plan-service -n "$NAMESPACE" --type strategic -p '{
    "spec":{"template":{"spec":{"containers":[{"name":"benefit-plan-service","env":[
      {"name":"ServiceCategoryMapping__AdminWriteEnabled","value":"true","valueFrom":null}]}]}}}}'
  # CRD on fhir-service: the plan's documentation rule for the MRI the prior
  # authorization walkthrough orders, so CRD answers with a documentation-
  # required card and coverage-information naming the DTR form. (No portal
  # link: fhir-service links only an https portal, and this one is reached
  # by port-forward.)
  kubectl patch deploy/fhir-service -n "$NAMESPACE" --type strategic -p '{
    "spec":{"template":{"spec":{"containers":[{"name":"fhir-service","env":[
      {"name":"Cms0057__Crd__DocumentationRequiredCodes__0","value":"70553","valueFrom":null}]}]}}}}'
  for d in authorization-service claims-service benefit-plan-service fhir-service; do
    kubectl rollout status "deploy/$d" -n "$NAMESPACE" --timeout=10m >/dev/null
  done
  echo "  Texas decision clock on for tenant '$TENANT'; CPCDS drop and shadow adjudication on; CRD documentation rule for 70553."
}

FORWARDS=("portal 8080" "claims-service 5001" "benefit-plan-service 5002" "provider-service 5004"
          "authorization-service 5006" "coverage-service 5012" "tenant-service 5013" "fhir-service 5023"
          "terminology-service 5030" "appeals-service 5008" "correspondence-service 5033"
          "attachment-service 5035" "document-service 5036" "provider-verification-service 5039")

cmd_connect() {
  need kubectl
  local pids=() entry svc port
  trap 'kill "${pids[@]}" 2>/dev/null || true' EXIT INT TERM
  for entry in "${FORWARDS[@]}"; do
    read -r svc port <<<"$entry"
    ( while true; do kubectl port-forward -n "$NAMESPACE" "svc/$svc" "$port:80" >/dev/null 2>&1 || true; sleep 1; done ) &
    pids+=($!)
    echo "  $svc → http://localhost:$port"
  done
  echo "Forwarding. Portal: http://localhost:8080. Ctrl-C to stop."
  wait
}

ports_open() { curl -s -o /dev/null --max-time 3 "http://localhost:5001/health/live"; }

cmd_drop() {
  need kubectl python3
  local dir="${1:-}"
  if [[ -z "$dir" ]]; then
    local out; out="$(mktemp -d)"
    python3 "$HERE/tx_demo.py" generate --out "$out"
    dir="$(find "$out" -mindepth 1 -maxdepth 1 -type d | head -1)"
  fi
  local pod
  pod="$(kubectl get pods -n "$NAMESPACE" -l app=claims-service --field-selector=status.phase=Running \
          -o jsonpath='{.items[0].metadata.name}')"
  [[ -n "$pod" ]] || die "no running claims-service pod"
  say "Dropping $(basename "$dir") into $TENANT/inbound on $pod"
  local inbound="/drops/$TENANT/inbound" f names=()
  kubectl exec -n "$NAMESPACE" "$pod" -- mkdir -p "$inbound"
  for f in "$dir"/*.csv; do
    # Upload under a dot name: the drop never reads dot files.
    kubectl cp "$f" "$NAMESPACE/$pod:$inbound/.$(basename "$f")"
    names+=("$(basename "$f")")
    echo "  $(basename "$f")"
  done
  # Release the whole drop at once, with one timestamp, so the drop's worker
  # sees every file become ready together and loads members before claims.
  kubectl exec -n "$NAMESPACE" "$pod" -- sh -c \
    'cd "$1" && shift && for f; do touch ".$f"; done && for f; do mv ".$f" "$f"; done' sh "$inbound" "${names[@]}"
  echo "  Released. Waiting for the load (the quiet period is 15 seconds):"
  sleep 20
  python3 "$HERE/tx_demo.py" drop-run --expect "${names[@]}"
}

# Opens port-forwards unless they are already open; prints the pid to stop, or nothing.
open_ports() {
  if ! ports_open; then
    cmd_connect >/dev/null 2>&1 &
    local pid=$!
    for _ in $(seq 1 30); do ports_open && break; sleep 2; done
    ports_open || die "could not reach claims-service through a port-forward"
    echo "$pid"
  fi
}

cmd_seed() {
  need python3 curl
  # A deploy since "up" resets the deployments to the shared manifests.
  cmd_overlay
  say "Opening port-forwards for this run"
  local own; own=$(open_ports)
  python3 "$HERE/tx_demo.py" setup
  cmd_drop ""
  python3 "$HERE/tx_demo.py" seed-pa
  # Sample cases for the Appeals screens and one letter; a failure here must not fail the seed.
  python3 "$HERE/tx_demo.py" seed-appeals || echo "  Appeals and the sample letter not loaded (see above). Rerun: demo.sh appeals"
  [[ -z "$own" ]] || kill "$own" 2>/dev/null || true
  # The code sets come from cms.gov; a CMS outage must not fail the seed.
  cmd_codesets || echo "  Code sets not loaded (see above); the date-of-service check answers 'unknown' until they are. Rerun: demo.sh codesets"
  say "Loaded. Follow docs/deploy/TEXAS-MEDICAID-DEMO.md for the click-through."
}

# The CMS code sets (ICD-10-CM, ICD-10-PCS, HCPCS) that claims-service checks
# each code's date of service against. Downloads from cms.gov and loads only the
# releases not already loaded, so it is quick after the first run; the data is
# kept in MongoDB across "down" and "up".
cmd_codesets() {
  need kubectl python3
  python3 -c 'import openpyxl' 2>/dev/null || die "openpyxl is required: pip install openpyxl"
  say "Loading the CMS code sets into terminology-service"
  local pf=""
  if ! curl -s -o /dev/null --max-time 3 "http://localhost:5030/"; then
    ( while true; do kubectl port-forward -n "$NAMESPACE" svc/terminology-service 5030:80 >/dev/null 2>&1 || true; sleep 1; done ) &
    pf=$!
  fi
  local rc=0
  python3 "$ROOT/scripts/terminology/load_cms_code_sets.py" --base-url http://localhost:5030 --dev-token --wait 90 || rc=$?
  [[ -z "$pf" ]] || { kill "$pf" 2>/dev/null; pkill -f "port-forward -n $NAMESPACE svc/terminology-service" 2>/dev/null || true; }
  return "$rc"
}

# The prior-authorization requests only: closes the earlier ones and opens
# today's set, received minutes ago, so no Texas clock has run out. The
# poststabilization request runs out about 40 minutes later: run this just
# before a showing or a recording.
cmd_clocks() {
  need python3 curl
  cmd_overlay
  local own; own=$(open_ports)
  python3 "$HERE/tx_demo.py" seed-pa
  [[ -z "$own" ]] || kill "$own" 2>/dev/null || true
}

# Sample appeals, a grievance and one acknowledgment letter, for the Appeals
# and Correspondence screens. Needs the claims "drop" loaded.
cmd_appeals() {
  need python3 curl
  local own; own=$(open_ports)
  local rc=0
  python3 "$HERE/tx_demo.py" seed-appeals || rc=$?
  [[ -z "$own" ]] || kill "$own" 2>/dev/null || true
  if [[ "$rc" -ne 0 ]] && command -v kubectl >/dev/null; then
    # Why a letter was refused is in the two services' own logs (synthetic data only).
    local svc
    for svc in correspondence-service document-service token-service; do
      say "Recent warnings and errors from $svc"
      kubectl logs -n "$NAMESPACE" "deploy/$svc" --since=10m --tail=400 2>/dev/null \
        | grep -iE "warn|fail|error|401|403|unauthor|forbidden|denied|token|issuer|audience" | tail -25 | cut -c1-400 || true
    done
  fi
  return "$rc"
}

# Provider records for the documents walkthrough: a 275 filed on the payment
# dispute (and linked to its claim) beside its acknowledgment letter, and a 275
# that no claim has announced, held for filing. Needs "seed" (claims, appeals).
# Each take of the walkthrough files the held one; run this again for the next.
cmd_caught() {
  need python3 curl
  local own; own=$(open_ports)
  local rc=0
  if [[ -n "${1:-}" ]]; then
    python3 "$HERE/tx_demo.py" caught-claim --npi "$1" || rc=$?
  else
    python3 "$HERE/tx_demo.py" caught-claim || rc=$?
  fi
  [[ -z "$own" ]] || kill "$own" 2>/dev/null || true
  return "$rc"
}

cmd_documents() {
  need python3 curl
  local own; own=$(open_ports)
  local rc=0
  python3 "$HERE/tx_demo.py" seed-documents || rc=$?
  [[ -z "$own" ]] || kill "$own" 2>/dev/null || true
  return "$rc"
}

# Clear the recovery worklist, then seed. A finding stays on the worklist until
# someone reviews it, and each day's sample file is a different set of claims,
# so after a few days the worklist holds findings from files no longer loaded.
# Before a recording, this leaves only what today's file produces. Deletes
# shadow findings for the demo tenant only; claims, runs and reports are kept.
# Delete the demo tenant's documents from the named collections, in whichever
# service database holds them. Only for synthetic demo data.
clear_tenant_collections() {
  local user pass list
  user="$(kubectl get secret mongodb-auth -n "$NAMESPACE" -o jsonpath='{.data.username}' | base64 -d)"
  pass="$(kubectl get secret mongodb-auth -n "$NAMESPACE" -o jsonpath='{.data.password}' | base64 -d)"
  list="$(printf "'%s'," "$@")"
  kubectl exec -n "$NAMESPACE" mongodb-0 -c mongodb -- mongosh --quiet \
    --username "$user" --password "$pass" --authenticationDatabase admin --eval "
const filter = { \$or: [{ TenantId: '$TENANT' }, { tenantId: '$TENANT' }] };
const wanted = [${list%,}];
for (const { name } of db.adminCommand({ listDatabases: 1, nameOnly: true }).databases) {
  if (['admin', 'config', 'local'].includes(name)) continue;
  const d = db.getSiblingDB(name);
  for (const c of wanted) {
    if (!d.getCollectionNames().includes(c)) continue;
    print('  deleted ' + d.getCollection(c).deleteMany(filter).deletedCount + ' from ' + name + '.' + c);
  }
}
"
}

cmd_fresh_findings() {
  need kubectl python3 curl
  say "Clearing the recovery worklist for tenant '$TENANT'"
  clear_tenant_collections ShadowFindings
  cmd_seed
}

# A retroactive rate change for the Rate change reprocessing screen: one code
# raised on the sample fee schedule, then a dry run against the paid claims.
# "seed" puts the original rates back.
cmd_rate_change() {
  need kubectl python3 curl
  # Earlier measurements stay on the Impact runs tab; clear them so a recording
  # shows only today's.
  say "Clearing earlier impact runs for tenant '$TENANT'"
  clear_tenant_collections RetroRateImpactRuns RetroRateImpactResults
  local own; own=$(open_ports)
  local rc=0
  python3 "$HERE/tx_demo.py" rate-change || rc=$?
  [[ -z "$own" ]] || kill "$own" 2>/dev/null || true
  return "$rc"
}

case "${1:-}" in
  up) cmd_up ;;
  rate-change) cmd_rate_change ;;
  fresh-findings) cmd_fresh_findings ;;
  down) cmd_down ;;
  status) cmd_status ;;
  overlay) cmd_overlay ;;
  connect) cmd_connect ;;
  drop) cmd_drop "${2:-}" ;;
  seed) cmd_seed ;;
  clocks) cmd_clocks ;;
  appeals) cmd_appeals ;;
  documents) cmd_documents ;;
  codesets) cmd_codesets ;;
  caught) cmd_caught "${2:-}" ;;
  *) sed -n '2,40p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
