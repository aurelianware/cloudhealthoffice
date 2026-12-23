# Texas Medicaid demo, on demand

Synthetic Texas Medicaid plan on the GKE demo cluster, off until someone needs
it. Runbook, costs and the 15-minute click-through:
[docs/deploy/TEXAS-MEDICAID-DEMO.md](../../../docs/deploy/TEXAS-MEDICAID-DEMO.md).

| File | What it does |
|---|---|
| `demo.sh` | `up`, `down`, `status`, `connect`, `seed`, `overlay`, `drop` against the cluster |
| `tx_demo.py` | `generate` a day's CPCDS drop, `setup` plans and providers, `seed-pa` the Texas clocks, `report`, `fhir` |
| `fixtures/` | The three synthetic benefit plans and the fee schedule |
| `plan_scale.py` | `generate` six monthly drops for 25,000 synthetic members, with planted errors and an answer key, for the claims second-look video ([runbook](../../../docs/deploy/TEXAS-MEDICAID-DEMO.md#plan-scale-run-claims-second-look-video)) |
| `fixtures/plan-scale/` | What `tx_demo.py setup --plan-scale` loads for it: the MRI's rate and its prior-authorization flag |
| `test_tx_demo.py`, `test_plan_scale.py` | `python3 -m pytest scripts/demo/texas/` |

The same steps run from GitHub: Actions → **Texas Medicaid demo (on / off)**.
