// node --test scripts/demo/walkthrough/narration.test.mjs
// The ffmpeg test is skipped where ffmpeg is not installed.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, writeFileSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { spokenText, wavDurationMs, captionTracks, holdMs, writeCaptionTracks } from './narration.js';
import { mixArgs, shiftTimeline, DEFAULT_OFFSET_MS, matchOnsets, alignTimeline, STRIP_W, STRIP_H } from './narrate.mjs';

function wav(ms, rate = 24000) {
  const samples = Math.round((rate * ms) / 1000);
  const buf = Buffer.alloc(44 + samples * 2);
  buf.write('RIFF', 0); buf.writeUInt32LE(36 + samples * 2, 4); buf.write('WAVE', 8);
  buf.write('fmt ', 12); buf.writeUInt32LE(16, 16); buf.writeUInt16LE(1, 20); buf.writeUInt16LE(1, 22);
  buf.writeUInt32LE(rate, 24); buf.writeUInt32LE(rate * 2, 28); buf.writeUInt16LE(2, 32); buf.writeUInt16LE(16, 34);
  buf.write('data', 36); buf.writeUInt32LE(samples * 2, 40);
  return buf;
}

test('screen wording is spoken the way a claims team says it', () => {
  assert.equal(spokenText('CMS-0057-F metrics'), 'CMS zero zero five seven F metrics');
  assert.equal(spokenText('therapeutic exercise (97110)'), 'therapeutic exercise (nine seven one one zero)');
  assert.equal(spokenText('an X12 275 naming this case'), 'an X12 two seventy-five naming this case');
  assert.equal(spokenText('This 275 carries'), 'This two seventy-five carries');
  assert.equal(spokenText('CHO keeps who decided'), 'Cloud Health Office keeps who decided');
  // Not inside other words or amounts.
  assert.equal(spokenText('$1,275.00 and CHOICE'), '$1,275.00 and CHOICE');
});

test('reads the length of a PCM WAV', () => {
  assert.equal(wavDurationMs(wav(2500)), 2500);
  assert.equal(wavDurationMs(Buffer.from('not a wav at all, not at all')), null);
});

test('a voiced caption stays up for its line plus a breath, never under the floor', () => {
  assert.equal(holdMs(null, 9000), 9000);
  assert.equal(holdMs(6000, 9000), 6900);
  assert.equal(holdMs(1000, 9000), 4500);
});

test('caption tracks follow the timeline', () => {
  const timeline = [
    { index: 1, text: 'First line.', startMs: 1200, endMs: 6000 },
    { index: 2, text: 'Second line.', say: 'Second, spoken.', startMs: 7500, endMs: 3_725_004 },
  ];
  const { srt, vtt, lines } = captionTracks(timeline);
  assert.match(srt, /^1\n00:00:01,200 --> 00:00:06,000\nFirst line\.\n/);
  assert.match(srt, /2\n00:00:07,500 --> 01:02:05,004\nSecond line\.\n/);
  assert.match(vtt, /^WEBVTT\n\n1\n00:00:01\.200 --> 00:00:06\.000\n/);
  assert.equal(lines, '01  First line.\n02  Second line.\n    say: Second, spoken.\n');
});

