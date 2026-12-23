// Records a captioned walkthrough of the Cloud Health Office demo portal.
//
// Drives the portal with Playwright, puts a caption on screen for each step,
// and saves a WebM video plus a PNG per step under ./out. Run it from the
// "Record demo walkthrough" workflow, or locally against a port-forwarded
// portal:
//
//   npm install --no-save --no-package-lock playwright@1.49.1
//   npx playwright install chromium
//   BASE_URL=http://localhost:8080 WALKTHROUGH=prior-auth node record.js
//
// Behind Cloudflare Access, set CF_ACCESS_CLIENT_ID and CF_ACCESS_CLIENT_SECRET
// to an Access service token the demo application's policy allows. The demo
// portal signs the visitor in as its local demo user, so no password is needed.
//
// The prior-auth steps open the records `cho_demo.py seed-story` loads; run it
// first, or those pages show "not found". The texas walkthrough (about 2
// minutes) follows docs/deploy/TEXAS-MEDICAID-DEMO.md and needs
// `demo.sh seed` (scripts/demo/texas) run the same day, as do
// cms0057-prior-auth (CRD answer -> DTR form -> PAS request -> decision clock
// -> metrics) and shadow-adjudication (report -> discrepancy CSV -> claim line
// -> fee schedule), and call-tracking (a member call -> linked claim and its
// note -> grievance opened from the call -> member service cases), and documents
// (`tx_demo.py seed-documents` too, which the workflow runs). ai-examiner needs a
// fresh claim from `cho_demo.py seed-ai-claim`, its id in AI_CLAIM_ID, and
// CLAIMS_URL and CHO_TOKEN (the workflow sets all three). cms0057-prior-auth also calls CRD directly, as an EHR
// would: set CRD_URL to fhir-service (http://localhost:5023 through
// `demo.sh connect`) and CHO_TOKEN to `python3 scripts/demo/gcp/cho_demo.py token`.
//
// Each caption is also the narration line. VOICE=google-tts or VOICE=recorded
// adds a spoken track (see narration.js and narrate.mjs); every take writes
// .srt and .vtt caption tracks and the .lines.txt script beside the video.

import { chromium } from 'playwright';
import { mkdir, rename, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { createVoice, holdMs, writeCaptionTracks } from './narration.js';

const BASE_URL = (process.env.BASE_URL || 'https://demo.cloudhealthoffice.com').replace(/\/$/, '');
const WALKTHROUGH = process.env.WALKTHROUGH || 'prior-auth';
const OUT = path.resolve(process.env.OUT_DIR || 'out');
const HEADERS = {};
if (process.env.CF_ACCESS_CLIENT_ID && process.env.CF_ACCESS_CLIENT_SECRET) {
  HEADERS['CF-Access-Client-Id'] = process.env.CF_ACCESS_CLIENT_ID;
  HEADERS['CF-Access-Client-Secret'] = process.env.CF_ACCESS_CLIENT_SECRET;
}
// The Texas-data walkthroughs carry longer captions than the original tours.
const PAUSE_MS = Number(process.env.PAUSE_MS || (['prior-auth', 'full-tour'].includes(WALKTHROUGH) ? 6500 : 9000));

const PRIOR_AUTH = [
  { path: '/demo', caption: 'A synthetic Medicaid plan running on Cloud Health Office. Every record here is invented.' },
  { path: '/authorizations', caption: 'Prior authorization requests, each with its CMS-0057-F decision clock.' },
  { path: '/authorizations/story-pa-auto-approved/review', caption: 'An MRI on the auto-approve list: approved by a rule six minutes after receipt.' },
  { path: '/authorizations/story-pa-partial/services', caption: 'A partial approval. Each line carries its own decision and a coded reason.' },
  { path: '/authorizations/story-pa-denied/services', caption: 'A denial with the specific reason CMS-0057-F requires.' },
  { path: '/authorizations/story-pa-extended/review', caption: 'One lawful 14-day extension, with the member notice recorded.' },
  { path: '/authorizations/story-pa-expedited-open/review', caption: 'An expedited request running against its 72-hour deadline.' },
  { path: '/compliance/cms-0057f', caption: 'Timeliness across every request, and the metrics a plan must post each year.' },
];

const FULL_TOUR = [
  PRIOR_AUTH[0],
  { path: '/members', caption: 'Members, coverage and eligibility.' },
  { path: '/claims', caption: 'Claims through adjudication, with line-level detail.' },
  ...PRIOR_AUTH.slice(1),
  { path: '/mass-adjudication-runs', caption: 'Batch adjudication runs: claim counts, throughput and dead letters.' },
];

// Texas Medicaid (scripts/demo/texas): the daily file drop, the claims it
// loaded, shadow adjudication, and the Texas prior-authorization clocks. A step
// may be a title card, may act on the page first, and may show several
// captions, each after its own action (a scroll to the part it describes).
const TX_MEMBER = 'TXM7100001';

async function titleCard(page, title, subtitle) {
  await page.setContent(`<!doctype html><html><body style="margin:0;height:100vh;display:flex;flex-direction:column;
    justify-content:center;align-items:center;background:#0f2742;color:#fff;font-family:system-ui,sans-serif;text-align:center">
    <div style="font-size:52px;font-weight:700;max-width:80%;line-height:1.2">${title}</div>
    <div style="font-size:24px;margin-top:28px;max-width:70%;line-height:1.5;color:#cfe0f2">${subtitle}</div>
    </body></html>`);
}

async function scrollTo(page, selector, block = 'start') {
  const target = page.locator(selector).first();
  await target.waitFor({ timeout: 15000 });
  await target.evaluate((el, where) => el.scrollIntoView({ block: where, behavior: 'smooth' }), block);
  await page.waitForTimeout(800);
}

// Types one character and waits for the box to hold it, typing it again (up to
// three times) if the page's next render wiped it out.
async function typeFirstCharacter(input, char) {
  for (let i = 0; i < 3; i += 1) {
    if ((await input.inputValue()) === '') await input.press(char);
    for (let wait = 0; wait < 10; wait += 1) {
      await input.page().waitForTimeout(200);
      if ((await input.inputValue()) === char) return;
    }
  }
}

async function searchClaimsForMember(page) {
  // The claims list is empty until searched: pick the member in the Member
  // autocomplete (placeholder "Search by name or ID"), then Search.
  const member = page.locator('input[placeholder="Search by name or ID"]').first();
  try {
    await member.waitFor({ timeout: 20000 });
    const option = page.locator('.mud-popover-open .mud-list-item, .mud-popover-open [role="option"]', { hasText: TX_MEMBER }).first();
    // The first keystroke after clearing the box can be lost: the server's
    // answer to the clear arrives after it and empties the box again (runs
    // typed "XM7100001", on Dec 23 on all three tries). So type the first
    // character on its own, wait until the box shows it, then type the rest.
    let picked = false;
    for (let attempt = 1; attempt <= 3 && !picked; attempt += 1) {
      await page.waitForTimeout(attempt === 1 ? 1500 : 1000);
      await closeMenus(page);
      await member.click({ timeout: 8000 });
      await member.fill('');
      await page.waitForTimeout(800);
      await typeFirstCharacter(member, TX_MEMBER[0]);
      await member.pressSequentially(TX_MEMBER.slice(1), { delay: 120 });
      if ((await member.inputValue()) !== TX_MEMBER) continue;
      try {
        await option.waitFor({ timeout: 8000 });
        await option.click();
        picked = true;
      } catch {
        // MudAutocomplete also takes the highlighted option from the keyboard.
        await member.press('ArrowDown');
        await member.press('Enter');
        await page.waitForTimeout(500);
        picked = (await member.inputValue()).includes(`(${TX_MEMBER})`);
      }
    }
    if (!picked) throw new Error(`could not pick ${TX_MEMBER} in the Member box`);
    await page.waitForTimeout(800);
    await clickSearch(page);
    // Each result row opens its claim from a button holding the claim number.
    await claimButtons(page).first().waitFor({ timeout: 20000 });
  } catch (err) {
    // Record what the page showed, so the run says which part did not match.
    const dump = await page.evaluate(() => {
      const control = document.querySelector('input[placeholder="Search by name or ID"]')?.closest('.mud-input-control');
      const popovers = [...document.querySelectorAll('.mud-popover')].map((p) => `${p.className}: ${p.innerText.slice(0, 300)}`);
      const alerts = [...document.querySelectorAll('.mud-alert')].map((a) => a.innerText.slice(0, 200));
      const rows = document.querySelectorAll('tbody tr').length;
      const overlays = [...document.querySelectorAll('.mud-overlay')].map((o) => o.className);
      return { control: control ? control.outerHTML.slice(0, 1200) : 'no Member input', popovers, overlays, alerts, rows,
        inputs: [...document.querySelectorAll('input')].map((i) => i.placeholder || i.id).slice(0, 15) };
    }).catch(() => ({}));
    // To a file in the run's artifact, not the job log: the page can show member names.
    dump.error = String(err && err.message).split('\n')[0];
    await writeFile(path.join(OUT, 'claims-search-diagnostics.json'), JSON.stringify(dump, null, 2)).catch(() => {});
    console.log('Claims search diagnostics saved to claims-search-diagnostics.json in the artifact.');
    throw err;
  }
}

// An autocomplete menu left open covers the page and swallows clicks (a run
// timed out clicking Search), so close it first.
async function closeMenus(page) {
  const open = page.locator('.mud-popover-open, .mud-overlay');
  if (!(await open.count())) return;
  await page.keyboard.press('Escape');
  await page.waitForTimeout(400);
  // MudBlazor closes a menu when its backdrop is clicked.
  const overlay = page.locator('.mud-overlay').first();
  if (await overlay.isVisible().catch(() => false)) {
    await overlay.click({ position: { x: 5, y: 5 }, timeout: 3000 }).catch(() => {});
    await page.waitForTimeout(400);
  }
}

async function clickSearch(page) {
  const search = page.getByRole('button', { name: /^\s*Search\s*$/ }).first();
  await closeMenus(page);
  try {
    await search.click({ timeout: 8000 });
  } catch {
    // Still covered: send the click to the button itself. Blazor handles it the same way.
    console.log('Search button was covered; clicking it directly.');
    await search.dispatchEvent('click');
  }
}

const claimButtons = (page) => page.locator('td[data-label="Claim #"] button');

async function openFirstTexasClaim(page) {
  // A medical claim (TXC-), not a pharmacy one (TXR-): it has the lines the caption describes.
  await closeMenus(page);
  const medical = claimButtons(page).filter({ hasText: /TXC-/ });
  await ((await medical.count()) ? medical.first() : claimButtons(page).first()).click();
  await page.waitForURL(/\/claims\/[^/?]+/, { timeout: 20000 });
  await page.waitForTimeout(2000);
}

async function openShadowReport(page) {
  // The latest run after a medical claim file; pharmacy runs have nothing to compare.
  const runs = page.locator('[data-testid="shadow-runs"] tbody tr');
  await runs.first().waitFor({ timeout: 15000 });
  // A cell holding a three-digit claim count marks a medical run (pharmacy runs compare a few dozen).
  const medical = runs.filter({ has: page.locator('td', { hasText: /^\s*[1-9]\d{2}\s*$/ }) })
    .locator('[data-testid="shadow-open-run"]');
  await ((await medical.count()) ? medical.first() : page.locator('[data-testid="shadow-open-run"]').first()).click();
  await scrollTo(page, '[data-testid="shadow-report"]');
}

async function openTexasPoststabilization(page) {
  // The list is empty until searched. seed-pa opens the poststabilization
  // request for the first synthetic member; the list links it by its number,
  // TXPA-<MMDDHHMM>-POSTSTAB. Earlier runs' requests are cancelled, so take the open one.
  const memberId = page.locator('.mud-input-control', { hasText: 'Member ID' }).locator('input').first();
  await memberId.waitFor({ timeout: 15000 });
  await memberId.fill(TX_MEMBER);
  await memberId.press('Tab'); // Blazor binds the field on change
  await page.getByRole('button', { name: /^\s*Search\s*$/ }).first().click();
  const link = page.locator('tr', { hasText: /TXPA-\d+-POSTSTAB/ }).filter({ hasNotText: /Cancel/ })
    .locator('[data-testid="authorization-link"]').last();
  await link.waitFor({ timeout: 20000 });
  await page.waitForTimeout(2500); // let the viewer see the result before opening it
  await link.click();
  await page.waitForLoadState('load');
}

// The shadow report says how many claims were skipped as "not found or not
// loaded from a core", so those steps do not treat "not found" as a failure.
const TEXAS = [
  { card: ['Texas Medicaid on Cloud Health Office',
    'A plan keeps its core system. CHO takes the core\'s nightly CPCDS file and adds CMS-0057-F APIs, a second opinion on every claim, and the Texas prior-authorization clocks. Every record shown is synthetic.'],
    caption: 'A two-minute tour of a synthetic Texas Medicaid plan.' },
  { path: '/edi-transactions', caption: 'The daily file drop: members and coverage load first, then medical and pharmacy claims and UM authorizations. Counts for each file, nothing refused.' },
  { path: `/members/${TX_MEMBER}/coverage`, caption: 'A STAR member loaded from the drop, with coverage mapped from the core\'s plan code.' },
  { path: '/claims', action: searchClaimsForMember, caption: 'This member\'s claims, as the core paid them. The same records serve Patient Access and Provider Access as CARIN Blue Button EOBs.' },
  { path: null, action: openFirstTexasClaim, caption: 'One claim, line by line, exactly as the core adjudicated it.' },
  { path: '/shadow-adjudication', action: openShadowReport, mayMentionNotFound: true,
    caption: 'Shadow adjudication: CHO re-adjudicates every loaded claim against the plan\'s own fee schedule and compares its answer with the core\'s.' },
  { path: null, mayMentionNotFound: true, captions: [
    { action: (page) => scrollTo(page, '[data-testid="shadow-by-procedure"]'),
      text: 'The finding: the core still pays therapeutic exercise (97110) at last year\'s rate, $23.45 a unit instead of $21.30. CHO shows it by code and by provider.' },
    { action: (page) => scrollTo(page, '[data-testid="shadow-gap-guide"]'),
      text: 'What CHO could not decide is listed with what to load next. The core is never changed.' },
  ] },
  { path: '/compliance/cms-0057f', caption: 'Prior authorization on the Texas clocks, from Texas Government Code chapter 540, alongside the federal ones. The earlier deadline wins.' },
  { path: '/authorizations', action: openTexasPoststabilization, caption: 'Poststabilization care for a hospitalized member: due one hour after receipt, under §540.0302(b)(3).',
    say: 'Poststabilization care for a hospitalized member: due one hour after receipt, under the Texas Government Code.' },
  { card: ['No core connector. No change to the core.',
    'The plan sends files it already produces. Cloud Health Office · cloudhealthoffice.com'],
    caption: 'Synthetic data only. Not a TMHP, HHSC or CMS certification.' },
];

// ── Shadow adjudication deep dive (Texas demo data) ─────────────────────────
// One finding followed from the run report to the discrepancy CSV, to a claim
// line as the core paid it, to the rate on the plan's fee schedule. Needs the
// Texas demo's `seed` (its medical claim file is shadowed as it loads).
const SHADOW_CODE = '97110';
const finding = {}; // the claim the video follows, read from the CSV while recording

// RFC 4180 rows: quoted fields may hold commas, quotes and line breaks.
function parseCsv(text) {
  const rows = [];
  let row = [];
  let field = '';
  let quoted = false;
  for (let i = 0; i < text.length; i += 1) {
    const c = text[i];
    if (quoted) {
      if (c === '"' && text[i + 1] === '"') { field += '"'; i += 1; } else if (c === '"') quoted = false; else field += c;
    } else if (c === '"') quoted = true;
    else if (c === ',') { row.push(field); field = ''; } else if (c === '\n' || c === '\r') {
      if (c === '\r' && text[i + 1] === '\n') i += 1;
      row.push(field); field = '';
      if (row.some((f) => f !== '')) rows.push(row);
      row = [];
    } else field += c;
  }
  row.push(field);
  if (row.some((f) => f !== '')) rows.push(row);
  return rows;
}

const escapeHtml = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);

