/**
 * Site tests — software + professional-services positioning
 * ---------------------------------------------------------
 * Guards the parts of the /services and /deploy positioning that can be checked
 * mechanically: routing, navigation, metadata, structured data, the sitemap,
 * the deployment status labels, the contact form's interest taxonomy, the
 * analytics events, the PHI warning, and basic accessibility affordances.
 *
 * The positioning itself is defined in src/site/MESSAGE_SHEET.md and
 * docs/adr/012-product-led-professional-services.md. These tests exist so that
 * a copy edit cannot quietly turn "under evaluation" into "available", or drop
 * the sensitive-data warning from a public form.
 */

import * as fs from 'fs';
import * as path from 'path';

const SITE = path.join(__dirname, '..', '..', 'src', 'site');

const read = (relative: string): string =>
  fs.readFileSync(path.join(SITE, relative), 'utf8');

const services = read('services.html');
const deploy = read('deploy.html');
const contact = read('contact.html');
const index = read('index.html');
const sitemap = read('sitemap.xml');
const redirects = read('_redirects');
const swaConfig = JSON.parse(read('staticwebapp.config.json'));
const analytics = read('js/analytics-events.js');
const pricingApi = read('pricing-api.html');
const messageSheet = read('MESSAGE_SHEET.md');
const knowledge = read('assistant/knowledge.md');
const servicesCss = read('css/services.css');
const leadCapture = read('js/lead-capture.js');
const assistant = read('js/assistant.js');
const sowArticle = read('insights/cms-0057-f/caps-vendor-sow-questions.html');
const insightsIndex = read('insights/cms-0057-f/index.html');
const REPO = path.join(__dirname, '..', '..');
const readRepo = (relative: string): string => fs.readFileSync(path.join(REPO, relative), 'utf8');

/** Every HTML page that carries the shared primary navigation. */
function htmlPagesWithNav(): string[] {
  const found: string[] = [];
  const walk = (dir: string) => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      if (entry.name === 'node_modules' || entry.name === 'dist') continue;
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) {
        walk(full);
      } else if (entry.isFile() && entry.name.endsWith('.html')) {
        if (fs.readFileSync(full, 'utf8').includes('id="mainNav"')) {
          found.push(path.relative(SITE, full));
        }
      }
    }
  };
  walk(SITE);
  return found;
}

const mainNavOf = (html: string): string => {
  const match = html.match(/<ul id="mainNav">[\s\S]*?<\/ul>/);
  return match ? match[0] : '';
};

/** Collapse runs of whitespace so markup line wrapping does not affect a comparison. */
const normalizeText = (value: string): string => value.replace(/\s+/g, ' ').trim();

/**
 * Decode the named entities the site's markup actually uses. `&amp;` is decoded
 * last so a decoded value can never be decoded a second time (`&amp;lt;` must
 * become `&lt;`, not `<`).
 */
const decodeEntities = (value: string): string =>
  normalizeText(value)
    .replace(/&#39;|&rsquo;/g, "'")
    .replace(/&quot;/g, '"')
    .replace(/&mdash;/g, '\u2014')
    .replace(/&ndash;/g, '\u2013')
    .replace(/&nbsp;/g, ' ')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&amp;/g, '&');

const jsonLdBlocks = (html: string): unknown[] =>
  [...html.matchAll(/<script type="application\/ld\+json">([\s\S]*?)<\/script>/g)]
    .map((m) => JSON.parse(m[1]));

