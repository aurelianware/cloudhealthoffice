# Paid-claims accuracy test

These scripts test how well Cloud Health Office's (CHO's) paid-claims checks find errors in claims another system already paid. They plant known errors in CMS's synthetic Medicare claims, then score what CHO found against the answer key.

**Status: the scripts are written and tested on made-up files. The test has not been run, and there is no score.**

Every claim is synthetic and every error is planted by the people who make CHO. Rates are made up. A result says how CHO did on this file. It says nothing about what a real plan would find or save.

## What it plants

300 each of 16 error types (`layout.py`), including three CHO has no check for today: the same line twice in one claim, a new-patient visit for an established patient, and a follow-up visit inside a surgery's included days. They stay in so the score shows the gaps.

A planted claim breaks one rule only. No person has two errors on one day. Claims that already look odd in CMS's file are listed before planting, by the ordinary definitions, and counted on their own.

## Owner's decisions

An official run stops until the owner fills in `decisions.json` (start from `fixtures/decisions.example.json`):

| Decision | Why it waits |
|---|---|
| `error_list_approved_on` | The error list can't change once a run is scored |
| `publish_first_score_whatever_it_says` | Must be `true` before the run, or a poor score could be quietly dropped |
| `cms_code_license_accepted_by` | Three CMS downloads carry CPT codes, and CMS asks whoever downloads them to accept the American Medical Association's license. The scripts never download, copy or commit them |

A rehearsal needs none of these. Without the three licensed files it leaves out the three error types that need them and says it can't be published.

## Files

| Script | What it does |
|---|---|
| `plant.py inspect` | Counts what the CMS file holds in the test's dates. Run this first: the plan's counts come from CMS's guide, not the file |
| `plant.py plant` | Samples people, plants the errors, writes the files for CHO and the answer key |
| `verify.py` | Rechecks every claim against the key from the written files alone. `plant.py` runs it and refuses files that fail |
| `load.py` | Loads the test plan into a CHO tenant made for it, and checks it is there |
| `score.py` | Scores a finished CHO run |
| `make_test_files.py` | Small made-up files in the CMS layouts, to try all this with no download |

`plant.py` writes:

- `cho/drop`: members, coverages, claims and authorizations, in the layout CHO's daily drop reads.
- `cho/setup`: benefit plan, provider list, fee schedule, and the raised fee schedule for part two when a code suits it.
- `key`: the answers. **Never copy this folder to the CHO server.**
- `fingerprints.json`: SHA-256 of every file, the seed and the script versions. Publish it before the run.

## Try it

```bash
cd scripts/accuracy/paid-claims
python3 make_test_files.py /tmp/cms
python3 plant.py plant --cms /tmp/cms --out /tmp/files --rehearsal --seed 7 --claims 2000 --per-type 20 \
  --pairs /tmp/cms/pairs.txt --units /tmp/cms/units.csv --follow-up-days /tmp/cms/follow-up-days.csv
python3 -m pytest .
```

With the CMS files, download them with `scripts/demo/gcp/fetch-cms-synthetic.sh` and pass that folder as `--cms`.

## Before a run

1. The fix for old rates staying in use after a new fee schedule loads must be merged and deployed.
2. Connect to the demo cluster with `scripts/demo/texas/demo.sh connect`, left running. The cluster needs the settings `demo.sh overlay` applies and the code sets `demo.sh codesets` loads. Run those two without `TENANT_ID` set: the overlay would point the Texas demo's clock at the test tenant.
3. Turn on the check for plan-flagged authorizations. It is off by default, it is one setting for every tenant on the cluster, and the results page says it was turned on:

   ```bash
   kubectl set env deploy/claims-service -n cloudhealthoffice ClaimsAdjudication__PriorAuth__UsePlanFlaggedCodes=true
   # Put it back after the run:
   kubectl set env deploy/claims-service -n cloudhealthoffice ClaimsAdjudication__PriorAuth__UsePlanFlaggedCodes-
   ```

   Leave the other settings at their defaults: exact repeats deny, near repeats hold, bundling holds, 365-day filing limit, code validity reports.
4. Load the test plan into a tenant of its own, and check it:

   ```bash
   export TENANT_ID=accuracy-rehearsal-1
   python3 load.py /tmp/files --tenant $TENANT_ID            # says what it would load, contacts nothing
   python3 load.py /tmp/files --tenant $TENANT_ID --send
   python3 load.py /tmp/files --tenant $TENANT_ID --check    # must end with "Ready."
   ```

   With the CMS edit tables, add `--pairs`, `--units` and `--decisions` to `--send`. It takes only the files the errors were planted from, and only once the owner has accepted their license. They load as the quarter that starts October 2025, because unit limits carry no dates of their own.
5. Load the claims, then start the run with the batch id the load prints:

   ```bash
   ../../demo/texas/demo.sh drop /tmp/files/cho/drop
   TOKEN=$(python3 ../../demo/gcp/cho_demo.py token)
   curl -H "Authorization: Bearer $TOKEN" "http://localhost:5001/api/v1/claims/import/cpcds/drops?limit=1"      # importBatchId, and nothing rejected
   curl -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" -d '{"importBatchId":"BATCH","background":true}' \
     http://localhost:5001/api/v1/claims/shadow-adjudication/runs
   ```

6. Rehearse on 1,000 claims with another seed first. Fix only the scripts and the setup, never CHO's checks. Use a new tenant for each set of files: earlier claims would count as history.

`load.py` has only run against a stand-in for CHO, so expect the first rehearsal to find something in it.

## Score a run

Run the paid-claims checks on the whole import batch as a background run, then:

```bash
curl -H "Authorization: Bearer $TOKEN" "$CLAIMS_URL/api/v1/claims/shadow-adjudication/runs/$RUN" > run.json
curl -H "Authorization: Bearer $TOKEN" "$CLAIMS_URL/api/v1/claims/shadow-adjudication/runs/$RUN/discrepancies.csv?includeUndecided=true" > discrepancies.csv
python3 score.py FILES --run run.json --results discrepancies.csv --out results
```

`score.py` refuses a run that failed, skipped or left out any claim, and a key that changed since its fingerprint. It explains how each claim is counted at the top of the file. "Held" is shown beside "caught" and never added to it.

## Choices worth knowing

- **Dates:** claims from October 2021 to September 2022 move forward exactly four years. That is one diagnosis-code year (October 2025 to September 2026), inside the code sets CHO loads, and all of it is past.
- **Repeats** always arrive 5 to 45 days after the original, so only the later copy counts as the error. Flagging the original is a wrong flag.
- **Added claims:** a repeat, a surgery before a follow-up visit, or an earlier visit before a new-patient visit is added to the sample. The key marks the correct ones as set-up.
- **Added codes:** the bundled code, the ended supply codes and the surgeries aren't in CMS's file. The key says which claims have them.
- **Ended supply codes** are planted on days from January 2026. CHO's first supply code release starts then, and it answers "unknown" for an earlier day, so it can't check supply codes on October to December 2025 claims. The results page says so.
- **Rate change:** needs a code on fewer than 1,900 claims, because one measure reads at most 2,000. `plant.py` says in `key/summary.json` when no code fits.