async function showDiscrepancyCsv(page) {
  // The file the report's "Discrepancies CSV" button downloads, fetched with the
  // same signed-in session and shown as a table (a download has nothing to film).
  const href = await page.locator('[data-testid="shadow-csv"]').getAttribute('href');
  if (!href) throw new Error('the report has no Discrepancies CSV link');
  const res = await page.request.get(new URL(href, page.url()).toString());
  if (!res.ok()) throw new Error(`discrepancies.csv answered HTTP ${res.status()}`);
  const rows = parseCsv(await res.text());
  const header = rows.shift() || [];
  const col = (name) => header.indexOf(name);
  const missing = ['ClaimNumber', 'LineNumber', 'ProcedureCode', 'CoreAllowed', 'ChoAllowed', 'PaidVariance', 'Differences']
    .filter((name) => col(name) < 0);
  // Column names only: the rows are claim data and stay out of the job log.
  if (missing.length) throw new Error(`discrepancies.csv has no ${missing.join(', ')} column; it has ${header.join(', ')}`);
  const lines = rows.filter((r) => r[col('ProcedureCode')] === SHADOW_CODE);
  if (!lines.length) throw new Error(`discrepancies.csv has ${rows.length} rows and none for ${SHADOW_CODE}`);
  finding.claim = lines[0][col('ClaimNumber')];
  const money = (v) => (v === '' ? '' : `${Number(v) < 0 ? '−' : ''}$${Math.abs(Number(v)).toFixed(2)}`);
  const share = lines.length === rows.length ? `all of them ${SHADOW_CODE}` : `${lines.length} of them ${SHADOW_CODE}`;
  const body = lines.slice(0, 8).map((r, i) => `<tr${i === 0 ? ' class="pick"' : ''}>
      <td class="mono">${escapeHtml(r[col('ClaimNumber')])}</td><td>${escapeHtml(r[col('LineNumber')])}</td>
      <td class="mono">${escapeHtml(r[col('ProcedureCode')])}</td><td class="num">${money(r[col('CoreAllowed')])}</td>
      <td class="num">${money(r[col('ChoAllowed')])}</td><td class="num">${money(r[col('PaidVariance')])}</td>
      <td>${escapeHtml(r[col('Differences')].replace(/;/g, ', '))}</td></tr>`).join('');
  await page.setContent(`<!doctype html><html><body style="margin:0;background:#f4f6f9;font-family:system-ui,sans-serif;color:#1f2933">
    <div style="max-width:1180px;margin:56px auto;background:#fff;border:1px solid #d5dde6;border-radius:10px;padding:28px 32px">
      <div style="font:600 15px system-ui;color:#0e7490">discrepancies.csv · downloaded from the shadow run report</div>
      <div style="font:700 30px system-ui;margin:6px 0 4px">${rows.length} differing claim lines, ${share}</div>
      <div style="font:400 17px system-ui;color:#52606d;margin-bottom:18px">One row per line where CHO's answer differs from the core's. The file also carries the source claim id, provider, outcomes and CHO's findings. First ${Math.min(8, lines.length)} ${SHADOW_CODE} rows:</div>
      <style>table{border-collapse:collapse;width:100%;font-size:18px}th,td{padding:9px 12px;border-bottom:1px solid #e4e9ef;text-align:left}
        th{font-size:15px;color:#52606d;font-weight:600}.num{text-align:right}.mono{font-family:ui-monospace,monospace}
        tr.pick td{background:#fff7e0;font-weight:600}</style>
      <table><thead><tr><th>Claim</th><th>Line</th><th>Code</th><th class="num">Core allowed</th><th class="num">CHO allowed</th>
        <th class="num">Paid difference</th><th>What differs</th></tr></thead><tbody>${body}</tbody></table>
    </div></body></html>`);
}

async function openFindingClaimLine(page) {
  if (!finding.claim) throw new Error('no claim was read from discrepancies.csv');
  await page.goto(`${BASE_URL}/claims/${encodeURIComponent(finding.claim)}/lines`, { waitUntil: 'load' });
  const line = page.locator('[data-testid="claim-tab-lines"] .mud-expand-panel', { hasText: SHADOW_CODE }).first();
  await line.waitFor({ timeout: 20000 });
  await line.locator('.mud-expand-panel-header').first().click();
  await page.waitForTimeout(1200);
  await scrollTo(page, '[data-testid="claim-tab-lines"]');
}