describe('Services & deployment positioning', () => {
  describe('route availability', () => {
    it('ships a /services page and keeps /deploy', () => {
      expect(fs.existsSync(path.join(SITE, 'services.html'))).toBe(true);
      expect(fs.existsSync(path.join(SITE, 'deploy.html'))).toBe(true);
    });

    it('does not create a duplicate /platform/deployment page (ADR 012)', () => {
      expect(fs.existsSync(path.join(SITE, 'platform', 'deployment.html'))).toBe(false);
    });

    it('serves /services at its clean URL via Cloudflare Pages defaults', () => {
      // Pages serves services.html at /services and 308s /services.html and
      // /services/ there by default; restating that in _redirects loops.
      expect(fs.existsSync(path.join(SITE, 'services.html'))).toBe(true);
      expect(redirects).not.toMatch(/^\/services/m);
    });

    it('routes the clean /services URL in staticwebapp.config.json', () => {
      const routes = swaConfig.routes as Array<Record<string, unknown>>;
      expect(routes).toContainEqual({ route: '/services', rewrite: '/services.html' });
      expect(routes).toContainEqual({
        route: '/services.html',
        redirect: '/services',
        statusCode: 301
      });
    });

    it('lists /services in the sitemap', () => {
      expect(sitemap).toContain('<loc>https://cloudhealthoffice.com/services</loc>');
      expect(sitemap).toContain('<loc>https://cloudhealthoffice.com/deploy</loc>');
    });
  });

  describe('navigation', () => {
    const pages = htmlPagesWithNav();

    it('finds the shared navigation on the marketing pages', () => {
      expect(pages.length).toBeGreaterThan(30);
    });

    it('keeps Services accessible in executive footers and existing primary navigation', () => {
      const missing = pages.filter((page) => {
        const html = read(page);
        const navigation = html.includes('class="independence"') ? (html.match(/<footer[\s\S]*?<\/footer>/)?.[0] || '') : mainNavOf(html);
        return !navigation.includes('href="/services"');
      });
      expect(missing).toEqual([]);
    });

    it('keeps the product-first nav order — Services sits before Contact', () => {
      const nav = mainNavOf(services);
      expect(nav.indexOf('href="/platform"')).toBeLessThan(nav.indexOf('href="/services"'));
      expect(nav.indexOf('href="/services"')).toBeLessThan(nav.indexOf('href="/contact"'));
    });

    it('marks the current page in the nav on /services', () => {
      expect(mainNavOf(services)).toContain('aria-current="page"');
    });

    it('keeps the mobile menu toggle wired on the new pages', () => {
      for (const html of [services, deploy]) {
        expect(html).toContain('id="mobileMenuToggle"');
        expect(html).toContain('aria-expanded="false"');
        expect(html).toContain('js/mobile-nav.js');
      }
    });

    it('links Professional Services from the footer of the primary marketing pages', () => {
      for (const page of ['index.html', 'platform.html', 'services.html', 'deploy.html', 'contact.html']) {
        const footer = read(page).match(/<footer[\s\S]*?<\/footer>/);
        expect(footer).not.toBeNull();
        expect(footer![0]).toContain('href="/services"');
      }
    });
  });

  describe('metadata', () => {
    it('gives /services a canonical, description, and social cards', () => {
      expect(services).toContain('<link rel="canonical" href="https://cloudhealthoffice.com/services" />');
      expect(services).toMatch(/<meta name="description" content="[^"]{80,}"/);
      expect(services).toContain('property="og:url" content="https://cloudhealthoffice.com/services"');
      expect(services).toContain('name="twitter:card" content="summary_large_image"');
    });

    it('gives /deploy a canonical, description, and social cards', () => {
      expect(deploy).toContain('<link rel="canonical" href="https://cloudhealthoffice.com/deploy" />');
      expect(deploy).toMatch(/<meta name="description" content="[^"]{80,}"/);
      expect(deploy).toContain('property="og:url" content="https://cloudhealthoffice.com/deploy"');
    });

    it('titles the services page for services intent, not product intent', () => {
      const title = services.match(/<title>([^<]+)<\/title>/)?.[1] ?? '';
      expect(title).toMatch(/Professional Services/i);
      expect(title).toMatch(/Cloud Health Office/);
    });
  });

  describe('structured data', () => {
    it('parses every JSON-LD block on the new pages', () => {
      expect(() => jsonLdBlocks(services)).not.toThrow();
      expect(() => jsonLdBlocks(deploy)).not.toThrow();
    });

    it('describes /services as a Service with a breadcrumb and FAQ', () => {
      const graph = (jsonLdBlocks(services)[0] as { '@graph': Array<{ '@type': string }> })['@graph'];
      const types = graph.map((node) => node['@type']);
      expect(types).toContain('Service');
      expect(types).toContain('BreadcrumbList');
      expect(types).toContain('FAQPage');
    });

    it('only publishes FAQ structured data for questions answered on the page', () => {
      const graph = (jsonLdBlocks(services)[0] as {
        '@graph': Array<{ '@type': string; mainEntity?: Array<{ name: string }> }>;
      })['@graph'];
      const faq = graph.find((node) => node['@type'] === 'FAQPage');
      expect(faq?.mainEntity?.length).toBeGreaterThan(0);
      // Compare by decoding the rendered <summary> text rather than re-escaping
      // the JSON-LD text: escaping in the wrong order double-escapes '&'
      // (`&#39;` -> `&amp;#39;`), and the entity set a page uses can change.
      const rendered = [...services.matchAll(/<summary>([\s\S]*?)<\/summary>/g)]
        .map((m) => decodeEntities(m[1]));
      for (const question of faq!.mainEntity!) {
        expect(rendered).toContain(normalizeText(question.name));
      }
    });

    it('gives /deploy a breadcrumb rooted under the platform', () => {
      const graph = (jsonLdBlocks(deploy)[0] as {
        '@graph': Array<{ '@type': string; itemListElement?: Array<{ name: string }> }>;
      })['@graph'];
      const crumbs = graph.find((node) => node['@type'] === 'BreadcrumbList');
      expect(crumbs?.itemListElement?.map((c) => c.name)).toEqual(['Home', 'Platform', 'Deployment']);
    });

    it('makes no Offer, Review, or AggregateRating claims', () => {
      for (const html of [services, deploy]) {
        for (const block of jsonLdBlocks(html)) {
          const raw = JSON.stringify(block);
          expect(raw).not.toContain('"AggregateRating"');
          expect(raw).not.toContain('"Review"');
          expect(raw).not.toContain('"Offer"');
        }
      }
    });
  });

  describe('deployment and operating-model content', () => {
    it('documents all four operating models with anchors', () => {
      for (const id of ['model-payer-cloud', 'model-managed', 'model-hybrid', 'model-saas']) {
        expect(deploy).toContain(`id="${id}"`);
      }
    });

    it('labels payer-controlled cloud deployment as available', () => {
      expect(deploy).toMatch(/svc-status--available">Available</);
      expect(services).toMatch(/svc-status--available">Available</);
    });

    it('never describes the hosted SaaS model as available', () => {
      for (const html of [services, deploy, index]) {
        expect(html).not.toMatch(/SaaS[^<.]{0,80}\bis available\b/i);
        expect(html).not.toMatch(/\bSaaS (?:now )?(?:generally )?available\b/i);
      }
      expect(deploy).toContain('svc-status--evaluation">Under evaluation');
      expect(deploy).toContain('not offered today');
    });

    it('carries a deployment decision framework covering the ownership dimensions', () => {
      for (const dimension of [
        'Infrastructure ownership',
        'Operational responsibility',
        'Cloud governance',
        'Integration control',
        'Release management',
        'Security review',
        'Observability',
        'Support model',
        'Procurement complexity',
        'Internal engineering required',
        'Data &amp; network boundary'
      ]) {
        expect(deploy).toContain(dimension);
      }
    });

    it('does not declare one operating model universally superior', () => {
      expect(deploy).toContain('The right operating model depends on');
      expect(deploy).toMatch(/not automatically/i);
    });

    it('keeps the deployment comparison table horizontally scrollable on small screens', () => {
      expect(deploy).toMatch(/<div class="ev-scroll">[\s\S]*?<table class="ev-table">/);
    });
  });

  describe('professional-services content', () => {
    it('covers all six service categories with stable anchors', () => {
      for (const id of [
        'offer-assessment',
        'offer-implementation',
        'offer-core-admin',
        'offer-sow-review',
        'offer-interop',
        'offer-fractional'
      ]) {
        expect(services).toContain(`id="${id}"`);
      }
    });

    it('states that services do not require buying the product', () => {
      expect(services).toMatch(/does not need to purchase or deploy Cloud Health Office/i);
    });

    it('keeps the software-first framing in the hero', () => {
      const hero = services.match(/<header class="ev-hero">[\s\S]*?<\/header>/)?.[0] ?? '';
      expect(hero).toMatch(/Payer software/i);
      expect(hero).toContain('href="/platform"');
    });

    it('makes no compliance, savings, timeline, certification, or partnership promises', () => {
      // Affirmative constructions only — the page deliberately *raises* the
      // certification question in order to answer "no", so a bare
      // "certified partner" substring is expected and correct.
      for (const html of [services, deploy]) {
        expect(html).not.toMatch(/guarantee[sd]? compliance/i);
        expect(html).not.toMatch(/(?<!\bno )guaranteed (?:savings|cost|timeline|outcome)/i);
        expect(html).not.toMatch(/\bwe are (?:an? )?(?:certified|authorized|official)/i);
        expect(html).not.toMatch(/\bofficial(?:ly)? (?:certified|endorsed|authorized)/i);
        expect(html).not.toMatch(/certifi(?:ed|cation) (?:by|from) (?:Cognizant|TriZetto|HealthEdge|Availity)/i);
      }
      expect(services).toContain('not legal advice');
      // ...and it says so explicitly.
      expect(services).toMatch(/no claim of certification, affiliation, endorsement, or implementation partnership/i);
    });

    it('uses coexistence language about named vendors, never displacement', () => {
      expect(services).toMatch(/designed to work alongside the systems health plans already depend on/i);
      expect(services).not.toMatch(/rip (?:and replace|out) (?:QNXT|Facets|HealthEdge)/i);
      expect(services).not.toMatch(/(?:QNXT|Facets|HealthEdge|Cognizant|TriZetto|Availity) is (?:inferior|obsolete|legacy junk)/i);
    });

    it('keeps the homepage hero product-led and puts services further down', () => {
      const heroStart = index.indexOf('<!-- ===== 1. HERO ===== -->');
      const servicesBand = index.indexOf('id="software-services"');
      const advisoryBand = index.indexOf('id="advisory"');
      expect(heroStart).toBeGreaterThan(-1);
      expect(servicesBand).toBeGreaterThan(heroStart);
      expect(advisoryBand).toBeGreaterThan(servicesBand);
      // The hero itself must not have become a consulting hero.
      const hero = index.slice(heroStart, index.indexOf('<!-- ===== 2.'));
      expect(hero).not.toMatch(/consult/i);
    });
  });

  describe('contact form and lead capture', () => {
    const TOPICS = [
      'platform',
      'saas',
      'payer-cloud',
      'managed',
      'hybrid',
      'cms0057-assessment',
      'implementation',
      'core-admin',
      'sow-review',
      'interop',
      'fractional-architect',
      'managed-ops',
      'payer-operations',
      'fee-schedule',
      'repricing-validation',
      'core-admin-support',
      'vendor-integration',
      'channel-partner',
      'investor',
      'business-case-kit',
      'sandbox-access',
      'support',
      'other'
    ];

    it('offers every interest category as a topic option', () => {
      for (const topic of TOPICS) {
        expect(contact).toContain(`<option value="${topic}">`);
      }
    });

    it('captures role, core platform, deployment preference, and evaluation stance', () => {
      expect(contact).toContain('name="role"');
      expect(contact).toContain('name="coreSystem"');
      expect(contact).toContain('name="deploymentModel"');
      expect(contact).toContain('name="evaluating"');
      for (const value of ['software', 'services', 'both']) {
        expect(contact).toContain(`name="evaluating" value="${value}"`);
      }
    });

    it('offers the core administration platforms a payer is likely to run', () => {
      for (const core of ['QNXT', 'Facets', 'HealthEdge']) {
        expect(contact).toContain(`<option value="${core}">`);
      }
    });

    it('labels every input and marks the required ones', () => {
      for (const id of ['cs-name', 'cs-org', 'cs-email', 'cs-topic', 'cs-role', 'cs-core', 'cs-deployment', 'cs-message']) {
        expect(contact).toContain(`id="${id}"`);
        expect(contact).toContain(`for="${id}"`);
      }
      expect(contact).toMatch(/id="cs-email"[^>]*required/);
      // Only what a first reply needs is required; the evaluation stance and the message are optional.
      expect(contact).not.toMatch(/name="evaluating" value="software" required/);
      expect(contact).not.toMatch(/id="cs-message"[^>]*required/);
      expect(contact).toContain('<legend class="contact-form-legend">');
    });

    it('requires name, organization, email and topic before submitting', () => {
      expect(contact).toContain('if (!name || !org || !email || !topic)');
      expect(contact).toContain('Please fill in all required fields before submitting.');
    });

    it('preselects the topic from /contact?interest=', () => {
      expect(contact).toContain("new URLSearchParams(window.location.search).get('interest')");
      expect(contact).toContain('applyInterestFromQuery');
    });

    it('routes live technical support away from the public marketing form', () => {
      expect(contact).toContain('id="cs-support-notice"');
      expect(contact).toContain('enterprise@cloudhealthoffice.com');
    });

    it('closes the submit path entirely for the support topic', () => {
      // A visible notice is not enough on its own: the form must refuse the
      // submission so logs or member data cannot reach the sales inbox.
      expect(contact).toContain("submitBtn.disabled = isSupport");
      expect(contact).toContain("if (topic === 'support') {");
      expect(contact).toMatch(/Technical support is not handled through this form/);
    });

    it('keeps the support option out of the picker when JavaScript is unavailable', () => {
      const noscript = contact.match(/<noscript>[\s\S]*?<\/noscript>/)?.[0] ?? '';
      expect(noscript).toContain('#cs-topic option[value="support"] { display: none; }');
      expect(noscript).toContain('enterprise@cloudhealthoffice.com');
    });

    it('deep-links from /services and /deploy carry a known interest key', () => {
      const links = [...services.matchAll(/\/contact\?interest=([a-z0-9-]+)/g), ...deploy.matchAll(/\/contact\?interest=([a-z0-9-]+)/g)];
      expect(links.length).toBeGreaterThan(0);
      for (const [, key] of links) {
        expect(TOPICS).toContain(key);
      }
    });
  });

  describe('PHI and sensitive-data warnings', () => {
    it('shows a prominent warning above the contact form', () => {
      expect(contact).toContain('class="contact-phi-warning"');
      const warning = contact.match(/<div class="contact-phi-warning"[\s\S]*?<\/div>/)?.[0] ?? '';
      for (const term of ['member data', 'patient data', 'claim data', 'production credentials', 'security secrets']) {
        expect(warning).toContain(term);
      }
      expect(contact.indexOf('contact-phi-warning')).toBeLessThan(contact.indexOf('id="salesContactForm"'));
    });

    it('repeats the warning on the services and deployment CTAs', () => {
      for (const html of [services, deploy]) {
        expect(html).toMatch(/do not send PHI, member data, claim data, production credentials/i);
      }
    });

    it('keeps the assistant knowledge pack refusing PHI and invented availability', () => {
      expect(knowledge).toContain('PHI, member IDs, real claim files');
      expect(knowledge).toMatch(/Availability, certifications, partnerships/i);
      expect(knowledge).toMatch(/under evaluation/i);
      expect(knowledge).toContain('Never describe it as available');
    });
  });

  describe('analytics', () => {
    it('registers named page-view events for the services and deployment funnels', () => {
      expect(analytics).toContain("'/services': 'services_page_view'");
      expect(analytics).toContain("'/deploy': 'deployment_page_view'");
    });

    it('tracks /services as a CTA destination', () => {
      expect(analytics).toContain("{ match: '/services', event: 'services_cta_click' }");
    });

    it('fires the services and deployment CTA events from the pages', () => {
      expect(index).toContain('data-ga-event="platform_services_cta_click"');
      expect(index).toContain('data-ga-event="deployment_discussion_started"');
      expect(services).toContain('data-ga-event="services_cta_click"');
      expect(services).toContain('data-ga-event="advisory_contact_started"');
      expect(deploy).toContain('data-ga-event="deployment_discussion_started"');
    });

    it('emits the interest events from the contact form', () => {
      for (const event of [
        'product_interest_selected',
        'service_interest_selected',
        'deployment_interest_selected',
        'deployment_model_selected',
        'advisory_contact_submitted',
        'cms0057_assessment_interest',
        'implementation_services_interest',
        'core_admin_advisory_interest',
        'sow_review_interest',
        'saas_interest',
        'payer_cloud_interest',
        'managed_operations_interest',
        'payer_operations_interest',
        'fee_schedule_interest',
        'repricing_validation_interest',
        'core_admin_support_interest'
      ]) {
        expect(contact).toContain(event);
      }
    });

    it('uses the existing choTrack helper rather than a second analytics platform', () => {
      expect(contact).toContain('window.choTrack');
      expect(contact).not.toMatch(/segment\.com|mixpanel|hotjar|posthog/i);
    });

    it('sends no health information in analytics payloads', () => {
      const trackCalls = [...contact.matchAll(/track\('[a-z0-9_]+',\s*\{([^}]*)\}/g)].map((m) => m[1]);
      expect(trackCalls.length).toBeGreaterThan(0);
      for (const params of trackCalls) {
        expect(params).not.toMatch(/member|patient|claimNumber|diagnosis|ssn/i);
      }
    });
  });

  describe('accessibility and responsive rendering', () => {
    it('keeps the skip link, a single h1, and a main landmark on the new pages', () => {
      for (const html of [services, deploy]) {
        expect(html).toContain('class="skip-to-main"');
        expect(html).toContain('<main id="main-content">');
        expect((html.match(/<h1[^>]*>/g) || []).length).toBe(1);
      }
    });

    it('labels the in-page navigation landmarks', () => {
      for (const html of [services, deploy]) {
        expect(html).toContain('aria-label="Breadcrumb"');
        expect(html).toContain('aria-label="On this page"');
      }
    });

    it('marks decorative diagram rails as hidden from assistive tech', () => {
      const rails = [...services.matchAll(/<div class="svc-(?:rail|connector)"[^>]*>/g)];
      expect(rails.length).toBeGreaterThan(0);
      for (const [tag] of rails) {
        expect(tag).toContain('aria-hidden="true"');
      }
    });

    it('builds the diagrams from real markup rather than raster images', () => {
      const figures = [...services.matchAll(/<figure class="svc-(?:pillars|stack)">[\s\S]*?<\/figure>/g)];
      expect(figures.length).toBe(2);
      for (const [figure] of figures) {
        expect(figure).not.toContain('<img');
        expect(figure).toContain('<figcaption');
      }
    });

    it('stacks the diagram branches and model cards on narrow viewports', () => {
      expect(servicesCss).toMatch(/@media \(max-width: 780px\)[\s\S]*?\.svc-branches\s*\{\s*grid-template-columns: 1fr;/);
      expect(servicesCss).toMatch(/@media \(max-width: 720px\)[\s\S]*?\.svc-model dl\s*\{\s*grid-template-columns: 1fr;/);
      expect(servicesCss).toContain('minmax(');
    });

    it('lets every grid track shrink below its floor rather than scroll sideways', () => {
      // A bare minmax(320px, 1fr) overflows a 320px viewport once section
      // padding is subtracted. min(x, 100%) keeps the same layout everywhere
      // wider and simply lets the track collapse when it cannot fit.
      const floors = [
        ...servicesCss.matchAll(
          /grid-template-columns: repeat\(auto-fit, minmax\((min\([^)]*\)|[^,]+),/g
        )
      ].map((m) => m[1].trim());
      expect(floors.length).toBeGreaterThan(3);
      for (const floor of floors) {
        expect(floor).toMatch(/^min\(\d+px, 100%\)$/);
      }
    });

    it('respects prefers-reduced-motion', () => {
      expect(servicesCss).toContain('@media (prefers-reduced-motion: reduce)');
    });
  });

  describe('on-site assistant', () => {
    it('carries the topic into the contact handoff instead of a bare /contact link', () => {
      expect(assistant).toContain("'/contact?interest=' + encodeURIComponent(lastContactKey)");
      expect(assistant).toContain('contactHref()');
    });

    it('maps every assistant contactKey to a real contact topic', () => {
      const keys = [...assistant.matchAll(/contactKey: '([a-z0-9-]+)'/g)].map((m) => m[1]);
      expect(keys.length).toBeGreaterThan(3);
      for (const key of keys) {
        expect(contact).toContain(`<option value="${key}">`);
      }
    });

    it('does not let the payer-operations topic hijack the generic pricing question', () => {
      const payerOps = assistant.slice(assistant.indexOf("id: 'payer-ops'"), assistant.indexOf("id: 'services'"));
      expect(payerOps).toContain("'repricing'");
      expect(payerOps).not.toMatch(/'pricing'/);
    });
  });

  describe('payer operations and core administration', () => {
    it('gives the practice its own section with stable anchors', () => {
      expect(services).toContain('id="payer-operations"');
      for (const id of ['offer-fee-schedule', 'offer-repricing-validation', 'offer-core-admin-support']) {
        expect(services).toContain(`id="${id}"`);
      }
    });

    it('is linked from the in-page table of contents', () => {
      const toc = services.match(/<nav class="ev-toc"[\s\S]*?<\/nav>/)?.[0] ?? '';
      expect(toc).toContain('href="#payer-operations"');
    });

    it('rules out BPO, outsourced claims, and staffing positioning', () => {
      expect(services).toMatch(/not business process outsourcing, an outsourced claims\s+department, or staffing/i);
    });

    it('promises no recovery amount, accuracy rate, or financial outcome', () => {
      expect(services).toMatch(/No guaranteed recovery amount, payment-accuracy rate, or financial outcome/i);
      expect(services).not.toMatch(/(?<!\bno )guaranteed recovery/i);
      expect(services).not.toMatch(/we (?:will )?recover \$/i);
    });

    it('does not claim to supply fee schedules or licensed code sets', () => {
      expect(services).toMatch(/does not supply proprietary fee schedules or licensed code sets/i);
      expect(services).toMatch(/never published or exposed/i);
    });

    it('does not claim to replace repricing networks or pricing services', () => {
      expect(services).toMatch(/not a replacement for contracted repricing networks, provider contracts, or third-party pricing\s+services/i);
    });

    it('describes productization candidates as candidates, not shipped features', () => {
      expect(services).toMatch(/candidates under evaluation, not shipped\s+features/i);
      expect(services).toContain('Solve the immediate payer problem');
    });

    it('advertises the new offerings in the service structured data', () => {
      const graph = (jsonLdBlocks(services)[0] as {
        '@graph': Array<{ '@type': string; serviceType?: string[] }>;
      })['@graph'];
      const service = graph.find((node) => node['@type'] === 'Service');
      expect(service?.serviceType).toEqual(
        expect.arrayContaining([
          'Fee schedule and reimbursement configuration services',
          'Claims repricing and payment validation',
          'Core administration operational support'
        ])
      );
    });

    it('does not ship thin per-service pages before demand is measured (plan section 4)', () => {
      for (const page of [
        'payer-operations.html',
        'fee-schedule-management.html',
        'claims-repricing-validation.html',
        'core-admin-support.html'
      ]) {
        expect(fs.existsSync(path.join(SITE, 'services', page))).toBe(false);
      }
    });
  });

  describe('cms-0057-f.com companion property', () => {
    it('discloses that the reference site is operated by Aurelianware', () => {
      expect(services).toMatch(/cms-0057-f\.com is operated by Aurelianware, Inc\., the same company behind\s+Cloud Health Office/i);
    });

    it('keeps the commercial content here rather than duplicating it there', () => {
      expect(services).toMatch(/Regulatory guidance lives there; software, deployment and services live here|Commercial information[\s\S]{0,200}published here on cloudhealthoffice\.com/i);
    });

    it('keeps the cross-site CTA anchors that the reference site links to', () => {
      // These anchors are a published contract with cms-0057-f.com.
      // See the cross-site CMS-0057-F strategy (maintained in a private repository), section 2.
      for (const anchorId of [
        'offer-assessment',
        'offer-sow-review',
        'offer-core-admin',
        'offer-implementation',
        'offer-interop',
        'offer-fractional',
        'payer-operations'
      ]) {
        expect(services).toContain(`id="${anchorId}"`);
      }
    });
  });

  describe('cross-site lead attribution', () => {
    it('captures first-touch attribution before the first page view', () => {
      expect(analytics).toContain('captureAttribution');
      expect(analytics).toMatch(/captureAttribution\(\);\s*\n\s*firePageView\(\);/);
      expect(analytics).toContain("var ATTRIB_KEY = 'cho_attribution';");
    });

    it('accepts explicit ref parameters and falls back to the referrer', () => {
      expect(analytics).toContain("param('ref')");
      expect(analytics).toContain("param('ref_article')");
      expect(analytics).toContain("param('ref_cta')");
      expect(analytics).toContain('referrerParts');
    });

    it('recognizes the companion property', () => {
      expect(analytics).toContain("'cms-0057-f.com'");
      expect(analytics).toContain('cross_site_referral');
    });

    it('sanitizes the landing path like every other stored field', () => {
      expect(analytics).toContain('landing_path: cleanPath(pagePath())');
    });

    it('sanitizes and length-caps every attribution value', () => {
      expect(analytics).toContain('function cleanHost');
      expect(analytics).toContain('function cleanPath');
      expect(analytics).toContain('function cleanToken');
      // The article path must never carry a query string or fragment through.
      expect(analytics).toMatch(/split\('\?'\)\[0\]\.split\('#'\)\[0\]/);
    });

    it('exposes attribution to the lead forms', () => {
      expect(analytics).toContain('getAttribution: getAttribution');
      expect(leadCapture).toContain('window.choIdentity.getAttribution');
      expect(contact).toContain('window.choIdentity.getAttribution');
    });

    it('attaches attribution to submitted leads and reports a cross-site lead', () => {
      expect(contact).toContain('cross_site_lead');
      expect(contact).toMatch(/formData\.set\(key, attribution\[key\]\)/);
    });

    it('sends no personal or health identifiers across the boundary', () => {
      const attributionBlock = analytics.slice(
        analytics.indexOf('function captureAttribution'),
        analytics.indexOf('function getAttribution')
      );
      expect(attributionBlock.length).toBeGreaterThan(0);
      for (const forbidden of ['email', 'member', 'patient', 'claim', 'name', 'phone']) {
        expect(attributionBlock.toLowerCase()).not.toContain(`'${forbidden}'`);
      }
    });
  });

  describe('CAPS vendor SOW article', () => {
    it('is routed, listed in the sitemap, and linked from the series index', () => {
      const slug = '/insights/cms-0057-f/caps-vendor-sow-questions';
      // Served at its clean URL by Cloudflare Pages defaults (see _redirects).
      expect(fs.existsSync(path.join(SITE, `${slug}.html`))).toBe(true);
      expect(redirects).not.toContain(slug);
      const routes = swaConfig.routes as Array<Record<string, unknown>>;
      expect(routes).toContainEqual({ route: slug, rewrite: `${slug}.html` });
      expect(routes).toContainEqual({
        route: `${slug}.html`,
        redirect: slug,
        statusCode: 301
      });
      expect(sitemap).toContain(`<loc>https://cloudhealthoffice.com${slug}</loc>`);
      expect(insightsIndex).toContain(`href="${slug}"`);
    });

    it('refreshes the lastmod of the pages this change links from', () => {
      for (const loc of [
        'https://cloudhealthoffice.com/services',
        'https://cloudhealthoffice.com/insights/cms-0057-f/'
      ]) {
        expect(sitemap).toMatch(
          new RegExp(`<loc>${loc.replace(/[.*+?^$()|[\]\\]/g, '\\$&')}</loc>\\s*\\n\\s*<lastmod>2026-09-10</lastmod>`)
        );
      }
    });

    it('keeps the primary nav reachable on mobile across the series', () => {
      // These pages carry no mobile toggle, so the nav must never be
      // display:none — it stacks and scrolls instead. The series hub is
      // included: it links to every article, so losing its nav strands a
      // mobile visitor at the entry point to the whole series.
      for (const article of [
        'insights/cms-0057-f/index.html',
        'insights/cms-0057-f/caps-vendor-sow-questions.html',
        'insights/cms-0057-f/qnxt-facets-healthedge-crd-dtr-pas.html',
        'insights/cms-0057-f/acceptance-scenarios.html'
      ]) {
        const html = read(article);
        expect(html).not.toMatch(/\.nav-links\{display:none\}/);
        expect(html).toMatch(/@media\(max-width:820px\)\{[\s\S]*?\.nav-links\{[^}]*overflow-x:auto/);
      }
    });

    it('keeps small dim text legible and the breadcrumb out of the sticky-nav styles across the series', () => {
      // Small metadata, breadcrumb, footer and PHI-warning text uses --text-dim;
      // #475569 on the enterprise white background is ~7.6:1 (WCAG AA needs 4.5:1).
      // An unscoped `nav{position:sticky…}` also styles the breadcrumb <nav>,
      // rendering it as a second sticky bar inside the article header.
      for (const article of [
        'insights/cms-0057-f/index.html',
        'insights/cms-0057-f/caps-vendor-sow-questions.html',
        'insights/cms-0057-f/qnxt-facets-healthedge-crd-dtr-pas.html',
        'insights/cms-0057-f/acceptance-scenarios.html'
      ]) {
        const html = read(article);
        expect(html).toContain('--text-dim:#475569');
        expect(html).not.toMatch(/^\s*nav\{/m);
        expect(html).toMatch(/body>nav\{position:sticky/);
      }
    });

    it('carries article metadata and parseable structured data', () => {
      expect(sowArticle).toContain(
        '<link rel="canonical" href="https://cloudhealthoffice.com/insights/cms-0057-f/caps-vendor-sow-questions"/>'
      );
      expect(sowArticle).toMatch(/<meta name="description" content="[^"]{80,}"/);
      const graph = (jsonLdBlocks(sowArticle)[0] as { '@graph': Array<{ '@type': string }> })['@graph'];
      expect(graph.map((n) => n['@type'])).toEqual(
        expect.arrayContaining(['TechArticle', 'BreadcrumbList'])
      );
    });

    it('actually contains ten questions', () => {
      const questions = [...sowArticle.matchAll(/<h2 id="q(\d+)"/g)].map((m) => Number(m[1]));
      expect(questions).toEqual([1, 2, 3, 4, 5, 6, 7, 8, 9, 10]);
    });

    it('attributes the WEDI survey, links the source, and dates it', () => {
      // Third-party data must never read as our own evidence.
      expect(sowArticle).toContain(
        'https://www.wedi.org/2026/03/11/wedi-survey-shows-progress-in-implementing-cms-interoperability-and-prior-authorization-final-rule/'
      );
      expect(sowArticle).toMatch(/WEDI surveyed 86 organizations/);
      expect(sowArticle).toMatch(/fielded in February 2026 and published on 11 March 2026/);
      expect(sowArticle).toMatch(/figures here are WEDI's, not ours/);
      expect(sowArticle).toMatch(/no affiliation with or endorsement by WEDI/i);
    });

    it('discloses the commercial interest and keeps the advisory independent', () => {
      expect(sowArticle).toContain('id="disclosure"');
      expect(sowArticle).toMatch(/a review that always concluded/i);
      expect(sowArticle).toMatch(/do not claim certification by, affiliation with, or an implementation partnership/i);
      expect(sowArticle).toMatch(/make no claim of savings/i);
    });

    it('links both ways with the service it supports', () => {
      expect(sowArticle).toContain('/services#offer-sow-review');
      expect(services).toContain('/insights/cms-0057-f/caps-vendor-sow-questions');
    });

    it('carries the locked CMS-0057-F definition and the sensitive-data warning', () => {
      expect(sowArticle).toMatch(
        /CMS-0057-F<\/strong> is the federal rule that requires Medicare Advantage, Medicaid, CHIP, and some/
      );
      expect(sowArticle).toMatch(/do not send PHI, member data, claim data, production credentials/i);
    });

    it('keeps the accessibility affordances the other pages have', () => {
      expect(sowArticle).toContain('class="skip-to-main"');
      expect(sowArticle).toContain('<main id="main-content">');
      expect((sowArticle.match(/<h1[^>]*>/g) || []).length).toBe(1);
      expect(sowArticle).toContain('aria-label="Breadcrumb"');
    });
  });

  describe('ownership article (The Hangover Tax)', () => {
    const slug = '/insights/cms-0057-f/own-what-you-pay-for';
    const ownership = read('insights/cms-0057-f/own-what-you-pay-for.html');

    it('is routed, listed in the sitemap, and linked from the series index', () => {
      expect(redirects).not.toContain(slug);
      const routes = swaConfig.routes as Array<Record<string, unknown>>;
      expect(routes).toContainEqual({ route: slug, rewrite: `${slug}.html` });
      expect(routes).toContainEqual({ route: `${slug}.html`, redirect: slug, statusCode: 301 });
      expect(sitemap).toContain(`<loc>https://cloudhealthoffice.com${slug}</loc>`);
      expect(insightsIndex).toContain(`href="${slug}"`);
    });

    it('carries article metadata and parseable structured data', () => {
      expect(ownership).toContain(`<link rel="canonical" href="https://cloudhealthoffice.com${slug}"/>`);
      expect(ownership).toMatch(/<meta name="description" content="[^"]{80,}"/);
      const graph = (jsonLdBlocks(ownership)[0] as { '@graph': Array<{ '@type': string }> })['@graph'];
      expect(graph.map((n) => n['@type'])).toEqual(expect.arrayContaining(['Article', 'BreadcrumbList']));
    });

    it('stays inside the locked commercial posture', () => {
      // MESSAGE_SHEET: do not headline "free CMS-0057-F"; production use requires a
      // license, and waived terms for an early tenant are described via /deploy.
      expect(ownership).not.toMatch(/free CMS-0057-F|no license fee/i);
      expect(ownership).toContain('/deploy#terms');
      expect(ownership).toMatch(/source-available under BSL 1\.1/i);
      expect(ownership).not.toMatch(/open[ -]source/i);
      expect(ownership).not.toMatch(/Cognizant|TriZetto/);
    });

    it('discloses the commercial interest without casting vendors as adversaries', () => {
      expect(ownership).toContain('id="disclosure"');
      expect(ownership).toMatch(/do not claim certification by, affiliation with, or an implementation partnership/i);
      expect(ownership).toMatch(/nothing here should be read as a criticism of any of them/i);
      expect(ownership).toMatch(/make no claim of savings/i);
    });

    it('carries the locked CMS-0057-F definition and the sensitive-data warning', () => {
      expect(ownership).toMatch(
        /CMS-0057-F<\/strong> is the federal rule that requires Medicare Advantage, Medicaid, CHIP, and some/
      );
      expect(ownership).toMatch(/do not send PHI, member data, claim data, production credentials/i);
    });

    it('links the ownership clauses, the SOW questions, and the SOW review', () => {
      expect(ownership).toContain('https://cms-0057-f.com/guides/sow-ownership-clauses');
      expect(ownership).toContain('/insights/cms-0057-f/caps-vendor-sow-questions');
      expect(ownership).toContain('/services#offer-sow-review');
    });

    it('keeps the accessibility affordances and the mobile nav of the series', () => {
      expect(ownership).toContain('class="skip-to-main"');
      expect(ownership).toContain('<main id="main-content">');
      expect((ownership.match(/<h1[^>]*>/g) || []).length).toBe(1);
      expect(ownership).toContain('aria-label="Breadcrumb"');
      expect(ownership).not.toMatch(/\.nav-links\{display:none\}/);
      expect(ownership).toMatch(/@media\(max-width:820px\)\{[\s\S]*?\.nav-links\{[^}]*overflow-x:auto/);
    });

    it('keeps small dim text legible and the breadcrumb out of the sticky-nav styles', () => {
      // --text-dim (#475569 on white, ~7.6:1) carries the small metadata,
      // breadcrumb, footer and PHI-warning text; WCAG AA needs 4.5:1.
      expect(ownership).toContain('--text-dim:#475569');
      // An unscoped `nav{position:sticky…}` also styles the breadcrumb <nav>.
      expect(ownership).not.toMatch(/^\s*nav\{/m);
      expect(ownership).toMatch(/body>nav\{position:sticky/);
    });
  });

  describe('site deployment workflows', () => {
    const azure = readRepo('.github/workflows/deploy-static-site.yml');
    const pages = readRepo('.github/workflows/deploy-pages.yml');
    const siteReadme = read('README.md');

    it('keeps GitHub Pages as the workflow that deploys on push to main', () => {
      expect(pages).toMatch(/on:\s*\n\s*workflow_dispatch:\s*\n\s*push:\s*\n\s*branches: \[main\]/);
    });

    it('leaves the Azure Static Web Apps workflow on manual dispatch only', () => {
      // It failed on every push to main because its target resource no longer
      // resolves, so two deploys fired per site change and one was always red.
      const trigger = azure.slice(azure.indexOf('\non:'), azure.indexOf('permissions:'));
      expect(trigger).toContain('workflow_dispatch:');
      expect(trigger).not.toContain('push:');
      expect(azure).toContain('DORMANT');
    });

    it('leaves no workflow deploying the site to Azure Container Apps', () => {
      // The site has had four hosts: Azure Static Web Apps, Kubernetes, Azure
      // Container Apps, and now GitHub Pages. Each move left the previous path
      // behind, and the two Container Apps deploys stayed red for months
      // against a 'cho-site' resource that no longer exists.
      //
      // Deliberately narrower than "Pages is the only deployer":
      // deploy-static-site.yml can still deploy the site to Static Web Apps on
      // workflow_dispatch, which is the documented restore path. What must
      // never come back is the retired Container Apps resource or its image —
      // so every workflow is checked, with no exemptions.
      const workflows = fs
        .readdirSync(path.join(REPO, '.github/workflows'))
        .filter((f) => f.endsWith('.yml') || f.endsWith('.yaml'));

      // Guard against the glob silently matching nothing.
      expect(workflows.length).toBeGreaterThan(5);

      for (const file of workflows) {
        // Assert on what the workflow *does*, not what it says: the comments
        // explaining why the site deploys were removed name them on purpose.
        const steps = readRepo(`.github/workflows/${file}`)
          .split('\n')
          .filter((line) => !/^\s*#/.test(line))
          .join('\n');

        expect(`${file}: ${steps}`).not.toContain('cho-site');
        expect(`${file}: ${steps}`).not.toMatch(/IMAGE_PREFIX \}\}-site/);
      }
    });

    it('stops site-only changes from triggering the container workflows', () => {
      // Neither workflow builds the site any more, so a change under
      // src/site/** must not start either one. docker-build.yml drops the path
      // outright; deploy-azure-aks.yml matches 'src/**' and so needs the
      // explicit negation.
      const dockerBuild = readRepo('.github/workflows/docker-build.yml');
      const dockerTriggers = dockerBuild.slice(
        dockerBuild.indexOf('\non:'),
        dockerBuild.indexOf('concurrency:')
      );
      expect(dockerTriggers).not.toContain('src/site/**');

      const aks = readRepo('.github/workflows/deploy-azure-aks.yml');
      const aksTriggers = aks.slice(aks.indexOf('\non:'), aks.indexOf('concurrency:'));
      expect(aksTriggers).toContain("- 'src/**'");
      expect(aksTriggers).toContain("- '!src/site/**'");
    });

    it('leaves no build for the retired site container', () => {
      // Dockerfile, nginx.conf and the ACA probe-fix script were deleted with
      // the Container Apps deploys; nothing should reference them again.
      expect(fs.existsSync(path.join(SITE, 'Dockerfile'))).toBe(false);
      expect(fs.existsSync(path.join(SITE, 'nginx.conf'))).toBe(false);
      expect(fs.existsSync(path.join(REPO, 'scripts/deploy/fix-aca-site-probes.sh'))).toBe(false);
      expect(readRepo('scripts/deploy-local.sh')).not.toContain('src/site/Dockerfile');
    });

    it('documents GitHub Pages as the live deployment path', () => {
      expect(siteReadme).toContain('deploy-pages.yml');
      expect(siteReadme).not.toMatch(/The site is automatically deployed to Azure Static Web Apps/);
      // _redirects and staticwebapp.config.json are inert on Pages; say so.
      expect(siteReadme).toMatch(/neither is read by GitHub Pages/);
    });
  });

  describe('message sheet consistency', () => {
    it('locks the operating-model status labels', () => {
      expect(messageSheet).toContain('Deployment & operating models (locked status labels)');
      expect(messageSheet).toContain('**Under evaluation**');
      expect(messageSheet).toContain('**By engagement**');
    });

    it('adds Services to the documented information architecture', () => {
      expect(messageSheet).toMatch(/Primary nav .*Services.*Contact/);
      expect(messageSheet).toContain('/services');
    });

    it('locks the payer operations boundary and the cross-site split', () => {
      expect(messageSheet).toContain('Payer operations & core administration (locked)');
      expect(messageSheet).toMatch(/not business process outsourcing, an outsourced claims/i);
      expect(messageSheet).toContain('cms-0057-f.com (companion property)');
      expect(messageSheet).toMatch(/operated by Aurelianware, Inc\., the same company/i);
    });

    it('keeps the assistant knowledge pack aligned on both', () => {
      expect(knowledge).toMatch(/not.{0,20}business process\s+outsourcing/i);
      expect(knowledge).toContain('cms-0057-f.com');
      expect(knowledge).toContain('/services#payer-operations');
    });

    it('bans the unsupported services and deployment claims', () => {
      const banned = messageSheet.slice(messageSheet.indexOf('## BANNED phrases'));
      expect(banned).toMatch(/guaranteed compliance/i);
      expect(banned).toMatch(/certified by, partnered with, or endorsed by/i);
      expect(banned).toMatch(/SaaS is "available"/i);
    });
  });

  /**
   * Lead forms have failed twice on /pricing-api: first by validating input and
   * then discarding it with a redirect, and then by being wired to
   * lead-capture.js while the page CSS still forced display:none on the very
   * elements the handler reveals. Both failures were silent — the form looked
   * fine and submissions vanished. These assertions encode the contract.
   */
  describe('pricing API lead form', () => {
    it('submits through the shared lead-capture pipeline', () => {
      expect(pricingApi).toContain('data-lead-form');
      expect(pricingApi).toContain('data-lead-interest="pricing-api-access"');
      expect(pricingApi).toContain('action="__FORMSPREE_LEADS_ENDPOINT__"');
    });

    it('never discards the submission by redirecting instead of posting', () => {
      expect(pricingApi).not.toMatch(/window\.location\.href\s*=\s*['"]\/contact/);
    });

    it('exposes the hooks lead-capture.js needs to report outcomes', () => {
      expect(pricingApi).toContain('data-lead-error');
      expect(pricingApi).toContain('data-lead-thankyou');
    });

    it('does not force display:none on elements the handler reveals', () => {
      // lead-capture.js only toggles the `hidden` attribute (el.hidden = false).
      // An author-level `display: none` on the class outranks the UA stylesheet's
      // [hidden] rule, so the element stays invisible and a successful submit
      // looks broken. The base rules must be visible; [hidden] does the hiding.
      expect(pricingApi).toMatch(/\.form-error\s*\{[^}]*display:\s*block/);
      expect(pricingApi).toMatch(/\.form-success\s*\{[^}]*display:\s*block/);
      expect(pricingApi).toMatch(/\.form-error\[hidden\][\s\S]{0,40}\{[^}]*display:\s*none/);
    });

    it('reveals by clearing `hidden`, which is what the CSS contract assumes', () => {
      // If lead-capture.js ever switches to style.display the rules above stop
      // matching the mechanism, so pin the assumption here too.
      expect(leadCapture).toMatch(/\.hidden\s*=\s*false/);
    });

    it('does not promise an API key that is never issued', () => {
      expect(pricingApi).not.toMatch(/Your API Key is Ready/i);
      expect(pricingApi).not.toContain('apiKeyValue');
    });
  });
});

/**
 * Cloudflare Pages already serves foo.html at /foo and foo/index.html at /foo/,
 * 308-redirecting the other spellings, in one hop. A 258-rule _redirects that
 * restated this (translated from staticwebapp.config.json) looped on /founder,
 * /login and every directory page under `wrangler pages dev`, and silently lost
 * everything past Pages' 100-dynamic-rule limit. These assertions keep the file
 * to rules that move a page.
 */
describe('Cloudflare Pages routing config', () => {
  const rules = redirects
    .split('\n')
    .map((line) => line.trim())
    .filter((line) => line && !line.startsWith('#'))
    .map((line) => line.split(/\s+/));
  const clean = (url: string): string => url.replace(/(\/index)?\.html$/, '').replace(/\/$/, '') || '/';

  it('has well-formed, relative, in-limit rules', () => {
    expect(rules.length).toBeLessThanOrEqual(100);
    for (const rule of rules) {
      expect(rule).toHaveLength(3);
      expect(rule[0].startsWith('/')).toBe(true);
      expect(rule[1].startsWith('/')).toBe(true);
    }
  });

  it('never restates the Pages defaults (no .html rewrites, no slash catch-all)', () => {
    for (const [from, to, status] of rules) {
      expect(status).not.toBe('200');
      expect(from).not.toContain('*');
      // /docs/ -> /docs is the one allowed normalization: docs.html and
      // docs/index.html both exist, so Pages would otherwise serve both.
      if (from === '/docs/' && to === '/docs') continue;
      expect(clean(from)).not.toBe(clean(to));
    }
  });

  it('collapses /docs/ onto the canonical /docs', () => {
    expect(fs.existsSync(path.join(SITE, 'docs.html'))).toBe(true);
    expect(fs.existsSync(path.join(SITE, 'docs', 'index.html'))).toBe(true);
    expect(rules).toContainEqual(['/docs/', '/docs', '301']);
  });

  it('does not cache un-hashed CSS, JS or images as immutable', () => {
    const headers = read('_headers');
    expect(headers).not.toMatch(/Cache-Control:[^\n]*immutable/);
    // Pages joins Cache-Control across matching rules, so every override of the
    // /* default must detach it first.
    for (const block of headers.split(/\n(?=\/)/).filter((b) => b.startsWith('/') && !b.startsWith('/*\n'))) {
      if (/Cache-Control:/.test(block)) expect(block).toMatch(/! Cache-Control/);
    }
    expect(headers).toMatch(/Strict-Transport-Security: max-age=\d{7,}/);
  });
});

/**
 * /services/qnxt-cms-0057-f-adapter — gated lead magnet for the QNXT adapter
 * scoping questionnaire. Locked copy and constraints live in MESSAGE_SHEET.md
 * ("QNXT CMS-0057-F adapter scoping"). The page must frame an adapter as
 * per-plan scoping and build work, never as a finished product, and must not
 * publish the full questionnaire.
 */
describe('QNXT CMS-0057-F adapter scoping page', () => {
  const PAGE = 'services/qnxt-cms-0057-f-adapter.html';
  const URL = 'https://cloudhealthoffice.com/services/qnxt-cms-0057-f-adapter';
  const adapter = read(PAGE);
  const form = adapter.match(/<form[^>]*id="qnxtAdapterForm"[\s\S]*?<\/form>/)?.[0] ?? '';
  const visibleText = decodeEntities(
    adapter
      // Case-insensitive and tolerant of `</script >` so no script body can
      // leak into the copy checks.
      .replace(/<script\b[\s\S]*?<\/script[^>]*>/gi, ' ')
      .replace(/<[^>]+>/g, ' ')
  );

  describe('routing and discovery', () => {
    it('ships at its clean URL with no _redirects rule', () => {
      expect(fs.existsSync(path.join(SITE, PAGE))).toBe(true);
      expect(redirects).not.toContain('qnxt-cms-0057-f-adapter');
    });

    it('routes the clean URL in staticwebapp.config.json', () => {
      const routes = swaConfig.routes as Array<Record<string, unknown>>;
      expect(routes).toContainEqual({
        route: '/services/qnxt-cms-0057-f-adapter',
        rewrite: '/services/qnxt-cms-0057-f-adapter.html'
      });
    });

    it('is listed in the sitemap', () => {
      expect(sitemap).toContain(`<loc>${URL}</loc>`);
    });

    it('is linked from the services index and the readiness and implementation entries', () => {
      const offer = (id: string) =>
        services.match(new RegExp(`<article class="svc-offer" id="${id}">[\\s\\S]*?</article>`))?.[0] ?? '';
      expect(offer('offer-assessment')).toContain('href="/services/qnxt-cms-0057-f-adapter"');
      expect(offer('offer-implementation')).toContain('href="/services/qnxt-cms-0057-f-adapter"');
      const intro = services.slice(services.indexOf('id="offerings"'), services.indexOf('id="offer-assessment"'));
      expect(intro).toContain('href="/services/qnxt-cms-0057-f-adapter"');
    });
  });

  describe('metadata', () => {
    it('has a descriptive title, canonical, description, and social cards', () => {
      const title = adapter.match(/<title>([^<]+)<\/title>/)?.[1] ?? '';
      // Lead with descriptive terms: "CloudHealth" collides with an unrelated product.
      expect(title).toMatch(/^QNXT CMS-0057-F/);
      expect(title).toMatch(/QNXT FHIR adapter/i);
      expect(adapter).toContain(`<link rel="canonical" href="${URL}" />`);
      expect(adapter).toMatch(/<meta name="description" content="[^"]{80,160}"/);
      expect(adapter).toContain(`property="og:url" content="${URL}"`);
      expect(adapter).toContain('property="og:title"');
      expect(adapter).toContain('name="twitter:card" content="summary_large_image"');
    });

    it('parses its structured data and makes no Offer, Review, or rating claims', () => {
      const blocks = jsonLdBlocks(adapter);
      expect(blocks.length).toBeGreaterThan(0);
      const raw = JSON.stringify(blocks);
      expect(raw).toContain('"BreadcrumbList"');
      for (const banned of ['"Offer"', '"Review"', '"AggregateRating"']) {
        expect(raw).not.toContain(banned);
      }
    });
  });

  describe('content', () => {
    it('carries the locked hero and the CMS-0057-F definition', () => {
      // Updated November 21, 2026: the file drop is the default path; a live adapter is optional.
      expect(adapter).toContain('<h1>Scoping QNXT for CMS-0057-F.</h1>');
      expect(visibleText).toContain('Most plans start with the extracts QNXT already produces, sent to a daily file drop.');
      expect(visibleText).toContain(
        'are required from January 1, 2027, and most of the data behind them already lives in QNXT. The hard part is getting it out cleanly.'
      );
      expect(visibleText).toContain(
        'CMS-0057-F is the federal rule that requires Medicare Advantage, Medicaid, CHIP, and some exchange plans'
      );
    });

    it('describes the questionnaire, workshop, and fixed-scope SOW sequence, file drop first, optional adapter second', () => {
      const flow = adapter.match(/<ol class="ev-flow">[\s\S]*?<\/ol>/)?.[0] ?? '';
      const steps = [...flow.matchAll(/<strong>([^<]+)<\/strong>/g)].map((m) => m[1]);
      expect(steps).toEqual(['Questionnaire', '90-minute discovery workshop', 'Fixed-scope SOW']);
      expect(adapter).toContain('Phase 1 &middot; Daily file drop');
      expect(adapter).toContain('Phase 2 &middot; Optional live adapter');
      expect(adapter).toContain('File drop first');
      expect(adapter).not.toContain('Read path first');
    });

    it('previews all nine questionnaire sections, A to I, without publishing the full questionnaire', () => {
      const sections = [...adapter.matchAll(/<li class="svc-qsection">([\s\S]*?)<\/li>\s*(?=<li class="svc-qsection">|<\/ol>)/g)];
      expect(sections).toHaveLength(9);
      const letters = [...adapter.matchAll(/class="svc-qsection__letter" aria-hidden="true">([A-I])</g)].map((m) => m[1]);
      expect(letters.join('')).toBe('ABCDEFGHI');
      for (const [section] of sections) {
        const questions = (section.match(/<li>/g) || []).length;
        expect(questions).toBeGreaterThanOrEqual(1);
        expect(questions).toBeLessThanOrEqual(2);
      }
      // The full questionnaire is emailed, never linked as a document.
      expect(adapter).not.toMatch(/href="[^"]*\.(?:pdf|docx?|xlsx?)"/i);
    });

    it('never implies a finished adapter, a live customer, or a compliance guarantee', () => {
      expect(visibleText).not.toMatch(/\b(?:our|the) (?:production|packaged|off-the-shelf|turnkey) (?:QNXT )?adapter\b/i);
      expect(visibleText).not.toMatch(/\b(?:proven|in production at|live at|deployed at|trusted by)\b/i);
      expect(visibleText).not.toMatch(/guarantee[sd]? compliance|ensures? compliance|fully compliant/i);
      expect(visibleText).not.toMatch(/\bcertified\b(?! or)/i);
      // No customer or vendor logos: the only image is our own nav logo.
      for (const [img] of adapter.matchAll(/<img[^>]*>/g)) {
        expect(img).toContain('/graphics/logo-cloudhealthoffice-');
      }
      expect(visibleText).toContain('No finished or packaged QNXT adapter.');
    });

    it('keeps the credibility statement short and evidence-backed', () => {
      const cred = adapter.match(/<p class="svc-cred">([\s\S]*?)<\/p>/)?.[1] ?? '';
      expect(decodeEntities(cred.replace(/<[^>]+>/g, ' '))).toMatch(/25\+ years in payer core systems/);
      expect(cred).toContain('href="/founder"');
    });
  });

  describe('gated form', () => {
    it('reuses the shared lead-capture path and Formspree endpoint placeholder', () => {
      expect(form).toContain('data-lead-form');
      expect(form).toContain('data-lead-interest="qnxt-adapter-questionnaire"');
      expect(form).toContain('action="__FORMSPREE_LEADS_ENDPOINT__"');
      expect(form).toContain('method="POST"');
      expect(adapter).toContain('data-lead-thankyou data-for="qnxtAdapterForm"');
    });

    it('collects name, work email, plan, role, and lines of business, with QNXT version optional', () => {
      for (const [id, name] of [
        ['qa-first', 'firstName'],
        ['qa-last', 'lastName'],
        ['qa-email', 'email'],
        ['qa-plan', 'company'],
        ['qa-role', 'role'],
        ['qa-version', 'qnxtVersion']
      ]) {
        expect(form).toContain(`for="${id}"`);
        expect(form).toMatch(new RegExp(`id="${id}"[^>]*name="${name}"`));
      }
      for (const id of ['qa-first', 'qa-last', 'qa-email', 'qa-plan', 'qa-role']) {
        expect(form).toMatch(new RegExp(`id="${id}"[^>]*required`));
      }
      expect(form).not.toMatch(/id="qa-version"[^>]*required/);
      expect(form).toMatch(/<fieldset[^>]*>\s*<legend>Line\(s\) of business \*<\/legend>/);
      expect((form.match(/type="checkbox" name="lineOfBusiness"/g) || []).length).toBeGreaterThanOrEqual(4);
      expect(adapter).toContain("setCustomValidity(picked.length ? '' : 'Select at least one line of business.')");
    });

    it('offers both calls to action as named submit buttons', () => {
      expect(form).toMatch(/<button type="submit" name="request" value="questionnaire"[^>]*>Get the full questionnaire<\/button>/);
      expect(form).toMatch(/<button type="submit" name="request" value="scoping-call"[^>]*>Request a scoping call<\/button>/);
      expect(leadCapture).toContain('e.submitter');
      expect(leadCapture).toContain('submitParams.form_cta = cta');
    });

    it('confirms the questionnaire and a workshop time, and moves focus there', () => {
      const thanks = adapter.match(/<div data-lead-thankyou[\s\S]*?<\/div>/)?.[0] ?? '';
      expect(thanks).toContain('tabindex="-1"');
      expect(thanks).toMatch(/email the full questionnaire/);
      expect(thanks).toMatch(/propose a time for the 90-minute\s+discovery workshop/);
      expect(leadCapture).toContain("thankyou.hasAttribute('tabindex')");
    });

    it('shows the sensitive-data warning and an accessible error region', () => {
      expect(form).toMatch(/do not send PHI, member data, claim data, production credentials, security secrets/i);
      expect(form).toContain('data-lead-error role="alert"');
    });
  });

  describe('analytics and attribution', () => {
    it('registers a named page-view event and tags the CTAs', () => {
      expect(analytics).toContain("'/services/qnxt-cms-0057-f-adapter': 'qnxt_adapter_page_view'");
      expect(adapter).toContain('data-ga-event="qnxt_adapter_cta_click"');
    });

    it('relies on the shared scripts for cross-site attribution rather than its own tracking', () => {
      // build.mjs injects analytics-events.js and lead-capture.js; the latter
      // copies getAttribution() into hidden fields on submit.
      expect(leadCapture).toContain('window.choIdentity.getAttribution()');
      expect(adapter).not.toMatch(/gtag\(|googletagmanager|segment\.com|mixpanel|hotjar|posthog/i);
    });
  });

  describe('accessibility and layout', () => {
    it('has the skip link, one h1, a main landmark, and the shared nav', () => {
      expect(adapter).toContain('class="skip-to-main"');
      expect(adapter).toContain('<main id="main-content">');
      expect((adapter.match(/<h1[^>]*>/g) || []).length).toBe(1);
      expect(mainNavOf(adapter)).toContain('href="/services"');
      expect(adapter).toContain('id="mobileMenuToggle"');
    });

    it('gives keyboard focus a visible ring that outranks the .cho-leadform outline reset', () => {
      // conversion.css loads after services.css and sets `outline: none` on
      // `.cho-leadform input:focus`; an equally specific override would lose.
      for (const el of ['input', 'select', 'button']) {
        expect(servicesCss).toContain(`.cho-leadform.svc-gate ${el}:focus-visible`);
      }
      expect(adapter.indexOf('/css/services.css')).toBeLessThan(adapter.indexOf('/css/conversion.css'));
    });

    it('lets the questionnaire grid collapse to one column on a phone', () => {
      expect(servicesCss).toMatch(/\.ev \.svc-qsections \{[\s\S]*?minmax\(min\(\d+px, 100%\), 1fr\)/);
    });
  });
});

/**
 * /services/dental-payers — CMS-0057-F and core administration for dental
 * plans. Locked copy lives in MESSAGE_SHEET.md ("Dental plans"). The page must
 * not claim a finished dental benefits engine, named dental customers, or a
 * settled CMS-0057-F status for exchange stand-alone dental plans.
 */
describe('Dental plans page', () => {
  const PAGE = 'services/dental-payers.html';
  const URL = 'https://cloudhealthoffice.com/services/dental-payers';
  const dental = read(PAGE);
  const visibleText = decodeEntities(
    dental.replace(/<script\b[\s\S]*?<\/script[^>]*>/gi, ' ').replace(/<[^>]+>/g, ' ')
  ).replace(/\s+/g, ' ');

  it('ships at its clean URL and is routed, mapped, and linked', () => {
    expect(fs.existsSync(path.join(SITE, PAGE))).toBe(true);
    expect(redirects).not.toContain('dental-payers');
    const routes = swaConfig.routes as Array<Record<string, unknown>>;
    expect(routes).toContainEqual({ route: '/services/dental-payers', rewrite: '/services/dental-payers.html' });
    expect(sitemap).toContain(`<loc>${URL}</loc>`);
    expect(services).toContain('href="/services/dental-payers"');
    expect(analytics).toContain("'/services/dental-payers': 'dental_payer_page_view'");
  });

  it('leads its title with descriptive terms and carries canonical and social metadata', () => {
    const title = dental.match(/<title>([^<]+)<\/title>/)?.[1] ?? '';
    expect(title).toMatch(/^Dental Payer Administration Software/);
    expect(dental).toContain(`<link rel="canonical" href="${URL}" />`);
    expect(dental).toMatch(/<meta name="description" content="[^"]{80,160}"/);
    expect(dental).toContain(`property="og:url" content="${URL}"`);
    const raw = JSON.stringify(jsonLdBlocks(dental));
    expect(raw).toContain('"BreadcrumbList"');
    for (const banned of ['"Offer"', '"Review"', '"AggregateRating"']) expect(raw).not.toContain(banned);
  });

  it('carries the locked hero and the CMS-0057-F definition', () => {
    expect(dental).toContain('<h1>Dental plans have the same 2027 FHIR deadline.</h1>');
    expect(visibleText).toContain(
      'CMS-0057-F is the federal rule that requires Medicare Advantage, Medicaid, CHIP, and some exchange plans'
    );
  });

  it('states its limits and avoids overclaims', () => {
    expect(visibleText).toContain('not shipped as a finished dental benefits engine');
    expect(visibleText).toContain('No named dental plan customers');
    expect(visibleText).toMatch(/Exchange SADP\s+Confirm with counsel/);
    expect(visibleText).not.toMatch(/free CMS-0057-F/i);
  });

  it('keeps the PHI warning on its lead form', () => {
    const form = dental.match(/<form[^>]*id="dentalPayerForm"[\s\S]*?<\/form>/)?.[0] ?? '';
    expect(form).toContain('action="__FORMSPREE_LEADS_ENDPOINT__"');
    expect(form).toMatch(/do not send PHI/);
  });
});
