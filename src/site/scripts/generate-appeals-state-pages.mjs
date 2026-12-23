/**
 * Generates the State appeals reference pages under insights/medicaid-appeals/
 * from the rule packs the appeals service ships
 * (src/services/appeals-service/RulePacks).
 *
 * Why generated: the deadlines on these pages must be the same ones the
 * product enforces. Reading them from the rule packs means a page can never
 * quote a clock, a unit or a citation the pack does not carry.
 *
 * This is NOT part of `npm run build`. The output is committed, so the site
 * build never depends on the services tree and each page's sitemap lastmod is
 * its own git history. Re-run after a rule pack changes:
 *
 *     node scripts/generate-appeals-state-pages.mjs
 *
 * State context that the product does not enforce (who hears the fair hearing,
 * what follows it, notable State rules) comes from scripts/appeals-state-context.mjs.
 * A State with no entry there renders exactly as it did before that file existed.
 *
 * Texas is hand-written (insights/medicaid-appeals/texas.html) and is used here
 * only as the source of the page chrome (head assets, nav, footer). It is never
 * overwritten.
 */
import { readFileSync, writeFileSync, readdirSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import STATE_CONTEXT from './appeals-state-context.mjs';

const SITE = join(dirname(fileURLToPath(import.meta.url)), '..');
const PACKS = join(SITE, '..', 'services', 'appeals-service', 'RulePacks');
const OUT = join(SITE, 'insights', 'medicaid-appeals');
const ORIGIN = 'https://cloudhealthoffice.com';
const HUB = '/insights/medicaid-appeals/';

const STATES = {
  AZ: { name: 'Arizona', slug: 'arizona', agency: 'AHCCCS' },
  CA: { name: 'California', slug: 'california', agency: 'DHCS' },
  CO: { name: 'Colorado', slug: 'colorado', agency: 'HCPF' },
  FL: { name: 'Florida', slug: 'florida', agency: 'AHCA' },
  IL: { name: 'Illinois', slug: 'illinois', agency: 'HFS' },
  MI: { name: 'Michigan', slug: 'michigan', agency: 'MDHHS' },
  NY: { name: 'New York', slug: 'new-york', agency: 'the Department of Health' },
  OH: { name: 'Ohio', slug: 'ohio', agency: 'ODM' },
  OK: { name: 'Oklahoma', slug: 'oklahoma', agency: 'OHCA' },
};

const esc = (v) => String(v).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
const loadPack = (file) => JSON.parse(readFileSync(file, 'utf8').replace(/^\s*\/\/.*$/gm, ''));

const UNIT = { calendarDays: 'calendar day', businessDays: 'business day', workingDays: 'working day', hours: 'hour', months: 'month' };
const FROM = { notice: 'from the notice', decision: 'from the decision', informationReceived: 'from receipt of the information needed' };
const OWNER = { plan: 'Plan', state: 'State', regulator: 'Regulator', independentReviewer: 'Independent reviewer', arbitrator: 'Arbitrator', court: 'Court' };

function span(c) {
  const unit = UNIT[c.unit];
  if (!unit) throw new Error(`Unknown unit "${c.unit}"`);
  return `${c.amount} ${unit}${c.amount === 1 ? '' : 's'}`;
}
function clockText(c, { withFrom = true } = {}) {
  if (!c) return null;
  let t = span(c);
  if (withFrom && c.from) {
    if (!FROM[c.from]) throw new Error(`Unknown clock start "${c.from}"`);
    t += ` ${FROM[c.from]}`;
  }
  return t;
}
const noteOf = (c) => (c?.note ? ` <span class="note">${esc(c.note)}</span>` : '');

function build(pack, place) {
  const ctx = STATE_CONTEXT[place.slug];
  // Context sources come first so the rule pack's own list keeps its order and
  // the context's extra sources are appended after it.
  const allSources = { ...pack.sources, ...(ctx?.sources ?? {}) };
  const usedCtxSources = new Set();
  const cite = (key) => {
    if (!key) return '';
    const s = allSources[key];
    if (!s) throw new Error(`${pack.id}: source "${key}" is not in sources`);
    return s.url ? `<a href="${esc(s.url)}">${esc(s.citation)}</a>` : esc(s.citation);
  };
  const cites = (...keys) => [...new Set(keys.filter(Boolean))].map(cite).join('; ');
  const row = (label, value, source) => `              <tr><th scope="row">${esc(label)}</th><td>${value}</td><td>${source || '&mdash;'}</td></tr>`;

  const a = pack.memberAppeal;
  const g = pack.memberGrievance;
  const p = pack.providerDispute;
  const isMedicaid = pack.lineOfBusiness === 'medicaid';
  const member = isMedicaid ? 'member' : 'enrollee';
  const hearing = a.fairHearingRequestWindow;

  // ── Member appeal rows ───────────────────────────────────────────────────
  const appealRows = [];
  if (a.filingWindow) appealRows.push(row('File an appeal', `Within ${clockText(a.filingWindow)}${noteOf(a.filingWindow)}`, cite(a.filingWindow.source)));
  if (a.acknowledgment) appealRows.push(row('Acknowledge', `Within ${clockText(a.acknowledgment)}${noteOf(a.acknowledgment)}`, cite(a.acknowledgment.source)));
  if (a.acknowledgmentExpedited) appealRows.push(row('Acknowledge (expedited)', `Within ${clockText(a.acknowledgmentExpedited)}`, cite(a.acknowledgmentExpedited.source)));
  if (a.resolution) appealRows.push(row('Resolve (standard)', `${clockText(a.resolution)}${noteOf(a.resolution)}`, cite(a.resolution.source)));
  if (a.resolutionExpedited) appealRows.push(row('Resolve (expedited)', `${clockText(a.resolutionExpedited)}${noteOf(a.resolutionExpedited)}`, cite(a.resolutionExpedited.source)));
  if (a.extension) {
    const e = a.extension;
    let t = e.maxDays > 0 ? `Up to ${e.maxDays} calendar days` : 'None';
    if (e.requiresStateApproval) t += ', with State approval';
    if (e.writtenNotice) t += `; written notice within ${span(e.writtenNotice)} when the plan extends`;
    if (e.writtenNotice?.note) t += ` <span class="note">${esc(e.writtenNotice.note)}</span>`;
    appealRows.push(row('Extension', t + noteOf(e), cites(e.source, e.writtenNotice?.source)));
  }
  if (a.continuationRequestWindow) appealRows.push(row('Keep services during the appeal', `Ask within ${clockText(a.continuationRequestWindow)}${noteOf(a.continuationRequestWindow)}`, cite(a.continuationRequestWindow.source)));
  if (hearing) appealRows.push(row('State fair hearing', `Request within ${clockText(hearing)}`, cite(hearing.source)));
  const MISSED = {
    deemedExhaustion: `The ${member} may go straight to the State fair hearing (deemed exhaustion)`,
    deemedDenied: 'The appeal is treated as denied, which opens the next level',
    autoForwardToExternalReview: 'The plan must forward the case to the independent review entity itself',
  };
  if (a.onMissed) {
    if (!MISSED[a.onMissed]) throw new Error(`Unknown onMissed "${a.onMissed}"`);
    appealRows.push(row('If the plan misses its deadline', MISSED[a.onMissed], ''));
  }

  // ── Level chains ─────────────────────────────────────────────────────────
  // A step marked `alt` runs beside the one before it rather than after it, so
  // it is drawn with a plus, not an arrow. In Medicaid an independent review is
  // an option alongside the State fair hearing; in Medicare Advantage it is the
  // next level. Plan-defined provider paths are alternatives, not a sequence.
  const chainSteps = (steps) => steps.map((s, i) => (s.alt
    ? `<span class="step alt">${i ? '+ ' : ''}${esc(s.name)}</span>`
    : `${i ? '<span class="arrow">→</span>' : ''}<span class="step">${esc(s.name)}</span>`)).join('');
  const memberChain = [{ name: 'Plan appeal' }, ...(a.chain ?? []).map((c, i) => ({ name: c.name, alt: isMedicaid && i > 0 && c.owner === 'independentReviewer' }))];
  const providerChain = (p?.chain ?? []).map((c, i) => ({ name: c.name, alt: Boolean(p.planDefined) && i > 0 }));
  const levelRows = (chain) => chain.map((c) => {
    const bits = [];
    if (c.requestWindow) bits.push(`Request within ${clockText(c.requestWindow)}`);
    if (c.decision) bits.push(`Decided in ${span(c.decision)}`);
    if (c.binding) bits.push('Binding');
    if (c.note) bits.push(esc(c.note));
    if (!OWNER[c.owner]) throw new Error(`Unknown owner "${c.owner}"`);
    return `              <tr><th scope="row">${esc(c.name)}</th><td>${OWNER[c.owner]}</td><td>${bits.join('. ') || '&mdash;'}</td><td>${cites(c.source, c.requestWindow?.source, c.decision?.source) || '&mdash;'}</td></tr>`;
  });

  // ── Grievance rows ───────────────────────────────────────────────────────
  const grievanceRows = [];
  if (g?.acknowledgment) grievanceRows.push(row('Acknowledge', `Within ${clockText(g.acknowledgment)}${noteOf(g.acknowledgment)}`, cite(g.acknowledgment.source)));
  if (g?.resolution) grievanceRows.push(row('Resolve (standard)', `${clockText(g.resolution)}${noteOf(g.resolution)}`, cite(g.resolution.source)));
  if (g?.resolutionExpedited) grievanceRows.push(row('Resolve (expedited)', `${clockText(g.resolutionExpedited)}${noteOf(g.resolutionExpedited)}`, cite(g.resolutionExpedited.source)));
  if (g?.extension) {
    const e = g.extension;
    let t = e.maxDays > 0 ? `Up to ${e.maxDays} calendar days` : 'None';
    if (e.requiresStateApproval) t += ', with State approval';
    if (e.writtenNotice) t += `; written notice within ${span(e.writtenNotice)} when the plan extends`;
    grievanceRows.push(row('Extension', t + noteOf(e), cites(e.source, e.writtenNotice?.source)));
  }
  for (const v of g?.variants ?? []) grievanceRows.push(row(v.name, `${clockText(v.clock)}${noteOf(v.clock)}`, cite(v.clock.source)));

  const providerClockRows = (p?.clocks ?? []).map((c) => row(c.name, `${clockText(c.clock)}${noteOf(c.clock)}`, cite(c.clock.source)));

  // ── Recoupment ───────────────────────────────────────────────────────────
  const HOLD = { required: 'Hold required', partial: 'Partial hold', notStated: 'No hold stated', unknown: 'No hold found' };
  const recoupment = (pack.recoupment ?? []).map((r) => {
    if (!HOLD[r.hold]) throw new Error(`Unknown hold "${r.hold}"`);
    const when = r.effectiveFrom ? ` (from ${longDate(r.effectiveFrom)})` : '';
    return `          <li><strong>${HOLD[r.hold]}${when}.</strong> ${esc(r.summary)} <span class="src-inline">(${cite(r.source)})</span></li>`;
  });

  const list = (items) => items.map((n) => `          <li>${esc(n)}</li>`).join('\n');
  const conflicts = (pack.conflicts ?? []).map((c) => `              <tr><th scope="row">${esc(c.item)}</th><td>${esc(c.enforced)}</td><td>${esc(c.alternative)}</td><td>${cites(...(c.sources ?? []))}</td></tr>`);

  // ── At a glance ──────────────────────────────────────────────────────────
  const who = isMedicaid ? `${place.name} Medicaid managed care members` : 'Medicare Advantage enrollees';
  // Written twice from the same facts: once with emphasis for the page, once as
  // plain text for the meta description. Building the plain version directly
  // avoids stripping tags out of HTML, which is not a safe way to get text.
  const glanceSentences = (b) => {
    const out = [`${b(who)} appeal to their plan within ${b(span(a.filingWindow))} of the notice.`];
    const mid = [];
    if (a.acknowledgment) mid.push(`acknowledges in ${b(span(a.acknowledgment))}`);
    mid.push(`resolves in ${b(span(a.resolution))}${a.resolutionExpedited ? ` (${b(span(a.resolutionExpedited))} if expedited)` : ''}`);
    out.push(`The plan ${mid.join(' and ')}${a.extension?.maxDays ? `, with up to ${b(`${a.extension.maxDays} more days`)} in limited cases` : ''}.`);
    if (hearing) out.push(`A ${member} who loses has ${b(span(hearing))} to request a State fair hearing.`);
    else if (a.onMissed === 'autoForwardToExternalReview') out.push('An upheld denial goes to the independent review entity without the enrollee filing anything.');
    if (g?.resolution) out.push(`Grievances are resolved in ${b(span(g.resolution))}.`);
    return out;
  };
  const glance = glanceSentences((t) => `<strong>${esc(t)}</strong>`);
  if (ctx?.glance) glance.push(esc(ctx.glance));
  const glanceText = glanceSentences((t) => t);

  const sections = [];
  const toc = [];
  let n = 0;
  const h2 = (id, title) => { n += 1; toc.push([id, title]); return `        <h2 id="${id}"><span class="num">${String(n).padStart(2, '0')}</span>${esc(title)}</h2>`; };

  if (ctx?.section) {
    const sec = ctx.section;
    const ctxCite = (keys) => {
      if (!keys?.length) throw new Error(`${place.slug}: context item has no source`);
      keys.forEach((k) => usedCtxSources.add(k));
      return `<span class="src-inline">(${cites(...keys)})</span>`;
    };
    sections.push(`${h2(sec.id, sec.title)}
${(sec.intro ?? []).map((p) => `        <p>${esc(p.text)} ${ctxCite(p.src)}</p>`).join('\n')}
        <ul>
${sec.items.map((i) => `          <li><strong>${esc(i.lead)}.</strong> ${esc(i.text)} ${ctxCite(i.src)}</li>`).join('\n')}
        </ul>${ctx.checkedOn ? `\n        <p class="src-inline">State context checked against these sources on ${longDate(ctx.checkedOn)}.</p>` : ''}`);
  }

  sections.push(`${h2('chain', 'The level chain')}
        <div class="chain">
          <div class="chain-row"><span class="who">${isMedicaid ? 'Members' : 'Enrollees'}</span>${chainSteps(memberChain)}</div>
${providerChain.length ? `          <div class="chain-row"><span class="who">Providers</span>${chainSteps(providerChain)}</div>\n` : ''}        </div>
${a.chain?.length ? `        <div class="table-wrap">
          <table>
            <caption>${esc(place.name)}: levels after the plan appeal</caption>
            <thead><tr><th scope="col">Level</th><th scope="col">Decided by</th><th scope="col">Rule</th><th scope="col">Source</th></tr></thead>
            <tbody>
${levelRows(a.chain).join('\n')}
            </tbody>
          </table>
        </div>` : ''}`);

  sections.push(`${h2('member-appeals', `${isMedicaid ? 'Member' : 'Enrollee'} appeals`)}
        <div class="table-wrap">
          <table>
            <caption>${esc(place.name)}: ${member} appeal timeframes</caption>
            <thead><tr><th scope="col">Step</th><th scope="col">Rule</th><th scope="col">Source</th></tr></thead>
            <tbody>
${appealRows.join('\n')}
            </tbody>
          </table>
        </div>
${a.notes?.length ? `        <ul>\n${list(a.notes)}\n        </ul>` : ''}`);

  if (grievanceRows.length) sections.push(`${h2('grievances', 'Grievances')}
        <div class="table-wrap">
          <table>
            <caption>${esc(place.name)}: ${member} grievance timeframes</caption>
            <thead><tr><th scope="col">Step</th><th scope="col">Rule</th><th scope="col">Source</th></tr></thead>
            <tbody>
${grievanceRows.join('\n')}
            </tbody>
          </table>
        </div>
${g.notes?.length ? `        <ul>\n${list(g.notes)}\n        </ul>` : ''}`);

  if (p) sections.push(`${h2('providers', 'Provider disputes')}
${p.planDefined ? '        <p>Much of the provider process here is set by the plan\'s own contract with the provider, not by rule.</p>\n' : ''}${p.chain?.length ? `        <div class="table-wrap">
          <table>
            <caption>${esc(place.name)}: provider dispute levels</caption>
            <thead><tr><th scope="col">Level</th><th scope="col">Decided by</th><th scope="col">Rule</th><th scope="col">Source</th></tr></thead>
            <tbody>
${levelRows(p.chain).join('\n')}
            </tbody>
          </table>
        </div>` : ''}
${providerClockRows.length ? `        <div class="table-wrap">
          <table>
            <caption>${esc(place.name)}: provider dispute timeframes</caption>
            <thead><tr><th scope="col">Clock</th><th scope="col">Rule</th><th scope="col">Source</th></tr></thead>
            <tbody>
${providerClockRows.join('\n')}
            </tbody>
          </table>
        </div>` : ''}
${p.notes?.length ? `        <ul>\n${list(p.notes)}\n        </ul>` : ''}`);

  if (recoupment.length) sections.push(`${h2('recoupment', 'Recoupment during a dispute')}
        <ul>
${recoupment.join('\n')}
        </ul>`);

  if (conflicts.length) sections.push(`${h2('conflicts', 'Where the sources disagree')}
        <p>These sources give different answers. The first column of rules is the one Cloud Health Office applies; the other is shown so your counsel can decide.</p>
        <div class="table-wrap">
          <table>
            <caption>${esc(place.name)}: conflicting sources</caption>
            <thead><tr><th scope="col">Item</th><th scope="col">Applied</th><th scope="col">Alternative reading</th><th scope="col">Sources</th></tr></thead>
            <tbody>
${conflicts.join('\n')}
            </tbody>
          </table>
        </div>`);

  if (pack.toConfirm?.length) sections.push(`${h2('to-confirm', 'Still to confirm')}
        <p>These points are not settled from a primary source. Check them against your contract before relying on this page.</p>
        <ul>
${pack.toConfirm.map((t) => `          <li><span class="tag confirm">To confirm</span> ${esc(t)}</li>`).join('\n')}
        </ul>`);

  const sourceList = Object.entries(allSources).filter(([k]) => k in pack.sources || usedCtxSources.has(k)).map(([, s]) => s).map((s) => `          <li>${s.url ? `<a href="${esc(s.url)}">${esc(s.citation)}</a>` : esc(s.citation)}</li>`).join('\n');
  toc.push(['cho', 'How Cloud Health Office models this'], ['sources', 'Sources']);

  const url = `${ORIGIN}${HUB}${place.slug}`;
  const year = pack.verifiedOn.slice(0, 4);
  const subject = isMedicaid ? `${place.name} Medicaid Managed Care` : 'Medicare Advantage';
  const title = ctx?.title ?? `${subject} Appeals &amp; Grievances: Timeframes (${year}) | Cloud Health Office`;
  const description = ctx?.description ?? glanceText.slice(0, 2).join(' ').replace('Medicaid managed care members', 'Medicaid members').replace(' in limited cases', '') + ' Every value cited.';
  const ogTitle = `${subject} Appeals, Grievances &amp; Provider Disputes (${year})`;

  const ld = {
    '@context': 'https://schema.org',
    '@graph': [
      {
        '@type': 'TechArticle',
        headline: `${subject} Appeals, Grievances and Provider Disputes: Timeframes and Rules`,
        description,
        url,
        datePublished: PUBLISHED,
        dateModified: ctx?.modified ?? PUBLISHED,
        isPartOf: { '@type': 'WebSite', name: 'Cloud Health Office', url: ORIGIN },
        publisher: { '@type': 'Organization', name: 'Cloud Health Office', url: ORIGIN },
        author: { '@type': 'Person', name: 'Mark Phillips', jobTitle: 'Founder and Chief Architect', worksFor: { '@type': 'Organization', name: 'Aurelianware, Inc.' }, url: `${ORIGIN}/founder` },
        ...(isMedicaid ? { spatialCoverage: { '@type': 'State', name: place.name } } : {}),
        about: [isMedicaid ? 'Medicaid managed care' : 'Medicare Advantage', 'Member appeals', 'Grievances', 'Provider disputes', pack.program],
      },
      {
        '@type': 'BreadcrumbList',
        itemListElement: [
          { '@type': 'ListItem', position: 1, name: 'Home', item: `${ORIGIN}/` },
          { '@type': 'ListItem', position: 2, name: 'Insights', item: `${ORIGIN}/insights` },
          { '@type': 'ListItem', position: 3, name: 'Medicaid Appeals by State', item: `${ORIGIN}${HUB}` },
          { '@type': 'ListItem', position: 4, name: place.name, item: url },
        ],
      },
    ],
  };

  const head = `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8"/>
  <meta name="viewport" content="width=device-width,initial-scale=1"/>
  <title>${title}</title>
  <meta name="description" content="${esc(description)}"/>
  <meta name="author" content="Mark Phillips"/>
  <link rel="canonical" href="${url}"/>

  <!-- Open Graph -->
  <meta property="og:type" content="article"/>
  <meta property="og:site_name" content="Cloud Health Office"/>
  <meta property="og:title" content="${ogTitle}"/>
  <meta property="og:description" content="${esc(description)}"/>
  <meta property="og:url" content="${url}"/>
  <meta property="og:image" content="${ORIGIN}/graphics/insights/cms0057-og-modern-payer-architecture.png"/>

  <!-- Twitter -->
  <meta name="twitter:card" content="summary_large_image"/>
  <meta name="twitter:title" content="${ogTitle}"/>
  <meta name="twitter:description" content="${esc(description)}"/>
  <meta name="twitter:image" content="${ORIGIN}/graphics/insights/cms0057-og-modern-payer-architecture.png"/>

  <script type="application/ld+json">
${JSON.stringify(ld, null, 2)}
  </script>
`;

  const main = `<main id="main-content">
    <!-- Generated by scripts/generate-appeals-state-pages.mjs from
         src/services/appeals-service/RulePacks (${pack.id} ${pack.version}). Edit the rule pack, not this file. -->
    <header class="article-head">
      <div class="wrap">
        <nav class="breadcrumb" aria-label="Breadcrumb">
          <a href="/">Home</a> / <a href="/insights">Insights</a> / <a href="${HUB}">Medicaid Appeals by State</a> / <span>${esc(place.name)}</span>
        </nav>
        <div class="eyebrow">${isMedicaid ? 'State reference' : 'Federal reference'} · ${esc(pack.program)}</div>
        <h1>${subject} Appeals, Grievances &amp; Provider Disputes</h1>
        <p class="subtitle">The clocks, levels and escalation paths ${isMedicaid ? `${/^[AEIOU]/.test(place.name) ? 'an' : 'a'} ${esc(place.name)} Medicaid plan` : 'a Medicare Advantage plan'} works to, for ${member}s and for providers, in one place, with every value cited to the rule it comes from.</p>
        <div class="meta">
          <span><strong>Last verified:</strong> <time datetime="${pack.verifiedOn}">${longDate(pack.verifiedOn)}</time></span>
          <span><strong>By:</strong> <a href="/founder">Mark Phillips</a>, Founder &amp; Chief Architect</span>
          <span><strong>For:</strong> Appeals, compliance, claims &amp; provider relations leaders</span>
        </div>
      </div>
    </header>

    <article>
      <div class="wrap">

        <div class="callout amber">
          <span class="k">Read this first</span>
          <p>This is a working reference, <strong>not legal advice</strong>. Rules change and plan contracts add to them. ${pack.toConfirm?.length ? 'Points marked <span class="tag confirm">To confirm</span> are not yet settled from a primary source. ' : ''}Check your current ${isMedicaid ? `contract with ${esc(place.agency)}` : 'CMS guidance'} before you rely on any value.</p>
        </div>

        <h2 id="answer" class="sr-anchor">At a glance</h2>
        <div class="answer-box">
          <p>${glance.join(' ')}</p>
        </div>

        <div class="toc">
          <h2>On this page</h2>
          <ol>
${toc.map(([id, t]) => `            <li><a href="#${id}">${esc(t)}</a></li>`).join('\n')}
          </ol>
        </div>

${sections.join('\n\n')}

        <div class="callout green" id="cho">
          <span class="k">How Cloud Health Office models this · Status: Built, not yet at a plan</span>
          <p>Cloud Health Office treats these rules as a <strong>versioned rule pack</strong> per line of business and State: each level, clock and unit (calendar, business or working days), who may file, and whether recoupment must wait. Provider disputes and ${member} appeals are separate tracks. This page is generated from that rule pack (version ${esc(pack.version)}), so it shows the same deadlines the software applies.</p>
${ctx?.cho ? `          <p>${esc(ctx.cho)}</p>\n` : ''}          <p><strong>Status, honestly:</strong> the ${esc(place.name)} pack ships in Cloud Health Office's appeals service and is checked against the federal floor before it can be used. It is not yet running at a plan. When it is, this label will say so. <a href="/services/appeals-grievances">See the appeals and grievances module</a>.</p>
        </div>

        <h2 id="sources"><span class="num">References</span>Sources</h2>
        <ul class="sources">
${sourceList}
        </ul>

        <div class="related">
          <div class="eyebrow">Compare States</div>
          <div class="related-cards">
            <a class="rc" href="${HUB}"><span class="k">Hub</span><h4>Medicaid appeals by State</h4><p>Member clocks, provider escalation and recoupment rules for ten States, side by side.</p></a>
            <a class="rc" href="${HUB}texas"><span class="k">Texas</span><h4>Texas STAR &amp; CHIP</h4><p>Member appeals, External Medical Review, notices, provider appeals, prompt pay and recoupment.</p></a>
${(ctx?.related ?? []).map((r) => `            <a class="rc" href="${HUB}${esc(r.slug)}"><span class="k">${esc(r.key)}</span><h4>${esc(r.title)}</h4><p>${esc(r.text)}</p></a>\n`).join('')}            <a class="rc" href="/services/appeals-grievances#pilot"><span class="k">Phase 1</span><h4>Prove the return in 90 days</h4><p>One team, your State's deadlines, a fixed fee, and a written results report.</p></a>
          </div>
        </div>
      </div>
    </article>

    <section class="cta-section">
      <div class="wrap">
        <div class="eyebrow" style="text-align:center">Audit readiness</div>
        <h2>Prove every clock from your own records</h2>
        <p>See how a case event log and rule packs turn appeals timeliness into something you can show an auditor, not reconstruct for one.</p>
        <div class="cta-actions">
          <a href="/free-estimate#appeals" class="btn btn-primary" data-ga-event="appeals_pilot_cta_click">See what it would return for your plan →</a>
          <a href="${HUB}" class="btn btn-ghost">Compare other States</a>
          <a href="/services/appeals-grievances" class="btn btn-ghost" data-ga-event="appeals_product_cta_click">See the appeals module</a>
        </div>
        <p style="margin-top:1.4rem;font-size:.82rem;color:var(--text-dim)">
          Please do not send PHI, member data, claim data, production credentials, or other sensitive production information through the contact form.
        </p>
      </div>
    </section>
  </main>`;

  return { head, main };
}

function longDate(iso) {
  const [y, m, d] = iso.split('-').map(Number);
  const month = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'][m - 1];
  return `${month} ${d}, ${y}`;
}

// The day these pages were first published; dateModified follows it until a
// rule pack changes, at which point bump PUBLISHED's partner below by hand.
const PUBLISHED = '2026-12-18';

// Page chrome comes from the hand-written Texas page so nav, styles and footer
// stay identical. Everything between the JSON-LD and <main> is kept as is.
const texas = readFileSync(join(OUT, 'texas.html'), 'utf8');
const afterLd = texas.indexOf('</script>', texas.indexOf('application/ld+json')) + '</script>'.length;
const chromeTop = texas.slice(afterLd, texas.indexOf('<main'));
const chromeBottom = texas.slice(texas.indexOf('</main>') + '</main>'.length);

const jobs = [];
for (const f of readdirSync(join(PACKS, 'medicaid')).filter((x) => x.endsWith('.json')).sort()) {
  const pack = loadPack(join(PACKS, 'medicaid', f));
  if (pack.state === 'TX') continue; // hand-written
  const place = STATES[pack.state];
  if (!place) throw new Error(`No page settings for state ${pack.state}`);
  jobs.push([pack, place]);
}
jobs.push([loadPack(join(PACKS, 'medicare', 'advantage.json')), { name: 'Medicare Advantage', slug: 'medicare-advantage', agency: 'CMS' }]);

for (const [pack, place] of jobs) {
  const { head, main } = build(pack, place);
  writeFileSync(join(OUT, `${place.slug}.html`), head + chromeTop + main + chromeBottom);
  console.log(`  ${place.slug}.html  (${pack.id} ${pack.version}, verified ${pack.verifiedOn})`);
}
console.log(`Generated ${jobs.length} appeals reference pages.`);