async function openPlanFeeSchedule(page) {
  await page.locator('.mud-tab', { hasText: /your schedules/i }).first().click();
  const row = page.locator('[data-testid="tenant-row"]', { hasText: /Medicaid STAR \(synthetic\)/ }).first();
  await row.waitFor({ timeout: 20000 });
  await page.waitForTimeout(1500);
  await row.click();
  const search = page.locator('input[data-testid="code-search"], [data-testid="code-search"] input').first();
  await search.waitFor({ timeout: 15000 });
  await page.waitForTimeout(2000); // the whole schedule first, then the one code
  await search.pressSequentially(SHADOW_CODE, { delay: 120 });
  await search.press('Enter');
  await page.locator('[data-testid="schedule-lines"] tbody tr', { hasText: SHADOW_CODE }).first().waitFor({ timeout: 15000 });
}

const SHADOW = [
  { card: ['One shadow-adjudication finding, traced to the rate',
    'From the run report to the discrepancy file, to the claim line the core paid, to the plan\'s own fee schedule. Every record shown is synthetic.'],
    caption: 'Shadow adjudication on a synthetic Texas Medicaid plan: one finding, followed to its source.' },
  { path: '/shadow-adjudication', action: openShadowReport, mayMentionNotFound: true,
    caption: 'The core\'s claim file came in last night\'s drop. CHO re-adjudicated every claim against the plan\'s fee schedule and compared the answers.' },
  { path: null, mayMentionNotFound: true, captions: [
    { action: (page) => scrollTo(page, '[data-testid="shadow-by-procedure"]', 'center'),
      text: `Every pricing difference is on one code, therapeutic exercise (${SHADOW_CODE}), billed by one therapy provider.` },
    { action: (page) => scrollTo(page, '[data-testid="shadow-results"]'),
      text: 'Claim by claim: what the core paid, what CHO would have paid, and why they differ.' },
  ] },
  { path: null, action: showDiscrepancyCsv,
    caption: 'The discrepancy CSV a claims team works from: one row per differing line. Follow the highlighted claim.' },
  { path: null, action: openFindingClaimLine,
    caption: `That claim as the core paid it: 2 units of ${SHADOW_CODE}, allowed $46.90. That is $23.45 a unit, last year's rate.` },
  { path: '/fee-schedules', action: openPlanFeeSchedule, captionFirst: true,
    caption: `The plan's 2026 fee schedule says $21.30 a unit, so CHO allows $42.60 for 2 units. The core is $4.30 over on this line.` },
  { card: ['The core is never changed.',
    'CHO shows the difference, the claims behind it and the rate that explains it. The plan decides what to correct. Cloud Health Office · cloudhealthoffice.com'],
    caption: 'Synthetic data only. Not a TMHP, HHSC or CMS certification.' },
];

// ── CMS-0057-F prior authorization, end to end (Texas demo data) ────────────
// A provider office documents an MRI with the plan's DTR form in the provider
// portal, sends it as a PAS request, and the request is followed to its
// decision clock and the CMS-0057-F metrics. Needs the Texas demo's `seed`
// (member TXM7100001 and the provider NPIs). Each run files a new request.
const PA = {
  questionnaire: 'https://cloudhealthoffice.com/fhir/Questionnaire/pa-imaging-mri|1.0.0',
  code: 'http://www.ama-assn.org/go/cpt|70553',
  npi: '1000010052', // North Texas Imaging Center (synthetic), from the Texas seed
  practice: 'North Texas Imaging Center (synthetic)',
  diagnoses: 'R51.9, R20.2',
};
const submitted = {}; // the authorization number PAS returned
const plannedDate = new Date(Date.now() + 7 * 864e5);

// CRD is called the way an EHR calls it at order signing: fhir-service's
// cds-services endpoint, with the member's active Coverage as prefetch. The
// recorder needs fhir-service (CRD_URL) and a CHO token (CHO_TOKEN); the
// workflow port-forwards one and mints the other.
const CRD_URL = (process.env.CRD_URL || '').replace(/\/$/, '');
const CHO_TOKEN = process.env.CHO_TOKEN || '';
const TENANT = process.env.TENANT_ID || 'demo';
const CRD_INFO = 'http://hl7.org/fhir/us/davinci-crd/StructureDefinition/ext-coverage-information';

