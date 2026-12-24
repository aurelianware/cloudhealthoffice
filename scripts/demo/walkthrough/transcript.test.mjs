import { test } from 'node:test';
import assert from 'node:assert/strict';
import { cueTexts, withTranscript } from './transcript-to-page.mjs';

const vtt = `WEBVTT\n\n1\n00:00:01.000 --> 00:00:03.000\nFirst line, $1.00 & <more>.\n\n2\n00:00:04.000 --> 00:00:06.000\nSecond\nline.\n`;
const page = `<script type="application/ld+json">{"@context": "https://schema.org", "@graph": [{"@type": "VideoObject", "name": "X", "contentUrl": "https://example.com/media/demo/x.mp4", "embedUrl": "https://example.com/demo-x", "duration": "PT1M"}]}</script>
<main><section id="x"><video><source src="/media/demo/x.mp4" type="video/mp4"></video></section>
<section id="more">More</section></main>`;

test('cue texts come out in order, one per cue, as plain text', () => {
  assert.deepEqual(cueTexts(vtt), ['First line, $1.00 & <more>.', 'Second line.']);
});

test('the transcript goes after the video section and into the VideoObject', () => {
  const out = withTranscript(page, 'x', cueTexts(vtt));
  assert(out.indexOf('<!-- transcript:x start') > out.indexOf('</section>'));
  assert(out.indexOf('<!-- transcript:x end -->') < out.indexOf('<section id="more">'));
  assert(out.includes('<p>First line, $1.00 &amp; &lt;more&gt;.</p>'));
  const json = JSON.parse(out.match(/<script type="application\/ld\+json">([\s\S]*?)<\/script>/)[1]);
  assert.equal(json['@graph'][0].transcript, 'First line, $1.00 & <more>. Second line.');
});

test('running again replaces the transcript instead of adding a second one', () => {
  const once = withTranscript(page, 'x', ['Old.']);
  const twice = withTranscript(once, 'x', ['New.']);
  assert.equal(twice.split('<!-- transcript:x start').length, 2);
  assert(twice.includes('<p>New.</p>') && !twice.includes('<p>Old.</p>'));
  assert.equal(JSON.parse(twice.match(/<script type="application\/ld\+json">([\s\S]*?)<\/script>/)[1])['@graph'][0].transcript, 'New.');
});