test('the mix puts each line at its caption time', { skip: spawnSync('ffmpeg', ['-version']).status !== 0 }, async () => {
  const dir = mkdtempSync(path.join(tmpdir(), 'narrate-'));
  try {
    const run = (args) => assert.equal(spawnSync('ffmpeg', ['-y', '-loglevel', 'error', ...args]).status, 0);
    run(['-f', 'lavfi', '-i', 'testsrc=size=320x200:rate=25:duration=6', '-c:v', 'libvpx', path.join(dir, 't.webm')]);
    run(['-f', 'lavfi', '-i', 'sine=frequency=440:duration=1', path.join(dir, '01.wav')]);
    run(['-f', 'lavfi', '-i', 'sine=frequency=660:duration=1', path.join(dir, '02.wav')]);
    const timeline = [
      { index: 1, text: 'One.', startMs: 1000, endMs: 3000, audio: '01.wav' },
      { index: 2, text: 'Two.', startMs: 3500, endMs: 6000, audio: '02.wav' },
    ];
    await writeCaptionTracks(dir, 't', timeline);
    const output = path.join(dir, 't-narrated.mp4');
    const clips = timeline.map((c) => ({ ...c, file: path.join(dir, c.audio) }));
    assert.equal(spawnSync('ffmpeg', mixArgs({ video: path.join(dir, 't.webm'), clips, output })).status, 0);
    const streams = spawnSync('ffprobe', ['-v', 'error', '-show_entries', 'stream=codec_name', '-of', 'csv=p=0', output], { encoding: 'utf8' }).stdout;
    assert.deepEqual(streams.trim().split('\n').sort(), ['aac', 'h264']);
    // Where the sound is: silencedetect reports the gaps between the two tones.
    const log = spawnSync('ffmpeg', ['-i', output, '-af', 'silencedetect=n=-40dB:d=0.3', '-f', 'null', '-'], { encoding: 'utf8' }).stderr;
    const ends = [...log.matchAll(/silence_end: ([\d.]+)/g)].map((m) => Number(m[1]));
    assert.ok(Math.abs(ends[0] - 1.0) < 0.15, `first line starts near 1.0 s, got ${ends[0]}`);
    assert.ok(Math.abs(ends[1] - 3.5) < 0.15, `second line starts near 3.5 s, got ${ends[1]}`);
    assert.match(readFileSync(path.join(dir, 't.srt'), 'utf8'), /00:00:01,000 --> 00:00:03,000/);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('a WAV written to disk reads back the same', () => {
  const dir = mkdtempSync(path.join(tmpdir(), 'wav-'));
  try {
    writeFileSync(path.join(dir, 'a.wav'), wav(1234));
    assert.equal(wavDurationMs(readFileSync(path.join(dir, 'a.wav'))), 1234);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('the voice and caption tracks move together by the offset', () => {
  assert.equal(DEFAULT_OFFSET_MS, 450);
  const [a, b] = shiftTimeline([{ startMs: 1000, endMs: 4000 }, { startMs: 0, endMs: 100 }], 450);
  assert.deepEqual([a.startMs, a.endMs], [1450, 4450]);
  assert.deepEqual(shiftTimeline([{ startMs: 100, endMs: 300 }], -200)[0].startMs, 0);
  assert.equal(b.startMs, 450);
});

test('each line is placed where its caption shows in the video, even as the video falls behind', () => {
  const size = STRIP_W * STRIP_H;
  const strip = (v) => Buffer.alloc(size, v);
  // 25 fps: caption A (grey 40) from frame 30 (1.2 s), caption B (grey 200) from frame 150 (6.0 s).
  const frames = Array.from({ length: 250 }, (_, i) => strip(i < 30 ? 120 : i < 150 ? 40 : 200));
  const logged = [1000, 5000]; // B shows 1 s later than logged
  const onsets = matchOnsets(frames, [strip(40), strip(200)], logged);
  assert.deepEqual(onsets, [1200, 6000]);
  // No screenshot, or nothing close enough: null.
  assert.deepEqual(matchOnsets(frames, [null, strip(90)], logged), [null, null]);
  const placed = alignTimeline([{ index: 1, startMs: 1000, endMs: 4000 }, { index: 2, startMs: 5000, endMs: 8000 },
    { index: 3, startMs: 9000, endMs: 9500 }], [1200, 6000, null]);
  assert.deepEqual(placed.map((c) => c.startMs), [1200, 6000, 10000]); // the third keeps the 1 s gap of the one before
  assert.deepEqual(placed.map((c) => c.matched), [true, true, false]);
  assert.equal(alignTimeline([{ index: 1, startMs: 1000, endMs: 2000 }], [null])[0].startMs, 1000 + DEFAULT_OFFSET_MS);
});
