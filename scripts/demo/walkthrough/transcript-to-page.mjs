#!/usr/bin/env node
// Writes a narrated demo video's transcript onto its watch page.
//
// The transcript is the video's own captions file (src/site/media/demo/<name>.vtt),
// so the page says exactly what the narrator says. It goes in two places on the
// page whose VideoObject plays /media/demo/<name>.mp4 and names that page as its
// embedUrl (the video's watch page):
//
//   - a collapsed "Transcript" section right after the video's section, so the
//     video stays the first and main thing on the page (Google indexes a video
//     only where it is the page's main content);
//   - the VideoObject's "transcript" property.
//
// Run again after a new take: the section between the transcript:<name> markers
// and the "transcript" property are replaced, nothing else changes.
// publish-to-site.sh runs this for you when the take has captions.
//
// Usage:
//   node scripts/demo/walkthrough/transcript-to-page.mjs            # every .vtt in media/demo
//   node scripts/demo/walkthrough/transcript-to-page.mjs texas rate-change
//   node scripts/demo/walkthrough/transcript-to-page.mjs --check    # exit 1 if a page is out of date
import { readFileSync, writeFileSync, readdirSync, existsSync } from 'node:fs';
import { join, dirname, basename } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const SITE = join(here, '..', '..', '..', 'src', 'site');
const MEDIA = join(SITE, 'media', 'demo');
// A walkthrough name, as record.js and the media files use it.
const NAME = /^[a-z0-9][a-z0-9-]*$/;

const escapeHtml = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
// JSON inside a <script> element: never let "</script>" or "<!--" appear.
const jsonString = (s) => JSON.stringify(s).replace(/</g, '\\u003c');

/** The spoken lines of a WebVTT file, in order, one per cue. Taken as plain
 * text: the recorder writes no cue markup, and the page escapes every line. */
export function cueTexts(vtt) {
  const blocks = vtt.replace(/\r/g, '').split(/\n{2,}/);
  const out = [];
  for (const block of blocks) {
    const lines = block.split('\n');
    const timing = lines.findIndex((l) => l.includes('-->'));
    if (timing < 0) continue;
    const text = lines.slice(timing + 1).join(' ').replace(/\s+/g, ' ').trim();
    if (text) out.push(text);
  }
  return out;
}

/** The section that goes after the video, between its markers. */
export function transcriptSection(name, lines) {
  const id = `${name}-transcript`;
  return [
    `<!-- transcript:${name} start. Written from media/demo/${name}.vtt by scripts/demo/walkthrough/transcript-to-page.mjs; edit the captions, not this. -->`,
    `<section id="${id}" class="demo-transcript" aria-labelledby="${id}-heading">`,
    '<div class="wrap">',
    '<details>',
    `<summary><h2 id="${id}-heading" style="display:inline;font-size:1.1rem;">Transcript</h2></summary>`,
    ...lines.map((l) => `<p>${escapeHtml(l)}</p>`),
    '</details>',
    '</div>',
    '</section>',
    `<!-- transcript:${name} end -->`,
  ].join('\n');
}

const pageUrlPath = (file) => (basename(file, '.html') === 'index' ? '/' : `/${basename(file, '.html')}`);

/** The watch page for <name>: its VideoObject plays the file and embeds on itself. */
export function findWatchPage(name, files) {
  for (const file of files) {
    const html = readFileSync(file, 'utf8');
    for (const m of html.matchAll(/<script type="application\/ld\+json">([\s\S]*?)<\/script>/g)) {
      let data;
      try { data = JSON.parse(m[1]); } catch { continue; }
      const nodes = Array.isArray(data['@graph']) ? data['@graph'] : [data];
      for (const n of nodes) {
        if (n?.['@type'] !== 'VideoObject') continue;
        if (!String(n.contentUrl ?? '').endsWith(`/media/demo/${name}.mp4`)) continue;
        if (new URL(n.embedUrl ?? 'https://x.invalid/none').pathname !== pageUrlPath(file)) continue;
        return file;
      }
    }
  }
  return null;
}

/** The page with the transcript section and the VideoObject's transcript in place. */
export function withTranscript(html, name, lines) {
  const section = transcriptSection(name, lines);
  if (!NAME.test(name)) throw new Error(`not a walkthrough name: ${name}`);
  // Plain string search for the markers: the name never becomes a pattern.
  const startMark = `<!-- transcript:${name} start`;
  const endMark = `<!-- transcript:${name} end -->`;
  const start = html.indexOf(startMark);
  const end = start < 0 ? -1 : html.indexOf(endMark, start);
  let out;
  if (start >= 0 && end >= 0) {
    out = html.slice(0, start) + section + html.slice(end + endMark.length);
  } else {
    // Right after the section that holds the video.
    const video = html.indexOf(`src="/media/demo/${name}.mp4"`);
    if (video < 0) throw new Error(`no <video> playing /media/demo/${name}.mp4`);
    const close = html.indexOf('</section>', video);
    if (close < 0) throw new Error('the video is not inside a <section>');
    const at = close + '</section>'.length;
    out = `${html.slice(0, at)}\n${section}${html.slice(at)}`;
  }

  // The VideoObject's "transcript": replace it, or add it after "duration".
  const text = jsonString(lines.join(' '));
  out = out.replace(/<script type="application\/ld\+json">([\s\S]*?)<\/script>/g, (whole, json) => {
    if (!json.includes(`/media/demo/${name}.mp4"`)) return whole;
    let next;
    if (/"transcript": "(?:[^"\\]|\\.)*"/.test(json)) {
      next = json.replace(/"transcript": "(?:[^"\\]|\\.)*"/, () => `"transcript": ${text}`);
    } else {
      next = json.replace(/("duration": "[^"]*")/, (d) => `${d}, "transcript": ${text}`);
    }
    JSON.parse(next); // never write broken structured data
    return whole.replace(json, () => next);
  });
  return out;
}

function main(argv) {
  const check = argv.includes('--check');
  const asked = argv.filter((a) => !a.startsWith('--'));
  const names = asked.length ? asked : readdirSync(MEDIA).filter((f) => f.endsWith('.vtt')).map((f) => basename(f, '.vtt')).sort();
  const pages = readdirSync(SITE).filter((f) => f.endsWith('.html')).map((f) => join(SITE, f));
  let stale = 0;
  for (const name of names) {
    if (!NAME.test(name)) { console.error(`${name}: not a walkthrough name`); return 2; }
    const vtt = join(MEDIA, `${name}.vtt`);
    if (!existsSync(vtt)) { console.log(`${name}: no captions file (${name}.vtt), so no transcript`); continue; }
    const page = findWatchPage(name, pages);
    if (!page) { console.log(`${name}: no watch page plays /media/demo/${name}.mp4, so no transcript`); continue; }
    const lines = cueTexts(readFileSync(vtt, 'utf8'));
    const before = readFileSync(page, 'utf8');
    const after = withTranscript(before, name, lines);
    if (before === after) { console.log(`${name}: ${basename(page)} up to date (${lines.length} lines)`); continue; }
    if (check) { console.log(`${name}: ${basename(page)} transcript is out of date`); stale += 1; continue; }
    writeFileSync(page, after);
    console.log(`${name}: transcript written to ${basename(page)} (${lines.length} lines)`);
  }
  return stale ? 1 : 0;
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) process.exit(main(process.argv.slice(2)));
