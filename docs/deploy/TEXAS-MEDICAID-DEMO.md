# Texas Medicaid demo, on demand

A Texas Medicaid shaped demo of Cloud Health Office that is off (and nearly
free) until someone needs it. One command, or one button in GitHub, turns it
on; the same turns it off. It shows three things a Texas Medicaid managed care
plan cares about:

1. **The daily file drop.** The plan's core sends CPCDS extracts (members,
   coverage, medical and pharmacy claims, UM authorizations). CHO loads them
   without anyone calling an API ([PR #1860](https://github.com/aurelianware/cloudhealthoffice/pull/1860),
   [#1867](https://github.com/aurelianware/cloudhealthoffice/pull/1867)).
2. **The CMS-0057-F APIs served from that drop.** Patient Access and Provider
   Access read the loaded claims as CARIN Blue Button ExplanationOfBenefits;
   the Prior Authorization API reads the loaded authorizations.
3. **Shadow adjudication.** CHO re-adjudicates every loaded claim and compares
   its answer with the core's, so the plan sees where its core paid more or
   less than its own fee schedule says.
4. **The Texas prior-authorization clocks.** Requests run on Tex. Gov't Code
   ch. 540 deadlines (1 hour, 72 hours, 1 business day, 3 business days), the
   earlier of the Texas and federal clock wins ([PR #1863](https://github.com/aurelianware/cloudhealthoffice/pull/1863)).

> **Synthetic data only.** The plan is "Sample Texas Community Health Plan
> (synthetic)". Every member, NPI, address and amount is invented; the NPIs
> sit below the range NPPES issues from, so none belongs to a real provider.
> The fee schedule is not TMHP's. The cluster trusts the public development
> signing key, so it is reached by port-forward or behind Cloudflare Access,
> never openly.

## What it costs

The demo reuses the GKE demo cluster from [GCP-DEMO.md](GCP-DEMO.md). "Off"
means the node pool has no nodes.

| State | What is billed | Roughly |
|---|---|---|
| Off | The volumes that hold the data (MongoDB, Kafka, Postgres, about 70 to 90 GB of standard disk) and the stored images. Google's free tier credits the management fee of one zonal cluster. | $5 to $10 a month |
| On | Plus one e2-standard-8 node and its boot disk | about $0.30 an hour |
| A 2-hour showing | | under $1 |

These are list-price estimates, not a bill; the budget alert in
`infrastructure/gcp` is the check. For comparison, the cluster left on all
month is about $210. A nightly job turns the demo off at 2 AM Central in case
someone forgets.

Nothing here adds infrastructure. It does not run `terraform apply`, and it
adds no bucket, load balancer or static IP.

## Turn it on and off

From GitHub (no tools needed): **Actions → Texas Medicaid demo (on / off) →
Run workflow**, then pick:

| Action | Does |
|---|---|
| `up+seed` | Adds the node, waits for the services (about 10 minutes from off), applies the Texas settings, loads the demo |
| `up` | The same without loading data |
| `seed` | Loads, or reloads, the demo on a running cluster |
| `codesets` | Loads only the CMS ICD-10 and HCPCS code sets (`seed` does this too) |
| `status` | Nodes, pods and the running cost |
| `down` | Removes the node. The data stays for next time |

From a laptop with `gcloud` and `kubectl`:

```bash
export GCP_PROJECT_ID=...                 # the demo project
./scripts/demo/texas/demo.sh up           # ~10 minutes from off
./scripts/demo/texas/demo.sh connect      # leave running in its own terminal
./scripts/demo/texas/demo.sh seed
# ... the demo ...
./scripts/demo/texas/demo.sh down
```

`connect` opens the portal at http://localhost:8080 and the APIs on 5001
(claims), 5002 (benefit plans), 5004 (providers), 5006 (authorizations) and
5023 (FHIR). If the Cloudflare Tunnel is set up
([GCP-PUBLIC-HOSTING-PLAN.md](GCP-PUBLIC-HOSTING-PLAN.md)), the portal is also
at the Access-protected hostname and the audience needs nothing installed.

### The first time

The images in Artifact Registry predate the file drop, CPCDS and Texas clock
work (merged 2026-11-21), so build once before the first showing: **Actions →
Deploy demo to GKE → Run workflow** with the image tag blank. It builds every
image (20 to 40 minutes) and deploys. Then run `up+seed`. Automatic deploys
stay paused (`GKE_AUTO_DEPLOY=false`), so the demo does not change under you.

A deploy resets the deployments to the shared manifests, which drops the
Texas settings. `demo.sh up` and `seed` put them back (`demo.sh overlay` on
its own).

## What `up` and `seed` change

`up` resizes the node pool and then applies these settings with
`kubectl patch`. They are demo-only and live in the Deployments, not in the
shared manifests:

| Service | Setting | Why |
|---|---|---|
| claims-service | `CpcdsDrop__Enabled=true`, `Store=Folder`, `Root=/drops` on an `emptyDir` | The daily drop, read from a folder in the pod |
| claims-service | `Interval=00:00:30`, `QuietPeriod=00:00:15` | A drop loads within a minute of the copy |
| claims-service | `Adjudication__Shadow__Enabled=true` | Shadow adjudication after each claim file |
| claims-service | `Services__EnrollmentImportService`, `ProviderService`, `DocumentService` | The drop's upstream imports, at their in-cluster addresses |
| authorization-service | `PriorAuthDeadlines__TexasMedicaid__Tenants__0=demo`, `TimeZone=America/Chicago`, `Holidays__*` | The Texas clock for the demo tenant. The holiday list is illustrative: a plan's compliance team supplies the real one |
| benefit-plan-service | `ServiceCategoryMapping__AdminWriteEnabled=true` | Lets setup save the standard service categories |

`seed` runs, against the `demo` tenant:

1. `tx_demo.py setup`: three benefit plans (STAR, STAR Kids, CHIP; $0 cost
   sharing), a Medicaid network with six credentialed providers, the core plan
   code mappings (`STAR-DAL`, `STARKIDS-DAL`, `CHIP-DAL` in group
   `HHSC-DALLAS-SYN`), a professional fee schedule, and the tenant's drop
   (Medicaid, shadow after import) and shadow settings. Idempotent.
2. `demo.sh drop`: generates today's drop (120 members, about 180 medical and
   40 pharmacy claims paid over the last 30 days, 24 decided authorizations),
   copies it into `/drops/demo/inbound` and loads it. The files are the same
   for a given date, so a rehearsal and the showing load the same data. A
   later day's drop repeats most claims, as a core's rolling extract does, and
   CHO reports them unchanged.
3. `tx_demo.py seed-pa`: seven open Medicaid prior authorizations, one per
   Texas clock, and prints each one's Texas and federal deadline next to the
   deadline CHO stored, with a ✓ when they agree.
4. `demo.sh codesets`: downloads the CMS ICD-10-CM, ICD-10-PCS and HCPCS
   releases listed in `scripts/terminology/cms-code-sets.json` and loads the
   ones not loaded yet into terminology-service, so claims-service can check
   each code against its date of service. The first run takes a few minutes;
   later runs skip what is loaded. If cms.gov is down the seed still finishes
   and the check answers "unknown" (never a denial) until a rerun.

The generator builds in one finding for shadow adjudication: the core still
pays therapeutic exercise (97110) at last year's rate, $23.45 a unit against
the loaded $21.30, so CHO reports "core paid more" on those claims. ER
facility claims have no facility contract in the demo, so CHO lists them under
"what to load next", which is what a plan's first real run looks like.

## Click-through script (15 minutes)

Rehearse once per showing, the day before, with `up+seed`, and note the
numbers the drop and shadow run show; they are the same on the day. Times in
the portal are UTC; `seed-pa` prints them in Central time.

| Min | Segment | Show | Where |
|---|---|---|---|
| 0–1 | Frame | A Texas Medicaid plan keeps its core. CHO takes the core's nightly CPCDS extract and gives the plan CMS-0057-F APIs, a second opinion on every claim, and Texas PA clocks. Everything on screen is synthetic. | — |
| 1–4 | The daily drop | Today's run: five files, members and coverage loaded first, then claims, pharmacy and authorizations, with counts and nothing refused. The freshness report shows the drop is current. Run `demo.sh drop` live to show a second day: almost every claim comes back unchanged. | Portal → EDI Transactions → **Daily drop** |
| 4–7 | Patient Access from the drop | A member's claims as CARIN Blue Button EOBs, a pharmacy EOB with days supply and NDC, the coverage, and the synthetic data label on every response. Same records feed Provider Access. | `python3 scripts/demo/texas/tx_demo.py fhir --member TXM7100001`; Portal → **APIs** |
| 7–10 | Shadow adjudication | The run that followed the claim file: how many claims CHO decided, the match rate, the 97110 rate finding in dollars (core paid more), the ER claims under "what to load next", and the discrepancy CSV a claims team would work from. CHO changes nothing in the core. | Portal → **Shadow Adjudication** |
| 10–14 | Texas PA clocks | Open the poststabilization request: due one hour after receipt, labeled with §540.0302(b)(3). Then the outpatient MRI (3 business days against the federal 7 days), an inferred one (no scenario stated at intake), and the overdue one the console flags while the federal clock still has days left. | Portal → **Compliance → CMS-0057-F Console**; the links `seed-pa` prints |
| 14–15 | What it takes | The plan sends files it can already produce. No core connector, no change to the core. Production runs under a BAA in the hosted environment ([GCP-HOSTED-HIPAA.md](GCP-HOSTED-HIPAA.md)). | — |

Talking points to keep straight:

- In a holiday week the federal clock can be the earlier one: three Texas
  business days from a weekend request skip Thanksgiving and the day after,
  past the federal 7 days. CHO keeps the earlier deadline, and `seed-pa` says
  so on those requests. Show it: it is the "earlier clock wins" rule.
- Texas Medicaid dental is carved out to dental maintenance organizations, so
  the demo has no dental claims.
- The Texas clocks apply to requests CHO receives (PAS `$submit`, the portal).
  Authorizations loaded from the plan's UM platform are read-only history in
  CHO; their clocks are the UM platform's.
- The incomplete-documentation process (§540.0303(b)(2)) and contract or UMCM
  timeframes shorter than statute are plan policy inputs, not modeled.
- Not a TMHP, HHSC or CMS certification, and not live payer data.

## Record a video of it

**Actions → Record demo walkthrough → Run workflow**, walkthrough `texas`,
connect `port-forward`, with the demo on and seeded that day. It drives the
portal with Playwright: a title card, the daily drop, a member's coverage and
claims, one claim's lines, the shadow report (scrolled to the 97110 finding and
then to what CHO could not decide), the CMS-0057-F console, the
poststabilization request, and a closing card. Each screen has a caption;
the whole video runs about 2 minutes. Download `texas.webm` and a screenshot
per caption from the run's artifact. The job fails, and names the step, if a
page did not render; the screenshots show what it saw.

The requests are dated as received shortly before `seed-pa` runs; the poststabilization one (received 18 minutes earlier, due in an hour) runs out about 40 minutes after it. Before a showing or a recording, run **Texas Medicaid demo (on / off)** with action `clocks` (or `demo.sh clocks`): it reopens only the prior-authorization requests, in about a minute. One request is overdue by design.

`seed-pa` first cancels open requests left by earlier runs (ids starting
`txpa-`) and any open request more than a day past its deadline, so the
console shows only today's Texas requests.

### Voice and captions

Every take burns its captions into the picture, so the video reads with the
sound off (LinkedIn plays muted). The artifact also has `<walkthrough>.srt`
and `<walkthrough>.vtt` with the same lines and their times, for a caption
track on YouTube, LinkedIn or the site, and `<walkthrough>.lines.txt`, the
script.

The captions are the narration: one or two plain sentences per screen,
written in `scripts/demo/walkthrough/record.js`. A caption can carry a `say`
wording where the screen text reads badly aloud (a statute section), and
`narration.js` says codes and acronyms the way a claims team does (97110 as
"nine seven one one zero", CMS-0057-F, X12 275, and CHO as "Cloud Health
Office", while the captions keep "CHO").

The workflow's `voice` input adds a spoken track:

| voice | Where the audio comes from | What it needs |
|---|---|---|
| `none` (default) | No audio. | Nothing. |
| `google-tts` | A stock Google Cloud Text-to-Speech voice, chosen with `voice_name` (default `en-US-Neural2-J`). | The Text-to-Speech API turned on in the demo's GCP project. The runner signs in with Workload Identity, so there is no key. Neural2 voices are free for the first million characters a month; all the walkthroughs together are about 10,000. |
| `recorded` | Clips a person read: `scripts/demo/walkthrough/voice/<walkthrough>/01.m4a`, `02.m4a`, ... one per line of `.lines.txt` (any format ffmpeg reads). A missing clip leaves that line silent. | The clips committed to the repository, which is public. Read them from the `.lines.txt` of a silent take of the same data: lines 3 of `claims-results` and 4 of `rate-change` carry the run's own totals. |

With a voice, each caption stays up until its line has been spoken (at least
4.5 seconds), so a narrated take runs a little longer than a silent one. The
recorder makes each line's audio before it puts the caption up, and
`narrate.mjs` lays the clips on the video at those times, writing
`<walkthrough>-narrated.mp4` (H.264 and AAC) beside the WebM.
`publish-to-site.sh` keeps that voice track, and copies the `.vtt`, when the
artifact has them. It then writes the `.vtt`'s lines onto the video's watch page
as a collapsed Transcript section below the video and as the VideoObject's
`transcript` (`transcript-to-page.mjs`; run it by hand after editing a `.vtt`).
The site's tests fail if a watch page's transcript no longer matches its `.vtt`. The video runs a little behind the recorder's clock, and
the gap grows through a take (0.4 s at the start to 2.2 s at the end of a
106 s take), so `narrate.mjs` finds where each caption actually appears in the
video, by matching the caption box in that caption's screenshot against the
video's frames, and starts the line there. The `.srt`/`.vtt` get the same
times. The run log says how many captions it placed this way. A take can be
narrated again without recording it again: download its artifact and run
`node scripts/demo/walkthrough/narrate.mjs <artifact folder> <walkthrough>`.
`NARRATION_OFFSET_MS=<ms>` skips the matching and uses one fixed offset.

Tests: `node --test scripts/demo/walkthrough/narration.test.mjs` (the mix
test needs ffmpeg). `LINES_ONLY=1 WALKTHROUGH=<name> node record.js` writes a
walkthrough's script without a browser or a demo.

## Federal exclusion check (provider integrity)

claims-service checks each billing provider against NPPES and the OIG LEIE / SAM.gov exclusion lists before the coding edits. The daily drop's providers have invented NPIs (below NPPES's issued range), so the check can't clear them and a new claim from them pends `MEDREVIEW` for manual review. Two providers outside the daily drop show the check both ways; `seed` puts both in the network:

- **Verified facility:** a real organization's public NPI (`VERIFIED_FACILITY` in `tx_demo.py`). Only the AI examiner's demo claim (`tx_demo.py ai-claim`, which the ai-examiner recording runs) is billed from it, so it clears the check and pends on the NCCI edit alone. That claim carries an invented billing name (`AI_CLAIM_BILLING_NAME`, marked "(synthetic)"), because the recording shows the claim's billing provider name and its title card says every record shown is invented; the NPI is never on screen.
- **Flagged facility:** an invented facility. `demo.sh caught` submits one office visit from it, and the check holds it for manual review with the reason "could not reach a confident determination". Use this one in anything recorded or published.
- **Live demos only:** `demo.sh caught <NPI>` runs the same claim for an NPI you choose at demo time, such as a facility on that day's exclusion list (expected: denied as federally excluded). Check the listing the same day, don't record it, and never commit the NPI or name. The demo's own database keeps the provider record and the claim under a placeholder name.

The verified facility clears the check only when the deploy screens against a real exclusion source (SAM and/or LEIE on); otherwise its rating is Unknown and it pends too. `ai-claim` prints the check's result before submitting.

## Plan-scale run (claims second-look video)

The daily drop above is 120 members and finds $203.55: enough to show the
method. The claims second-look ROI video needs a plan's worth of claims, so
`plan_scale.py` writes the same kind of drop at plan size: by default 25,000
synthetic members and six months (July to December 2026), one drop per month of
about 38,400 claims, each under the 50,000-claim background run limit. It plants
known errors in the core's answers and writes `answer-key.csv`, one row per
planted claim, so a run's findings can be checked claim by claim. Nothing in it
comes from a real plan, and what a run finds is not a forecast for any plan.

| Planted | What CHO shows | Needs |
|---|---|---|
| One therapy provider's 97110 at last year's rate | Paid above the contract or fee schedule | Setup only |
| One imaging center's MRIs (70553) at a rate the loaded schedule no longer has | Paid above the contract or fee schedule | Setup only |
| Exact copies of paid claims, paid again | Paid twice for the same service | Setup only |
| MRIs paid with no approved authorization | Paid without the authorization the plan's policy requires | Plan-flagged prior authorization on (below) |
| MRIs denied CARC 197 with an approved authorization in the UM file | Denied for authorization, but an approved one was on file; a wrongful-denial lead | Setup only |
| 36415 beside an office visit, 97010 beside 97110 (NCCI pairs in CHO's seed table) | Held for review, under what CHO could not decide | Nothing: see the note below |

Run it in a tenant of its own, so the small demo's numbers stay as they are:

```bash
export TENANT_ID=demo-plan
python3 scripts/demo/texas/plan_scale.py generate --out ./plan-scale-drop
./scripts/demo/texas/demo.sh up              # or leave it on from the small demo
./scripts/demo/texas/demo.sh connect &        # port-forwards
python3 scripts/demo/texas/tx_demo.py setup --plan-scale
# The MRI's prior-authorization check (off by default in every deployment):
kubectl set env deploy/claims-service -n "${NAMESPACE:-cloudhealthoffice}" ClaimsAdjudication__PriorAuth__UsePlanFlaggedCodes=true
for month in ./plan-scale-drop/2026*/; do ./scripts/demo/texas/demo.sh drop "$month"; done
```

Load the months in order: a shadow run follows each load, and duplicate
detection looks back at claims already loaded. `drop-run` waits three minutes
for a month's files; a month of this size may take longer to load, and its
shadow run keeps going after the wait ends (the portal's Runs table shows it).
Turn the flag off again with `kubectl set env deploy/claims-service -n
cloudhealthoffice ClaimsAdjudication__PriorAuth__UsePlanFlaggedCodes-`.

- **Use the run's numbers.** The script's $412,380 was set by hand before this
  file existed. Narrate what the run reports, and check it against
  `summary.json` and `answer-key.csv`. With the default seed the planted
  differences come to about $213,000 the core paid above the schedule on about
  7,750 claims, and about $66,000 it denied with an authorization on file
  ($18.8 million paid in all); CHO's figures will differ where its rules
  decide differently, and that difference is worth reading before recording.
- **Bundling.** In the default NCCI mode (`PendForReview`) CHO holds a bundled
  pair for review, so these claims count under what CHO could not decide, not
  in dollars. `Adjudication__Enforcement__NcciMode=Deny` denies the whole claim
  (CARC 236), which would overstate a line-level bundling recovery, and the
  setting is service-wide: the AI examiner walkthrough needs the pend.
- **Not planted.** Benefit limits (a shadow run carries deductible and
  out-of-pocket history from earlier core claims, not visit counts) and another
  insurer paying first (the drop has no other-coverage or TPL file).
- Not yet run end to end on the demo cluster: how long a 38,000-claim month
  takes there has not been measured. Try one month first.

## When something is off

| Symptom | Check |
|---|---|
| `seed-pa` shows ✗ on every request | `kubectl get deploy authorization-service -n cloudhealthoffice -o yaml \| grep TexasMedicaid`. Run `demo.sh overlay`. An image older than PR #1863 has no Texas clock: deploy first |
| Drop run says nothing is configured | `tx_demo.py setup` saves the drop settings; `demo.sh overlay` turns the drop on for the deployment |
| Members load but coverage rows are refused as unmapped | The plan code mappings did not save: rerun `tx_demo.py setup` and read step 4 |
| Shadow run holds claims for provider screening | Expected: synthetic NPIs cannot be screened against NPPES. CHO still compares the rest of its answer |
| A fresh pod has an empty drop folder | The folder is an `emptyDir`; loaded data is in MongoDB. Rerun `demo.sh drop` to show a run live |
| Pods pending after `up` | `kubectl describe pod`: the node may still be joining. `demo.sh status` again in a minute |