async function crdCall(method, url, body) {
  const res = await fetch(url, {
    method,
    headers: { Authorization: `Bearer ${CHO_TOKEN}`, 'X-Tenant-ID': TENANT, Accept: 'application/json',
      ...(body ? { 'Content-Type': 'application/json' } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  // Status only: the bodies are member data and stay out of the job log.
  if (!res.ok) throw new Error(`${method} ${new URL(url).pathname} answered HTTP ${res.status}`);
  return res.json();
}

async function showCrdAnswer(page) {
  if (!CRD_URL || !CHO_TOKEN) throw new Error('CRD_URL and CHO_TOKEN are needed to call CRD (see the workflow)');
  const coverage = await crdCall('GET', `${CRD_URL}/fhir/r4/Coverage?patient=${TX_MEMBER}&status=active`);
  const planned = plannedDate.toISOString().slice(0, 10);
  const [system, code] = PA.code.split('|');
  const answer = await crdCall('POST', `${CRD_URL}/cds-services/cho-order-sign`, {
    hookInstance: crypto.randomUUID(), hook: 'order-sign',
    context: { userId: `Practitioner/${PA.npi}`, patientId: TX_MEMBER, draftOrders: { resourceType: 'Bundle', type: 'collection',
      entry: [{ resource: { resourceType: 'ServiceRequest', id: 'mri-order', status: 'draft', intent: 'order',
        code: { coding: [{ system, code, display: 'MRI brain without and with contrast' }] },
        subject: { reference: `Patient/${TX_MEMBER}` }, occurrenceDateTime: planned } }] } },
    prefetch: { coverage },
  });
  const card = (answer.cards || [])[0];
  if (!card) throw new Error('CRD answered with no card');
  const info = (answer.systemActions || []).flatMap((a) => a.resource?.extension || []).find((e) => e.url === CRD_INFO);
  const part = (name) => info?.extension?.find((e) => e.url === name);
  const form = part('questionnaire')?.valueCanonical || '';
  const rows = [
    ['Covered', part('covered')?.valueCode],
    ['Documentation needed', part('doc-needed')?.valueCode],
    ['Prior authorization', part('pa-needed')?.valueCode === 'indeterminate' ? 'not decided at order time' : part('pa-needed')?.valueCode],
    ['Form to complete (DTR)', form.replace(/^https?:\/\/[^/]+\/fhir\//, '')],
    ['Coverage assertion', part('coverage-assertion-id')?.valueString],
  ].filter(([, v]) => v);
  const color = card.indicator === 'critical' ? '#b42318' : card.indicator === 'warning' ? '#b54708' : '#0e7490';
  await page.setContent(`<!doctype html><html><body style="margin:0;background:#eef1f5;font-family:system-ui,sans-serif;color:#1f2933">
    <div style="max-width:1120px;margin:44px auto">
      <div style="font:600 15px system-ui;color:#52606d;letter-spacing:.04em;text-transform:uppercase">EHR · order signing · CDS Hooks order-sign</div>
      <div style="background:#fff;border:1px solid #d5dde6;border-radius:10px;padding:22px 28px;margin-top:10px">
        <div style="font:700 26px system-ui">MRI brain without and with contrast</div>
        <div style="font:400 18px system-ui;color:#52606d;margin-top:6px">CPT ${escapeHtml(code)} · planned ${escapeHtml(planned)} · member ${TX_MEMBER} · ordered by ${escapeHtml(PA.practice)}</div>
      </div>
      <div style="background:#fff;border:1px solid #d5dde6;border-left:8px solid ${color};border-radius:10px;padding:22px 28px;margin-top:18px">
        <div style="font:600 14px system-ui;color:#52606d">CARD FROM THE PLAN · Da Vinci CRD · Cloud Health Office</div>
        <div style="font:700 24px system-ui;color:${color};margin-top:6px">${escapeHtml(card.summary || '')}</div>
        <div style="font:400 18px system-ui;line-height:1.5;margin-top:8px">${escapeHtml(card.detail || '')}</div>
      </div>
      <div style="background:#fff;border:1px solid #d5dde6;border-radius:10px;padding:18px 28px;margin-top:18px">
        <div style="font:600 14px system-ui;color:#52606d;margin-bottom:6px">COVERAGE INFORMATION RETURNED WITH THE ORDER</div>
        <table style="border-collapse:collapse;width:100%;font-size:18px">${rows.map(([k, v]) => `<tr>
          <td style="padding:7px 0;color:#52606d;width:270px">${k}</td><td style="padding:7px 0;font-family:ui-monospace,monospace">${escapeHtml(v)}</td></tr>`).join('')}</table>
      </div>
    </div></body></html>`);
}

const dtrField = (page, linkId) => page.locator(`[data-testid="dtr-item-${linkId}"]`).first();
const inputIn = (scope) => scope.locator('input, textarea').first();
const byLabel = (page, label) => page.locator('.mud-input-control', { hasText: label }).locator('input, textarea').first();

async function typeSlowly(locator, text) {
  await locator.click();
  await locator.pressSequentially(text, { delay: 35 });
  await locator.press('Tab'); // Blazor binds on change
}

async function choose(page, scope, option) {
  await scope.locator('.mud-select').first().click();
  await page.locator('.mud-popover-open .mud-list-item', { hasText: option }).first().click();
  await page.waitForTimeout(500);
}

async function dtrFindMember(page) {
  const member = page.locator('input[data-testid="dtr-member-id"], [data-testid="dtr-member-id"] input').first();
  await member.waitFor({ timeout: 20000 });
  await typeSlowly(member, TX_MEMBER);
  await page.locator('[data-testid="dtr-find-member"]').click();
  try {
    await page.locator('[data-testid="dtr-form"]').first().waitFor({ timeout: 20000 });
  } catch (err) {
    // Which part of the page answered instead (member not found, no coverage,
    // no form, a service error); the messages hold no member data.
    const seen = await page.locator('[data-testid="dtr-member-not-found"], [data-testid="dtr-no-coverage"], [data-testid="dtr-error"], .mud-alert')
      .allInnerTexts().catch(() => []);
    throw new Error(`the MRI form did not open; the page shows: ${seen.join(' | ').slice(0, 400) || 'nothing'}`);
  }
  await page.waitForTimeout(800);
}

async function dtrAnswer(page) {
  await scrollTo(page, '[data-testid="dtr-form"]');
  await typeSlowly(inputIn(dtrField(page, '1')), 'Recurrent headaches with new focal numbness. Rule out a demyelinating lesion.');
  await choose(page, dtrField(page, '2'), 'Head');
  await choose(page, dtrField(page, '3'), 'Yes');
  if (await dtrField(page, '3a').count()) {
    await typeSlowly(inputIn(dtrField(page, '3a')), 'Six weeks of NSAIDs and physical therapy, without relief.');
  }
  await typeSlowly(inputIn(dtrField(page, '4')), PA.npi);
}

async function dtrSave(page) {
  await page.locator('[data-testid="dtr-save"]').click();
  try {
    await page.locator('[data-testid="dtr-pa-section"]').waitFor({ timeout: 20000 });
  } catch (err) {
    const seen = await page.locator('[data-testid="dtr-form-problem"], [data-testid="dtr-error"]').allInnerTexts().catch(() => []);
    throw new Error(`the answers were not saved: ${seen.join(' | ').slice(0, 400) || 'no message'}`);
  }
  await scrollTo(page, '[data-testid="dtr-pa-section"]');
  const npi = page.locator('input[data-testid="dtr-npi"], [data-testid="dtr-npi"] input').first();
  await typeSlowly(npi, PA.npi);
  await typeSlowly(byLabel(page, 'Provider or practice name'), PA.practice);
  await page.locator('.mud-checkbox', { hasText: 'organization' }).first().click();
  const planned = plannedDate.toLocaleDateString('en-US', { month: '2-digit', day: '2-digit', year: 'numeric' });
  await typeSlowly(byLabel(page, 'Planned service date'), planned);
  await page.keyboard.press('Escape'); // close the date picker
  await typeSlowly(byLabel(page, 'Diagnosis codes'), PA.diagnoses);
}

async function dtrSubmit(page) {
  await page.locator('[data-testid="dtr-submit"]').click();
  const answer = page.locator('[data-testid="dtr-submitted"], [data-testid="dtr-submit-problem"], [data-testid="dtr-error"]').first();
  await answer.waitFor({ timeout: 30000 });
  if (!(await page.locator('[data-testid="dtr-submitted"]').count())) {
    const seen = await page.locator('[data-testid="dtr-submit-problem"], [data-testid="dtr-error"]').allInnerTexts().catch(() => []);
    throw new Error(`the PAS request was not accepted: ${seen.join(' | ').slice(0, 400)}`);
  }
  submitted.number = ((await page.locator('[data-testid="dtr-submitted"] strong').first().textContent()) || '').trim();
  // The answer is the last thing on the page: make room to lift it above the caption.
  await page.evaluate(() => { document.body.style.paddingBottom = '260px'; });
  await scrollTo(page, '[data-testid="dtr-submitted"]', 'center');
}

async function openSubmittedAuthorization(page) {
  if (!submitted.number) throw new Error('no authorization number came back from the PAS request');
  const authId = page.locator('.mud-input-control', { hasText: 'Auth ID' }).locator('input').first();
  await authId.waitFor({ timeout: 15000 });
  await authId.fill(submitted.number);
  await authId.press('Tab');
  await page.getByRole('button', { name: /^\s*Search\s*$/ }).first().click();
  const link = page.locator('[data-testid="authorization-link"]').first();
  await link.waitFor({ timeout: 20000 });
  await page.waitForTimeout(2000);
  await link.click();
  await page.waitForURL(/\/authorizations\/[^/?]+/, { timeout: 20000 });
  const review = page.url().replace(/\/(overview|services|review|documents|claims|access-log)$/, '') + '/review';
  await page.goto(review, { waitUntil: 'load' });
  await page.locator('[data-testid="decision-timeframe"]').waitFor({ timeout: 20000 });
  submitted.record = review.replace(/\/review$/, '');
  await scrollTo(page, '[data-testid="decision-timeframe"]');
}

async function openSubmittedDocuments(page) {
  if (!submitted.record) throw new Error('the authorization record was not opened');
  await page.goto(`${submitted.record}/documents`, { waitUntil: 'load' });
  await page.locator('[data-testid="authorization-dtr-forms"]').waitFor({ timeout: 20000 });
}

const dtrUrl = `/dtr/questionnaire?questionnaire=${encodeURIComponent(PA.questionnaire)}&code=${encodeURIComponent(PA.code)}`;

const CMS0057_PA = [
  { card: ['CMS-0057-F prior authorization, end to end',
    'The EHR asks what an MRI needs (Da Vinci CRD), the office documents it (DTR) and sends it (PAS), and the plan\'s decision clock and public metrics follow. Every record shown is synthetic.'],
    caption: 'Prior authorization on a synthetic Texas Medicaid plan, from the provider\'s order to the published metrics.' },
  { path: null, action: showCrdAnswer,
    caption: 'The doctor signs an MRI order and the EHR asks the plan\'s CRD service what it needs: documentation, on the plan\'s MRI form.' },
  { path: dtrUrl, action: dtrFindMember, captionFirst: true,
    caption: 'The office opens that form, Da Vinci DTR, in the provider portal and finds the member. EHRs get the same form through an API.' },
  { path: null, action: dtrAnswer, captionFirst: true,
    caption: 'The office answers the plan\'s questions. Answers are typed, never pulled from a chart, and saved as a FHIR QuestionnaireResponse.' },
  { path: null, action: dtrSave, captionFirst: true,
    caption: 'Then the request itself: the ordering provider, the MRI, the planned date and the diagnoses.' },
  { path: null, action: dtrSubmit, captionFirst: true,
    caption: 'Sent as a Da Vinci PAS request. The plan answers at once: received, documentation attached, pended for clinical review.' },
  { path: '/authorizations', action: openSubmittedAuthorization,
    caption: 'The decision clock starts at receipt. The Texas clock of 3 business days and the federal 7 days both run, and the earlier one applies.' },
  { path: null, action: openSubmittedDocuments,
    caption: 'The DTR answers travel with the request, so the reviewer sees exactly what the office sent.' },
  { path: '/compliance/cms-0057f', captions: [
    { action: (page) => scrollTo(page, '[data-testid="clocks"]'),
      text: 'Every open request on its clock, with the ones at risk and overdue flagged before the deadline passes.' },
    { action: async (page) => {
      await page.locator('.mud-tab', { hasText: /public metrics/i }).first().click();
      await scrollTo(page, '[data-testid="metrics"]', 'center');
    },
      text: 'The prior authorization metrics CMS-0057-F requires plans to post publicly each year, from the same records.' },
  ] },
  { card: ['Request, documentation, decision clock, public metrics.',
    'One record from the provider\'s form to the CMS-0057-F report. Cloud Health Office · cloudhealthoffice.com'],
    caption: 'Synthetic data only. Not a TMHP, HHSC or CMS certification.' },
];


// ── Call tracking (Texas demo data) ─────────────────────────────────────────
// A member calls about a claim: the rep starts a contact, verifies the member,
// records why they called, links the claim (which writes a contact note on the
// claim), then classifies the complaint as a grievance and opens the case,
// received at the time the call started. Needs the Texas demo's `seed` for the
// member and claims; the contact, note and case are created while recording.
const call = {}; // the claim the call is about, and the contact's own URL

// MudBlazor puts data-testid on the control's wrapper, not the input.
const testInput = (page, id) => page.locator(`input[data-testid="${id}"], [data-testid="${id}"] input, textarea[data-testid="${id}"], [data-testid="${id}"] textarea`).first();
const labelled = (page, label) => page.locator(`.mud-input-control:has(label:text-is("${label}"))`).first();

// Find the claim off camera, in a context that isn't filmed, so the video opens
// on the rep's screen rather than on a claims search.
async function pickCallClaim(page) {
  // With a token (the workflow sets one), ask claims-service directly.
  if (process.env.CLAIMS_URL && process.env.CHO_TOKEN) {
    const res = await fetch(`${process.env.CLAIMS_URL}/api/claims/search?memberId=${TX_MEMBER}&pageSize=20`, {
      headers: { Authorization: `Bearer ${process.env.CHO_TOKEN}`, 'X-Tenant-ID': process.env.TENANT_ID || 'demo', Accept: 'application/json' } });
    if (!res.ok) throw new Error(`claims search answered HTTP ${res.status}`);
    const claims = await res.json();
    const medical = claims.find((c) => String(c.claimNumber || '').startsWith('TXC-')) || claims.at(0);
    if (!medical) throw new Error(`no claim loaded for ${TX_MEMBER}; run the Texas demo seed first`);
    call.claimId = medical.id;
    call.npi = String(medical.billingProviderNPI || '').trim();
    return;
  }
  const browser = page.context().browser();
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, extraHTTPHeaders: HEADERS });
  const scout = await ctx.newPage();
  try {
    await scout.goto(`${BASE_URL}/local-demo/sign-in?redirectUri=${encodeURIComponent('/claims')}`, { waitUntil: 'load' });
    await scout.waitForTimeout(2500);
    await searchClaimsForMember(scout);
    await openFirstTexasClaim(scout);
    call.claimId = decodeURIComponent(new URL(scout.url()).pathname.split('/')[2]);
    if (!call.claimId) throw new Error('no claim id in the claim URL');
  } finally {
    await ctx.close();
  }
}

async function startContact(page) {
  await page.locator('[data-testid="start-contact"]').first().waitFor({ timeout: 20000 });
  await page.waitForTimeout(1200);
  await page.locator('[data-testid="start-contact"]').first().click();
  await page.waitForURL(/\/calls\/[^/?]+/, { timeout: 20000 });
  call.contactPath = new URL(page.url()).pathname;
  await page.waitForTimeout(2000);
}

// Save keeps what was typed: the walkthrough leaves this screen and comes back.
async function saveContact(page) {
  await closeMenus(page);
  await page.locator('[data-testid="save-contact"]').first().click();
  await page.waitForTimeout(2000);
}

async function identifyCaller(page) {
  await typeSlowly(inputIn(labelled(page, 'Name')), 'Maria Gonzalez (synthetic)');
  await typeSlowly(testInput(page, 'member-id'), TX_MEMBER);
  await typeSlowly(inputIn(labelled(page, 'How you verified them')), 'Member ID and date of birth');
  await saveContact(page);
  await scrollTo(page, '[data-testid="member-id"]', 'center');
}

async function pickReasons(page) {
  await scrollTo(page, '[data-testid="reasons"]', 'center');
  await page.locator('[data-testid="reasons"]').first().click();
  for (const reason of ['Claim status', 'Complaint']) {
    await page.locator('.mud-popover-open .mud-list-item', { hasText: reason }).first().click();
    await page.waitForTimeout(400);
  }
  await saveContact(page);
  await scrollTo(page, '[data-testid="reasons"]', 'center');
}

async function linkClaim(page) {
  if (!call.claimId) throw new Error('no claim was found for the member before recording');
  await scrollTo(page, '[data-testid="subjects"]', 'center');
  await typeSlowly(testInput(page, 'subject-id'), call.claimId);
  await typeSlowly(inputIn(labelled(page, 'What they asked')), 'Why a line on this claim paid less than billed');
  await page.locator('[data-testid="link-subject"]').first().click();
  await page.locator('[data-testid="subjects"] tbody tr').filter({ hasText: call.claimId }).first().waitFor({ timeout: 20000 });
}

async function showClaimNote(page) {
  // The notes are on the claim's Notes tab.
  await page.goto(`${BASE_URL}/claims/${encodeURIComponent(call.claimId)}/notes`, { waitUntil: 'load' });
  await page.waitForTimeout(2500);
  await scrollTo(page, '[data-testid="claim-notes"]');
  await page.locator('[data-testid="claim-note"]').first().waitFor({ timeout: 15000 });
}

async function openGrievance(page) {
  await page.goto(`${BASE_URL}${call.contactPath}`, { waitUntil: 'load' });
  await page.waitForTimeout(2500);
  await scrollTo(page, '[data-testid="summary"]', 'center');
  await typeSlowly(testInput(page, 'summary'),
    'Member asked why a line paid less than billed. Explained the fee schedule rate. Member is unhappy with how long the answer took and wants to file a complaint.');
  await page.locator('[data-testid="classification"]').first().click();
  await page.locator('.mud-popover-open .mud-list-item').filter({ hasText: /^\s*Grievance\s*$/ }).first().click();
  await page.waitForTimeout(800);
  await page.locator('[data-testid="save-contact"]').first().click();
  await page.waitForTimeout(2000);
  // The control is the select itself; Medicaid is its default, so only pick it when it shows something else.
  const lob = labelled(page, 'Line of business');
  if (!/Medicaid/.test((await lob.innerText().catch(() => '')) || '')) {
    await lob.click();
    await page.locator('.mud-popover-open .mud-list-item', { hasText: 'Medicaid' }).first().click();
    await page.waitForTimeout(500);
  }
  await typeSlowly(inputIn(labelled(page, 'State (two-letter code)')), 'TX');
  await page.locator('[data-testid="open-case"]').first().click();
  await page.locator('[data-testid="case-receipt"]').first().waitFor({ timeout: 30000 });
  await scrollTo(page, '[data-testid="case-receipt"]', 'center');
}

async function closeContact(page) {
  // The outcome defaults to "Resolved on the call"; a select that holds a value
  // keeps its test id on a hidden input, so find the control by its label.
  const outcome = labelled(page, 'Outcome');
  await outcome.waitFor({ timeout: 15000 });
  await outcome.evaluate((el) => el.scrollIntoView({ block: 'center', behavior: 'smooth' }));
  await page.waitForTimeout(1500);
  await page.locator('[data-testid="close-contact"]').first().click();
  await page.locator('[data-testid="contact-status"]').filter({ hasNotText: 'Open' }).first().waitFor({ timeout: 20000 });
  await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'smooth' }));
  await page.waitForTimeout(800);
}

const CALL_TRACKING = [
  { card: ['Call tracking on Cloud Health Office',
    'A member calls about a claim. The rep records the call, links the claim, and opens a grievance with its clock started from the call. Every record shown is synthetic.'],
    action: pickCallClaim,
    caption: 'One member call, from the first ring to a grievance on its Texas Medicaid clock.' },
  { path: '/service', captionFirst: true, action: startContact,
    caption: 'The phone rings. The rep starts a contact in one click, and fills in the rest as the call goes.' },
  { path: null, captionFirst: true, action: identifyCaller,
    caption: 'The caller is verified and the contact is tied to the member record.' },
  { path: null, captionFirst: true, action: pickReasons,
    caption: 'Why they called, from the plan\'s own reason list: call volume by reason is how service teams report.' },
  { path: null, captionFirst: true, action: linkClaim,
    caption: 'The claim they asked about is linked to the call. Linking it writes a contact note on the claim itself.' },
  { path: null, action: showClaimNote,
    caption: 'The claim\'s own history now shows the call, written by the rep who took it. No one retypes it.' },
  { path: null, captionFirst: true, action: openGrievance,
    caption: 'The member wants to complain. The rep classifies the call as a grievance and opens the case under the Texas Medicaid rules.' },
  { path: null, caption: 'The case counts as received when the call started, not when the paperwork caught up, so its due date is right from the start.' },
  { path: null, captionFirst: true, action: closeContact,
    caption: 'The call closes with its outcome. Nothing is written to the plan\'s core system.' },
  { path: '/service/cases', caption: 'Grievances and appeals opened from calls, waiting for review, each with its rules pinned at intake.' },
  { card: ['Every call classified. Every clock started on time.',
    'Runs beside QNXT, Facets or HealthEdge. Cloud Health Office · cloudhealthoffice.com'],
    caption: 'Synthetic data only. Not a TMHP, HHSC or CMS certification.' },
];

// Appeals and grievances: the queue, an expedited appeal and its record, a
// grievance on its own clock, a case opened from a call, and the timeliness
// view. It reads the cases `tx_demo.py seed-appeals` loads (the Texas demo
// workflow's `appeals` action) and changes at most one thing: it records a
// decision on a case opened from a call, if one is still waiting for review.
const appealsSeen = {}; // record paths found in the list, by scenario number

async function listOpenAppeals(page) {
  await page.getByRole('button', { name: /^\s*Search\s*$/ }).first().click();
  await page.locator('[data-testid="appeal-link"]').first().waitFor({ timeout: 30000 });
  // The seeded cases are numbered TXA-<date>-NN; remember where each one opens.
  for (const link of await page.locator('[data-testid="appeal-link"]').all()) {
    // The newest set wins: an earlier day's cases stay on file beside today's.
    const [, date, n] = (await link.innerText()).replace(/\s+/g, '').match(/-(\d{8})-(\d{2})$/) || [];
    const href = await link.getAttribute('href');
    if (n && href && (!appealsSeen[n] || date > appealsSeen[n].date)) appealsSeen[n] = { href, date };
  }
  await scrollTo(page, '[data-testid="appeal-link"]', 'center');
}

const openAppeal = (n, tab = '') => async (page) => {
  const href = appealsSeen[n]?.href;
  if (!href) throw new Error(`Seeded appeal ${n} is not in the list; run the Texas demo workflow's "appeals" action first`);
  await page.goto(`${BASE_URL}${href}${tab ? `/${tab}` : ''}`, { waitUntil: 'load' });
  await page.locator('[data-testid="appeal-record"]').first().waitFor({ timeout: 30000 });
  await page.locator(`[data-testid="appeal-${tab ? `tab-${tab}` : 'due'}"]`).first().waitFor({ timeout: 30000 });
  await page.waitForTimeout(1200);
};

async function openCaseFromACall(page) {
  // Prefer a case still waiting for review, so the decision is filmed being recorded.
  const rows = page.locator('tr').filter({ has: page.locator('a[href^="/service/cases/"]') });
  await rows.first().waitFor({ timeout: 20000 }).catch(() => {
    throw new Error('No case opened from a call is on file; record the call-tracking walkthrough first');
  });
  const waiting = rows.filter({ hasText: 'Received' });
  const row = (await waiting.count()) ? waiting.first() : rows.first();
  const href = await row.locator('a[href^="/service/cases/"]').first().getAttribute('href');
  await page.goto(`${BASE_URL}${href}`, { waitUntil: 'load' });
  await page.getByText(/Rule pack:/).first().waitFor({ timeout: 30000 });
  await page.waitForTimeout(1200);
}

async function recordCaseDecision(page) {
  const rationale = labelled(page, 'Review outcome and rationale');
  if (!(await rationale.count())) return; // already decided on an earlier take; the recorded decision is on screen
  await rationale.evaluate((el) => el.scrollIntoView({ block: 'center', behavior: 'smooth' }));
  await page.waitForTimeout(800);
  await typeSlowly(inputIn(rationale),
    'Reviewed the call and the claim. The fee schedule answer was correct, but it took three contacts to give. Apology sent and the rep coached.');
  await page.getByRole('button', { name: /Record decision/ }).first().click();
  await page.getByText(/Recorded by/).first().waitFor({ timeout: 30000 });
}

const APPEALS = [
  { card: ['Appeals and grievances on Cloud Health Office',
    'Every case on the deadline its rules set, with the record an auditor asks for. Every record shown is synthetic.'],
    caption: 'Appeals and grievances for a Texas Medicaid plan, from the queue to the record.' },
  { path: '/appeals',
    caption: 'The queue at a glance: what is open, what is overdue, and what comes due this week. Each number opens its cases.' },
  { path: null, action: listOpenAppeals,
    caption: 'Every open case with its type, status, due date and days left, so the closest deadline is never a surprise.' },
  { path: null, action: openAppeal('02'),
    caption: 'An expedited appeal. It is marked as such, it runs on a 72-hour clock, and the record shows when it is due.' },
  { path: null, action: openAppeal('02', 'timeline'),
    caption: 'The timeline: each step on the case, with its time and who took it. This is what an auditor asks to see.' },
  { path: null, action: openAppeal('03'),
    caption: 'A grievance runs on a different clock from an appeal. The software applies the right one; nobody keeps it in a spreadsheet.' },
  { path: '/service/cases', action: openCaseFromACall,
    caption: 'A case opened from a phone call: received when the call started, with the Texas Medicaid rules it runs on pinned to it.' },
  { path: null, captionFirst: true, action: recordCaseDecision,
    caption: 'The reviewer\'s decision and reasoning go on the case, with who recorded it and when. Sending the notice is a separate, approved step.' },
  { path: '/appeals/insights',
    caption: 'Timeliness and outcomes by level, for the period you choose. Each number opens the cases behind it.' },
  { card: ['Every case on its clock. Every step on the record.',
    'Runs beside QNXT, Facets or HealthEdge. Cloud Health Office · cloudhealthoffice.com'],
    caption: 'Synthetic data only. Not a TMHP, HHSC or CMS certification.' },
];

// ── What a claims second look returns (Texas demo data) ─────────────────────
// The shadow run's result as a plan would act on it: the dollars on the
// recovery worklist, who they trace to, one finding reviewed and approved,
// the export for the core's own mass adjustment, and where recovered money shows. The figures in the captions are read from the page, since the
// sample file changes with the day it is generated. Needs the Texas demo's
// `fresh-findings` the same day. Each take approves one more finding.
const found = { amount: null, claims: null, claim: null, lineAmount: null };

async function readFindingTotals(page) {
  await page.locator('[data-testid="findings-tiles"]').first().waitFor({ timeout: 30000 });
  await page.locator('[data-testid="findings-table"] tbody tr').first().waitFor({ timeout: 30000 });
  const tiles = await page.locator('[data-testid="findings-tiles"]').first().innerText();
  const m = tiles.replace(/\s+/g, ' ').match(/Possible overpayments\s*(\$[\d,]+(?:\.\d{2})?)\s*([\d,]+) claims/i);
  if (!m) throw new Error(`could not read the overpayment tile: ${tiles.slice(0, 160)}`);
  [, found.amount, found.claims] = m;
}

const findingRow = (page) => page.locator('[data-testid="findings-table"] tbody tr', {
  has: page.locator('td:first-child', { hasText: new RegExp(`^\\s*${found.claim.split('').map((c) => c.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('\\s*')}\\s*$`) }),
}).first();

// The editor opens with the first allowed status already chosen, so there is
// often nothing to pick. When there is, MudSelect's wrapper does not always
// take a plain click here, so the parts of it are tried in turn.
async function pickNextStatus(page, editor, to) {
  const shown = editor.locator('.mud-select input').first();
  const current = async () => ((await shown.inputValue().catch(() => '')) || (await editor.locator('.mud-select').first().innerText())).trim();
  if ((await current()).endsWith(to)) return;
  const item = page.locator('.mud-popover-open .mud-list-item', { hasText: new RegExp(`^\\s*${to}\\s*$`) }).first();
  for (const part of ['.mud-select .mud-input-slot', '.mud-select .mud-input-control-input-container', '.mud-select input', '.mud-select']) {
    await editor.locator(part).first().click({ timeout: 4000, force: part.endsWith('input') }).catch(() => {});
    if (await item.isVisible().catch(() => false)) break;
  }
  await item.click({ timeout: 8000 });
  await page.waitForTimeout(500);
}

async function moveFinding(page, to, note) {
  if (!found.claim) throw new Error('no finding was approved earlier in this take');
  const row = findingRow(page);
  await row.scrollIntoViewIfNeeded();
  await row.locator('[data-testid="finding-review"]').click();
  const editor = page.locator('[data-testid="finding-editor"]').first();
  await editor.waitFor({ timeout: 15000 });
  await pickNextStatus(page, editor, to);
  if (to === 'Recovered') {
    const amount = editor.locator('input[data-testid="finding-recovered"], [data-testid="finding-recovered"] input').first();
    await amount.waitFor({ timeout: 10000 });
    await typeSlowly(amount, found.lineAmount.replace(/[$,]/g, ''));
  }
  // The editor keeps the last note typed, so the field is emptied before this one goes in.
  const noteField = editor.locator('input[data-testid="finding-note"], [data-testid="finding-note"] input').first();
  await noteField.fill('');
  await typeSlowly(noteField, note);
  await page.waitForTimeout(1200);
  await editor.locator('[data-testid="finding-save"]').click();
  await editor.waitFor({ state: 'detached', timeout: 20000 });
  await findingRow(page).locator('[data-testid="finding-status"]', { hasText: to }).waitFor({ timeout: 20000 });
}

async function approveOneFinding(page) {
  // A finding nobody has reviewed yet, so a second take has one to approve too.
  const fresh = page.locator('[data-testid="findings-table"] tbody tr', {
    has: page.locator('[data-testid="finding-status"]', { hasText: /^\s*New\s*$/ }),
  }).filter({ hasText: /Core paid more/ });
  // The stale rate, not the duplicate claim: the caption and the note are about the fee schedule.
  const priced = fresh.filter({ hasText: /Pricing|fee schedule/i });
  await fresh.first().waitFor({ timeout: 20000 });
  const pick = (await priced.count()) ? priced.first() : fresh.filter({ hasNotText: /Duplicate/i }).first();
  await pick.waitFor({ timeout: 20000 });
  found.claim = (await pick.locator('td').nth(0).innerText()).replace(/\s+/g, '');
  found.lineAmount = (await pick.locator('td').nth(4).innerText()).trim();
  await moveFinding(page, 'Approved', 'Stale 97110 rate confirmed against the 2026 fee schedule.');
}

const RESULTS = [
  { card: ['What a claims second look returns',
    'One claim file from the core. No integration, nothing changed in the core. Every record shown is synthetic.'],
    caption: 'A claims second look on a synthetic Texas Medicaid plan: what it finds, in dollars, and what the plan does with it.' },
  { path: '/shadow-adjudication', mayMentionNotFound: true,
    action: async (page) => {
      await openShadowReport(page);
      // The two tables that answer "where do the differences come from", just below the report's notes.
      const tables = page.getByText('How the answers compare', { exact: true }).first();
      await tables.waitFor({ timeout: 15000 });
      // One jump, not two smooth scrolls: a second scroll started at once cancels the first.
      await tables.evaluate((el) => window.scrollTo({ top: el.getBoundingClientRect().top + window.scrollY - 90, behavior: 'smooth' }));
      await page.waitForTimeout(1200);
    },
    caption: 'The core\'s claim file came in last night\'s drop. CHO priced every claim again against the plan\'s own fee schedule and compared the answers.' },
  { path: '/shadow-adjudication/findings', action: readFindingTotals, mayMentionNotFound: true, captions: [
    { get text() {
      return found.amount
        ? `The result: ${found.amount} in possible overpayments on ${found.claims} claims, from one month of claims for 120 members.`
        : 'The result: every claim the core may have overpaid, with the total, from one month of claims for 120 members.';
    } },
    { action: (page) => scrollTo(page, '[data-testid="findings-table"]'),
      text: 'Each finding is one claim with its reason. Here: a duplicate payment, and claims paid above the plan\'s fee schedule.' },
    { action: (page) => scrollTo(page, '[data-testid="findings-providers"]', 'center'),
      text: 'By provider, the pattern is plain: nearly all of them are one therapy provider, on one code still paid at last year\'s rate.' },
  ] },
  { path: null, mayMentionNotFound: true, captionFirst: true,
    action: async (page) => { await scrollTo(page, '[data-testid="findings-list"]'); await approveOneFinding(page); },
    caption: 'The analyst checks the finding against the fee schedule and approves it. CHO keeps who decided, when and why.' },
  { path: null, mayMentionNotFound: true,
    action: async (page) => {
      // The export button and the approved row together, clear of the app bar.
      const exportButton = page.locator('[data-testid="findings-export"]').first();
      await exportButton.waitFor({ timeout: 15000 });
      await exportButton.evaluate((el) => window.scrollTo({ top: el.getBoundingClientRect().top + window.scrollY - 110, behavior: 'smooth' }));
      await page.waitForTimeout(1000);
    },
    caption: 'Approved findings export as one file for the core\'s own mass adjustment. The core stays the system of record.' },
  // Recording the recovered amount is left out: the amount field refuses typed input from the recorder.
  { path: null, mayMentionNotFound: true, action: (page) => scrollTo(page, '[data-testid="findings-tiles"]', 'center'),
    caption: 'Found, confirmed and recovered sit side by side. When the core\'s adjustment pays back, the recovered amount is recorded against the finding.' },
  { card: ['Your number comes from your own claim file.',
    'The sample\'s pricing error was planted to show the method. A first run on your file is free. Cloud Health Office · cloudhealthoffice.com'],
    caption: 'Synthetic data only. CHO never changes a claim in the core and never contacts a provider.' },
];

// ── A backdated rate change, sized against paid claims (Texas demo data) ────
// Rate change reprocessing: the recorded fee schedule change, one click to
// measure it against claims already paid, who is owed what, and the step that
// claim list that goes back to the core. Nothing is adjusted on camera. Needs the Texas demo's
// `rate-change` action the same day (and `seed` afterwards to undo it).
const owed = { claims: null, amount: null };

async function measureRateChange(page) {
  // The STAR schedule's change that raised a rate; each seed also records a no-change reload.
  const row = page.locator('[data-testid="change-row"]').filter({ hasText: /STAR \(synthetic\)/ }).filter({ hasText: /1 up/ }).first();
  await row.waitFor({ timeout: 30000 }).catch(() => {
    throw new Error('No recorded rate increase on the STAR schedule; run the Texas demo workflow\'s "rate-change" action first');
  });
  await row.scrollIntoViewIfNeeded();
  await page.waitForTimeout(1500);
  await row.locator('[data-testid="measure-button"]').click();
  await page.locator('[data-testid="impact-detail"]').first().waitFor({ timeout: 120000 });
  await page.locator('[data-testid="impact-underpaid"]').first().waitFor({ timeout: 30000 });
  const tile = (await page.locator('[data-testid="impact-underpaid"]').first().innerText()).replace(/\s+/g, ' ');
  const m = tile.match(/^\s*([\d,]+)\s+Underpaid\s*·\s*(\$[\d,]+(?:\.\d{2})?)/i);
  if (m) [, owed.claims, owed.amount] = m;
  await page.waitForTimeout(1200);
}

const RATE_CHANGE = [
  { card: ['A backdated rate change, sized in a minute',
    'The State raises a rate and makes it effective months ago. Which paid claims does it touch, and what is owed? Every record shown is synthetic.'],
    caption: 'A backdated rate change on a synthetic Texas Medicaid plan, from the new fee schedule to the claims that were paid too little.' },
  { path: '/retro-rate', mayMentionNotFound: true,
    action: async (page) => {
      // Point at the change the video measures: the newest STAR row that raised a rate.
      const row = page.locator('[data-testid="change-row"]').filter({ hasText: /STAR \(synthetic\)/ }).filter({ hasText: /1 up/ }).first();
      await row.waitFor({ timeout: 30000 });
      await row.hover();
    },
    caption: 'The new fee schedule is loaded, and the change is on record: which schedule, which codes, and whether each rate went up or down.' },
  { path: null, mayMentionNotFound: true, captionFirst: true, action: measureRateChange,
    caption: 'One click prices every affected paid claim again at the new rate. Nothing is changed.' },
  { path: null, mayMentionNotFound: true, action: (page) => scrollTo(page, '[data-testid="impact-detail"]'), captions: [
    { get text() {
      return owed.amount
        ? `The answer: ${owed.claims} claims were paid at the old rate, and providers are owed ${owed.amount}.`
        : 'The answer: how many claims were paid at the old rate, and what providers are owed.';
    } },
    { action: (page) => scrollTo(page, '[data-testid="impact-providers"]', 'center'),
      text: 'By provider, largest first: who is owed, and how much.' },
    { action: (page) => scrollTo(page, '[data-testid="impact-csv"]', 'center'),
      text: 'And claim by claim: what the core paid, what it pays at the new rate, and the difference.' },
  ] },
  { path: null, mayMentionNotFound: true, action: async (page) => {
      // The message is the last thing on the page, so the caption would cover it:
      // add room below it, then bring it up to the middle of the screen.
      await page.evaluate(() => {
        if (document.getElementById('wt-bottom-room')) return;
        const room = document.createElement('div');
        room.id = 'wt-bottom-room';
        room.style.height = '320px';
        document.body.appendChild(room);
      });
      await scrollTo(page, '[data-testid="impact-core-only"]', 'center');
    },
    caption: 'The core paid these claims, so they are corrected there. The claim list downloads as one file for its mass adjustment.' },
  { card: ['What a rate change costs, before anyone opens a spreadsheet.',
    'The sample rate change was made up to show the method. Cloud Health Office · cloudhealthoffice.com'],
    caption: 'Synthetic data only. No claim was adjusted in this video.' },
];

// ── Documents (Texas demo data) ─────────────────────────────────────────────
// Provider records and plan letters in one catalog: the payment dispute's 275
// records (also linked to the disputed claim) beside its acknowledgment
// letter, the access log, a 275 that no claim has announced held for filing,
// filed by hand on the claim, and the letters the plan has sent. Needs the
// Texas demo's `seed` and `tx_demo.py seed-documents` (the workflow runs it).
// Each take files the held 275; seed-documents holds a new one.

// Outline one thing on screen, clearing the last outline.
// Centred, so the caption at the foot of the screen never covers it.
async function highlight(locator) {
  const target = locator.first();
  await target.waitFor({ timeout: 30000 });
  await target.evaluate((el) => {
    document.querySelectorAll('[data-wt-highlight]').forEach((n) => {
      n.style.outline = ''; n.removeAttribute('data-wt-highlight');
    });
    el.setAttribute('data-wt-highlight', '1');
    el.style.outline = '3px solid #f59e0b';
    el.style.outlineOffset = '-3px';
    el.scrollIntoView({ block: 'center', behavior: 'smooth' });
  });
  await target.page().waitForTimeout(900);
}

const docRow = (page, text) => page.locator('[data-testid="documents-table"] tbody tr').filter({ hasText: text }).first();

async function openDisputeDocuments(page) {
  await page.goto(`${BASE_URL}/appeals`, { waitUntil: 'load' });
  await page.waitForTimeout(2500);
  await listOpenAppeals(page);
  await openAppeal('04', 'documents')(page);
  await docRow(page, 'X12-275').waitFor({ timeout: 30000 }).catch(() => {
    throw new Error('No 275 on the payment dispute; run tx_demo.py seed-documents first');
  });
  await highlight(docRow(page, 'X12-275'));
}

async function openHeldAttachment(page) {
  await page.locator('[data-testid="held-table"]').first().waitFor({ timeout: 30000 }).catch(() => {
    throw new Error('Nothing is held; run tx_demo.py seed-documents first');
  });
  const rows = page.locator('[data-testid="held-table"] tbody tr');
  call.heldRow = call.npi ? rows.filter({ hasText: call.npi }).first() : rows.first();
  await highlight(call.heldRow);
}

async function fileHeldAttachment(page) {
  if (!call.claimId) throw new Error('no claim to file the held attachment on');
  await call.heldRow.locator('[data-testid^="held-file-"]').first().click();
  const claimId = testInput(page, 'held-claim-id');
  await claimId.waitFor({ timeout: 15000 });
  await typeSlowly(claimId, call.claimId);
  await typeSlowly(testInput(page, 'held-reason'), 'Same patient, date of service and provider as the claim; the control number was mistyped.');
  await page.locator('[data-testid="held-confirm"]').first().click();
  await page.locator('[data-testid="held-filed"]').first().waitFor({ timeout: 30000 });
  await highlight(page.locator('[data-testid="held-filed"]'));
}

async function openClaimDocuments(page) {
  await page.goto(`${BASE_URL}/claims/${encodeURIComponent(call.claimId)}/documents`, { waitUntil: 'load' });
  await page.locator('[data-testid="claim-tab-documents"]').first().waitFor({ timeout: 30000 });
  await docRow(page, 'X12-275').waitFor({ timeout: 30000 });
  await highlight(docRow(page, 'X12-275'));
}

const DOCUMENTS = [
  { card: ['Documents on Cloud Health Office',
    'Provider records, plan letters and case files, each on the records it belongs to, with every read logged. Every record shown is synthetic.'],
    action: pickCallClaim,
    caption: 'Where a plan\'s documents live: attachments, letters and case files for claims, authorizations and appeals.' },
  { path: null, action: openDisputeDocuments, captions: [
    { text: 'A payment dispute in review. The provider\'s records arrived as an X12 275 naming this case, and were filed on it.' },
    { action: (page) => highlight(docRow(page, 'X12-275').locator('td[data-label="Also linked to"]')),
      text: 'The same file is linked to the disputed claim. One copy, opened from either record.' },
    { action: (page) => highlight(docRow(page, 'Generated')),
      text: 'The acknowledgment letter, rendered from a template a second person approved, is stored on the case as it was sent.' },
  ] },
  { path: null, action: openAppeal('04', 'access-log'),
    caption: 'The access log: every read of this appeal, its history and its documents, with who and when.' },
  { path: '/admin/unmatched-attachments', action: openHeldAttachment,
    caption: 'This 275 carries a control number that matches no claim. It is held under its provider, with the days left before it must be rejected.' },
  { path: null, captionFirst: true, action: fileHeldAttachment,
    caption: 'A staff member files it on the right claim. It can only go on a claim from the same provider, so one provider\'s records never land on another\'s patient.' },
  { path: null, action: openClaimDocuments,
    caption: 'Now the records are on the claim the examiner works.' },
  { path: '/correspondence', mayMentionNotFound: true,
    caption: 'Every letter the plan sends: from versioned, approved templates, checked, and stored write-once in the same catalog.' },
  { card: ['Every document on the record it belongs to.',
    'Runs beside QNXT, Facets or HealthEdge. Cloud Health Office · cloudhealthoffice.com'],
    caption: 'Synthetic data only. No real patient, provider or plan.' },
];

// ── AI claims examiner (synthetic NCCI bundling claim) ──────────────────────
// One claim from the AI examiner demo script: the work queue's AI column, the
// advisory note on the claim, the lines it is about, the examiner upholding
// the bundling edit, the agreement CHO records, and the immutable AI record.
// The workflow submits the claim first (`cho_demo.py seed-ai-claim`) and passes
// its id as AI_CLAIM_ID, with CLAIMS_URL and CHO_TOKEN for the AI record.
// Recording resolves that claim, so each take needs a fresh one.
const AI_CLAIM_ID = process.env.AI_CLAIM_ID || '';

async function aiFetch(pathAndQuery) {
  const res = await fetch(`${process.env.CLAIMS_URL}${pathAndQuery}`, {
    headers: { Authorization: `Bearer ${process.env.CHO_TOKEN}`, 'X-Tenant-ID': TENANT, Accept: 'application/json' } });
  if (!res.ok) throw new Error(`claims-service answered HTTP ${res.status} for ${pathAndQuery.split('?')[0]}`);
  return res.json();
}

async function aiQueueRow(page) {
  if (!AI_CLAIM_ID) throw new Error('AI_CLAIM_ID is not set; run cho_demo.py seed-ai-claim first');
  await page.locator('text=NCCI/MUE Edit Failures').first().click();
  await page.waitForTimeout(1500);
  // The queue lists the oldest first; the demo claim is new, so flip the order if it isn't on the page.
  const row = page.locator(`tbody tr:has(a[href*="${encodeURIComponent(AI_CLAIM_ID)}"])`).first();
  if (!(await row.count())) {
    await page.locator('th', { hasText: 'Days in Queue' }).locator('.mud-table-sort-label').first().click();
    await page.waitForTimeout(1500);
  }
  await highlight(row);
  return row;
}

async function aiHoverAdvisory(page) {
  const row = await aiQueueRow(page);
  await row.locator('td[data-label="AI Advisory"] .mud-chip').first().hover();
  await page.waitForTimeout(1500);
}

const aiPanel = (page) => page.locator('.mud-paper', { hasText: 'AI Claims Examiner Advisory' }).last();

async function aiOpenClaim(page) {
  await page.goto(`${BASE_URL}/claims/${encodeURIComponent(AI_CLAIM_ID)}/summary`, { waitUntil: 'load' });
  await page.waitForTimeout(2500);
  await highlight(aiPanel(page));
}

async function aiShowAdvice(page) {
  await highlight(aiPanel(page).locator('text=Decision support only').first());
}

async function aiShowLines(page) {
  await page.goto(`${BASE_URL}/claims/${encodeURIComponent(AI_CLAIM_ID)}/lines`, { waitUntil: 'load' });
  await page.waitForTimeout(2500);
  await scrollTo(page, '[data-testid="claim-tab-lines"]');
}

async function aiUphold(page) {
  await page.goto(`${BASE_URL}/claims/${encodeURIComponent(AI_CLAIM_ID)}/edits`, { waitUntil: 'load' });
  await page.waitForTimeout(2500);
  await highlight(page.locator('[data-testid="edit-row"]').filter({ hasText: 'NE001' }));
  await page.waitForTimeout(2500);
  await page.locator('[data-testid="finish"]').first().click();
  await page.locator('[data-testid="finish-summary"]').first().waitFor({ timeout: 15000 });
  await highlight(page.locator('[data-testid="finish-summary"]'));
  await page.waitForTimeout(2500);
  await page.locator('[data-testid="finish-confirm"]').first().click();
  await page.locator('[data-testid="finish-summary"]').first().waitFor({ state: 'detached', timeout: 30000 });
  await page.waitForTimeout(2000);
}

async function aiShowAgreement(page) {
  await page.goto(`${BASE_URL}/claims/${encodeURIComponent(AI_CLAIM_ID)}/summary`, { waitUntil: 'load' });
  await page.waitForTimeout(2500);
  await highlight(page.locator('.mud-paper', { hasText: 'AI advisory feedback' }).last());
}

async function aiShowRecord(page) {
  const audit = await aiFetch(`/api/claims/${encodeURIComponent(AI_CLAIM_ID)}/ai-examination/audit`);
  const run = Array.isArray(audit) ? audit[0] : audit; // newest first
  if (!run) throw new Error('no AI examination record for the claim');
  const rows = [
    ['Recommendation', run.recommendedDisposition],
    ['Confidence', `${Math.round((run.confidenceScore || 0) * 100)}%`],
    ['NCCI edit', `${run.ruleId || ''} ${run.column1Code || ''} / ${run.column2Code || ''}`],
    ['Model', run.modelId],
    ['Prompt version', run.promptVersion],
    ['Generated', run.generatedAt],
    ['Examiner', run.examinerAgreement ? `${run.examinerAgreement} by ${run.examinerUserId || 'examiner'}` : 'no decision recorded'],
    ['Decided', run.examinerActedAt || ''],
  ].map(([k, v]) => `<tr><td style="padding:8px 24px 8px 0;color:#9fb6cf">${escapeHtml(k)}</td><td style="padding:8px 0">${escapeHtml(v ?? '')}</td></tr>`).join('');
  await page.setContent(`<!doctype html><html><body style="margin:0;height:100vh;display:flex;flex-direction:column;
    justify-content:center;align-items:center;background:#0f2742;color:#fff;font-family:system-ui,sans-serif">
    <div style="font-size:30px;font-weight:700;margin-bottom:6px">AI examination record</div>
    <div style="font-size:18px;color:#cfe0f2;margin-bottom:24px">Kept unchanged for every AI run; only the examiner's decision is added, once</div>
    <table style="font-size:22px;border-collapse:collapse">${rows}</table></body></html>`);
}

const AI_EXAMINER = [
  { card: ['An AI claims examiner that a person oversees',
    'One synthetic NCCI bundling claim on Cloud Health Office. Every record shown is invented.'],
    caption: 'Synthetic data. The AI advises; a claims examiner decides.' },
  { path: '/work-queues', action: aiQueueRow, mayMentionNotFound: true,
    caption: 'Bundling edits fill a claims team\'s work queue. In Cloud Health Office, an AI examiner reads each claim first.' },
  { path: null, action: aiHoverAdvisory, mayMentionNotFound: true,
    caption: 'Before anyone opens this claim, the examiner already has a recommendation and the reason behind it.' },
  { path: null, action: aiOpenClaim, mayMentionNotFound: true,
    caption: 'The recommendation in plain words: what to do, how sure it is, and the NCCI policy it relied on.' },
  { path: null, action: aiShowAdvice, mayMentionNotFound: true,
    caption: 'It\'s advice. The claim is still pended, and the AI never pays or denies a claim.' },
  { path: null, action: aiShowLines, mayMentionNotFound: true,
    caption: 'The examiner checks it against the claim: an appendectomy and a lysis of adhesions, the same day, no 59 or X modifier.' },
  { path: null, captionFirst: true, action: aiUphold, mayMentionNotFound: true,
    caption: 'The examiner upholds the bundling edit. The provider can resubmit with the operative note and the right modifier.' },
  { path: null, action: aiShowAgreement, mayMentionNotFound: true,
    caption: 'Cloud Health Office records whether the examiner agreed with the AI, who decided, and when.' },
  { path: null, action: aiShowRecord, mayMentionNotFound: true,
    caption: 'Every AI recommendation is kept with the model and prompt that produced it, so a plan can measure how often examiners agree.' },
  { card: ['The AI sees codes, dates and amounts, never a member\'s name or address',
    'For a live plan it stays off until a business associate agreement with Anthropic is signed. Cloud Health Office · cloudhealthoffice.com'],
    caption: 'To see what CHO finds on your own claims, ask for a free claims savings estimate.' },
];

const WALKTHROUGHS = {
  'prior-auth': PRIOR_AUTH, 'full-tour': FULL_TOUR, texas: TEXAS,
  'cms0057-prior-auth': CMS0057_PA, 'shadow-adjudication': SHADOW,
  'call-tracking': CALL_TRACKING,
  'appeals-grievances': APPEALS,
  'claims-results': RESULTS,
  'rate-change': RATE_CHANGE,
  documents: DOCUMENTS,
  'ai-examiner': AI_EXAMINER,
};

async function showCaption(page, text, index, total) {
  await page.evaluate(({ text, index, total }) => {
    let box = document.getElementById('cho-walkthrough-caption');
    if (!box) {
      box = document.createElement('div');
      box.id = 'cho-walkthrough-caption';
      Object.assign(box.style, {
        position: 'fixed', left: '50%', bottom: '28px', transform: 'translateX(-50%)', zIndex: '2147483647',
        maxWidth: '78%', padding: '14px 22px', borderRadius: '10px', background: 'rgba(17, 24, 39, 0.88)',
        color: '#fff', font: '500 20px/1.4 system-ui, sans-serif', boxShadow: '0 6px 24px rgba(0,0,0,0.25)',
        pointerEvents: 'none',
      });
      document.body.appendChild(box);
    }
    box.textContent = `${index}/${total}  ${text}`;
  }, { text, index, total });
}

// Each step's captions as { text, say?, action? }. A one-caption step may give
// its spoken wording as `say`; `text` may be a getter filled in while recording.
const captionsOf = (step) => step.captions || [{ text: step.caption, say: step.say }];

// LINES_ONLY=1 writes the walkthrough's narration script without a browser
// (captions filled in while recording show their fallback wording).
async function listLines(steps) {
  const timeline = steps.flatMap(captionsOf).map((c, i) => ({ index: i + 1, text: c.text, say: c.say, startMs: 0, endMs: 0 }));
  await writeCaptionTracks(OUT, WALKTHROUGH, timeline);
  console.log(`${timeline.length} lines written to ${path.join(OUT, `${WALKTHROUGH}.lines.txt`)}`);
}

async function main() {
  const steps = WALKTHROUGHS[WALKTHROUGH];
  if (!steps) throw new Error(`Unknown WALKTHROUGH "${WALKTHROUGH}". Use one of: ${Object.keys(WALKTHROUGHS).join(', ')}`);
  await mkdir(OUT, { recursive: true });
  if (process.env.LINES_ONLY) return listLines(steps);
  const voice = createVoice(OUT);
  if (voice.kind !== 'none') await mkdir(path.join(OUT, 'voice'), { recursive: true });
  console.log(`Narration config: ${voice.describe}`); // the voice source and name, no claim data

  const headers = HEADERS;

  const browser = await chromium.launch();
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    recordVideo: { dir: OUT, size: { width: 1440, height: 900 } },
    extraHTTPHeaders: headers,
  });
  const page = await context.newPage();
  // The video starts with the page; caption times are measured from here.
  const videoStart = Date.now();
  const timeline = [];
  const failures = [];

  // The demo portal's local sign-in sets the session cookie and redirects.
  await page.goto(`${BASE_URL}/local-demo/sign-in?redirectUri=${encodeURIComponent('/demo')}`, { waitUntil: 'load' });

  const total = steps.reduce((n, step) => n + captionsOf(step).length, 0);
  let shown = 0;
  // Puts the next caption up with its spoken line: the audio is made first, so
  // the caption and the voice start together.
  const startLine = async (caption) => {
    shown += 1;
    const text = caption.text;
    let clip = null;
    try {
      clip = await voice.clipFor(shown, caption.say || text);
    } catch (err) {
      failures.push(`voice for caption ${shown}: ${err.message.split('\n')[0]}`);
    }
    await showCaption(page, text, shown, total);
    const startMs = Date.now() - videoStart;
    const hold = holdMs(clip ? clip.ms : null, PAUSE_MS);
    timeline.push({ index: shown, text, say: caption.say, startMs, endMs: startMs + hold,
      audio: clip ? path.relative(OUT, clip.file) : null, audioMs: clip ? clip.ms : null });
    return { endAt: videoStart + startMs + hold };
  };
  const attempt = async (label, action) => {
    try {
      await action(page);
      await page.waitForTimeout(1500);
    } catch (err) {
      failures.push(`${label}: ${err.message.split('\n')[0]}`);
    }
  };
  for (const [i, step] of steps.entries()) {
    const label = step.card ? 'title' : step.path || steps.slice(0, i).reverse().find((s) => s.path)?.path || '/';
    let response = null;
    if (step.card) {
      await titleCard(page, ...step.card);
    } else if (step.path) {
      response = await page.goto(`${BASE_URL}${step.path}`, { waitUntil: 'load' });
      // Blazor renders after the circuit connects; give it a moment to fill the page.
      await page.waitForTimeout(2500);
    }
    // A captionFirst step puts its caption up before it acts, so typing and
    // clicking are filmed under the caption that describes them.
    // Its line starts with it, so the voice describes the action as it happens.
    let early = null;
    if (step.captionFirst) early = await startLine(captionsOf(step)[0]);
    if (step.action) await attempt(label, step.action);
    if (!step.card) {
      const body = (await page.textContent('body')) || '';
      if ((step.path && (!response || response.status() >= 400))
          || (step.mayMentionNotFound ? /could not be loaded|error occurred|unable to connect|failed to load/i
            : /not found|could not be loaded|error occurred|unable to connect|failed to load/i).test(body)) {
        failures.push(`${label} (HTTP ${response ? response.status() : 'n/a'})`);
      }
    }
    for (const caption of captionsOf(step)) {
      if (caption.action) await attempt(label, caption.action);
      const line = early || await startLine(caption);
      early = null;
      await page.screenshot({ path: path.join(OUT, `${String(shown).padStart(2, '0')}${label.replace(/[^a-z0-9]+/gi, '-')}.png`) });
      // Hold until the line has been spoken (the fixed pause when there is no voice).
      await page.waitForTimeout(Math.max(0, line.endAt - Date.now()));
    }
  }
  const videoMs = Date.now() - videoStart;

  const video = page.video();
  await context.close();
  await browser.close();
  if (video) await rename(await video.path(), path.join(OUT, `${WALKTHROUGH}.webm`));
  if (timeline.length) timeline[timeline.length - 1].endMs = Math.max(timeline[timeline.length - 1].endMs, videoMs);
  await writeCaptionTracks(OUT, WALKTHROUGH, timeline);

  console.log(`Recorded ${total} captions over ${steps.length} steps to ${OUT}`);
  if (failures.length) {
    console.error(`These steps failed to render cleanly; check the screenshots:\n  ${failures.join('\n  ')}`);
    process.exitCode = 1;
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
