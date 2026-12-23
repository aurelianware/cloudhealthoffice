// Lays a walkthrough's voice clips onto its video, at the times the recorder
// put each caption on screen, and writes <name>-narrated.mp4 (H.264 + AAC).
// The captions are already burned into the picture; the .srt and .vtt beside
// it carry the same words for players and uploads that want a caption track.
//
//   node narrate.mjs [out-dir] [name]
//
// Needs <name>.webm and <name>.timeline.json from a take recorded with
// VOICE=google-tts or VOICE=recorded (see narration.js), and ffmpeg.
// The video runs a little behind the recorder's clock, and the gap grows
// through a take (first narrated takes, Dec 23 2026: 0.4 s at the start, 2.2 s
// by the end of a 106 s video), so a fixed offset can't place the voice. Each
// line is placed where its caption actually appears in the video: the bottom
// strip of the caption box in the recorder's screenshot for that caption
// (NN<step>.png) is matched against the video's frames, searching from its
// logged time. A caption that can't be matched keeps its logged time plus the
// gap measured on the caption before it (DEFAULT_OFFSET_MS before any match).
// NARRATION_OFFSET_MS replaces matching with one fixed offset.

import { spawnSync } from 'node:child_process';
import { existsSync, readFileSync, readdirSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { captionTracks } from './narration.js';

export const DEFAULT_OFFSET_MS = 450;

export const shiftTimeline = (timeline, offsetMs) => timeline.map((c) => ({
  ...c, startMs: Math.max(0, c.startMs + offsetMs), endMs: Math.max(0, c.endMs + offsetMs) }));

// The caption box's bottom strip in a 1440x900 recording (the box sits 28 px
// above the bottom, centred), shrunk to STRIP_W x STRIP_H grey pixels.
const CROP = 'crop=400:38:520:826';
export const STRIP_W = 100;
export const STRIP_H = 10;
const FPS = 25;

const meanDiff = (a, b) => {
  let sum = 0;
  for (let i = 0; i < a.length; i += 1) sum += Math.abs(a[i] - b[i]);
  return sum / a.length;
};

// For each caption, the video time (ms) its strip first matches the reference
// strip, searching from just before its logged time; null where nothing matches
// well. frames: one Buffer per video frame; refs: one Buffer (or null) per caption.
export function matchOnsets(frames, refs, loggedMs, { fps = FPS, maxDiff = 10, slack = 4, windowMs = 8000 } = {}) {
  let from = 0;
  return refs.map((ref, k) => {
    if (!ref) return null;
    const lo = Math.max(from, Math.floor(((loggedMs[k] - 500) / 1000) * fps));
    const hi = Math.min(frames.length, Math.ceil(((loggedMs[k] + windowMs) / 1000) * fps));
    const diffs = [];
    for (let i = lo; i < hi; i += 1) diffs.push([meanDiff(frames[i], ref), i]);
    if (!diffs.length) return null;
    const best = Math.min(...diffs.map(([d]) => d));
    if (best > maxDiff) return null;
    const [, first] = diffs.find(([d]) => d <= best + slack);
    from = first + 1;
    return Math.round((first / fps) * 1000);
  });
}

// Logged times moved to where each caption shows in the video.
export function alignTimeline(timeline, onsets, fallbackMs = DEFAULT_OFFSET_MS) {
  let lag = fallbackMs;
  return timeline.map((c, k) => {
    if (onsets[k] != null) lag = onsets[k] - c.startMs;
    return { ...c, startMs: Math.max(0, c.startMs + lag), endMs: Math.max(0, c.endMs + lag), matched: onsets[k] != null };
  });
}

function grey(file, extra = []) {
  const r = spawnSync('ffmpeg', ['-v', 'error', '-i', file, ...extra, '-vf', `${CROP},scale=${STRIP_W}:${STRIP_H},format=gray`,
    '-f', 'rawvideo', '-'], { maxBuffer: 1 << 30 });
  if (r.status !== 0) throw new Error(`ffmpeg could not read ${path.basename(file)}`);
  return r.stdout;
}

function findOnsets(dir, video, timeline) {
  const shots = readdirSync(dir).filter((f) => /^\d{2}.*\.png$/.test(f));
  const refs = timeline.map((c) => {
    const shot = shots.find((f) => Number(f.slice(0, 2)) === c.index);
    return shot ? grey(path.join(dir, shot)) : null;
  });
  const raw = grey(video, ['-r', String(FPS)]);
  const size = STRIP_W * STRIP_H;
  const frames = [];
  for (let i = 0; i + size <= raw.length; i += size) frames.push(raw.subarray(i, i + size));
  return matchOnsets(frames, refs, timeline.map((c) => c.startMs));
}

export function mixArgs({ video, clips, offsetMs = 0, output }) {
  const args = ['-y', '-loglevel', 'error', '-i', video];
  clips.forEach((c) => args.push('-i', c.file));
  const parts = clips.map((c, i) => {
    const at = Math.max(0, Math.round(c.startMs + offsetMs));
    return `[${i + 1}:a]aresample=48000,aformat=channel_layouts=mono,adelay=${at}:all=1[v${i}]`;
  });
  const mixed = clips.length === 1
    ? `[v0]anull[mix]`
    : `${clips.map((_, i) => `[v${i}]`).join('')}amix=inputs=${clips.length}:normalize=0:dropout_transition=0[mix]`;
  // Spoken-word loudness for web video, then pad with silence to the video's end.
  const filter = [...parts, mixed, '[mix]loudnorm=I=-16:TP=-1.5:LRA=11,apad[a]'].join(';');
  args.push('-filter_complex', filter, '-map', '0:v', '-map', '[a]', '-shortest',
    '-c:v', 'libx264', '-preset', 'medium', '-crf', '22', '-pix_fmt', 'yuv420p',
    '-c:a', 'aac', '-b:a', '128k', '-ac', '1', '-movflags', '+faststart', output);
  return args;
}

function main() {
  const dir = path.resolve(process.argv[2] || 'out');
  let name = process.argv[3];
  if (!name) {
    const webm = readdirSync(dir).find((f) => f.endsWith('.webm'));
    if (!webm) throw new Error(`No .webm in ${dir}`);
    name = webm.replace(/\.webm$/, '');
  }
  const video = path.join(dir, `${name}.webm`);
  const timelineFile = path.join(dir, `${name}.timeline.json`);
  if (!existsSync(video) || !existsSync(timelineFile)) throw new Error(`Need ${name}.webm and ${name}.timeline.json in ${dir}`);
  const timeline = JSON.parse(readFileSync(timelineFile, 'utf8'));
  const clips = timeline.filter((c) => c.audio).map((c) => ({ ...c, file: path.join(dir, c.audio) }));
  if (!clips.length) throw new Error('The take has no voice clips; record it with VOICE=google-tts or VOICE=recorded');
  const silent = timeline.filter((c) => !c.audio).map((c) => c.index);
  if (silent.length) console.log(`No clip for caption(s) ${silent.join(', ')}; those stay silent.`);

  let placed;
  if (process.env.NARRATION_OFFSET_MS) {
    placed = shiftTimeline(timeline, Number(process.env.NARRATION_OFFSET_MS));
    console.log(`Voice placed at a fixed ${process.env.NARRATION_OFFSET_MS} ms after each logged caption time.`);
  } else {
    placed = alignTimeline(timeline, findOnsets(dir, video, timeline));
    const missed = placed.filter((c) => !c.matched).map((c) => c.index);
    const lags = placed.filter((c) => c.matched).map((c, i) => c.startMs - timeline.find((t) => t.index === c.index).startMs);
    console.log(`Voice placed on ${placed.length - missed.length} of ${placed.length} captions as seen in the video`
      + (lags.length ? ` (video ${Math.min(...lags)} to ${Math.max(...lags)} ms behind the log)` : '')
      + (missed.length ? `; caption(s) ${missed.join(', ')} placed from the one before.` : '.'));
  }
  const byIndex = new Map(placed.map((c) => [c.index, c]));
  const placedClips = clips.map((c) => ({ ...c, startMs: byIndex.get(c.index).startMs }));
  const output = path.join(dir, `${name}-narrated.mp4`);
  const r = spawnSync('ffmpeg', mixArgs({ video, clips: placedClips, output }), { stdio: 'inherit' });
  if (r.status !== 0) throw new Error(`ffmpeg failed (exit ${r.status})`);
  // The caption tracks move with the voice, so a player's captions match the burned-in ones.
  const { srt, vtt } = captionTracks(placed);
  writeFileSync(path.join(dir, `${name}.srt`), srt);
  writeFileSync(path.join(dir, `${name}.vtt`), vtt);
  const probe = spawnSync('ffprobe', ['-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', output], { encoding: 'utf8' });
  const seconds = Number.parseFloat(probe.stdout);
  console.log(`Wrote ${path.basename(output)}: ${clips.length} spoken lines, ${seconds.toFixed(1)} s`);
}

if (import.meta.url === `file://${process.argv[1]}`) {
  try { main(); } catch (err) { console.error(err.message); process.exit(1); }
}
