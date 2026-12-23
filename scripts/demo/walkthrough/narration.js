// Voice-over and caption tracks for the walkthrough recorder (record.js).
//
// Every caption the recorder puts on screen is also the narration line, so
// what a viewer hears and what they read are the same words. A caption may
// carry a `say` text where the screen wording reads badly aloud (a statute
// citation, a procedure code); SPOKEN below fixes the common cases for all.
//
// VOICE picks where each line's audio comes from:
//   none          no audio (default). Captions are still burned in, and the
//                 run writes .srt/.vtt tracks and a .lines.txt script.
//   google-tts    Google Cloud Text-to-Speech, a stock voice (VOICE_NAME,
//                 default en-US-Neural2-J). Uses the gcloud sign-in the
//                 workflow already has; the project needs the
//                 Text-to-Speech API turned on. No other key.
//   recorded      one audio file per caption, read by a person: 01.m4a,
//                 02.m4a, ... (any format ffprobe knows) in VOICE_DIR. Read
//                 them from the .lines.txt of an earlier silent take.
//
// The recorder holds each caption until its line has been spoken, and writes
// <name>.timeline.json; narrate.mjs lays the clips on the video at those times.

import { spawnSync } from 'node:child_process';
import { readdirSync, existsSync } from 'node:fs';
import { writeFile } from 'node:fs/promises';
import path from 'node:path';

// Screen wording -> how a narrator says it. Whole words only, and never
// part of an amount ($1,275.00 stays as it is).
const SPOKEN = [
  [/CMS-0057-F/g, 'CMS zero zero five seven F'],
  [/(?<![\w$.,])97110\b/g, 'nine seven one one zero'],
  [/\bX12 275s?\b/g, 'X12 two seventy-five'],
  [/(?<![\w$.,])275s\b/g, 'two seventy-fives'],
  [/(?<![\w$.,])275\b/g, 'two seventy-five'],
  [/\bEOBs\b/g, 'E O Bs'],
  // Mark's choice (Dec 23 2026): the narrator says the full name; captions keep CHO.
  [/\bCHO\b/g, 'Cloud Health Office'],
  [/\bCRD\b/g, 'C R D'],
  [/\bDTR\b/g, 'D T R'],
  [/\bPAS\b/g, 'P A S'],
  [/\bNCCI\b/g, 'N C C I'],
  [/\bCSV\b/g, 'C S V'],
  [/\bUM\b/g, 'U M'],
  [/\bQNXT\b/g, 'Q N X T'],
];

export function spokenText(text) {
  return SPOKEN.reduce((s, [from, to]) => s.replace(from, to), String(text));
}

// Duration of a 16-bit PCM WAV (what Google returns for LINEAR16).
export function wavDurationMs(buf) {
  if (buf.toString('ascii', 0, 4) !== 'RIFF' || buf.toString('ascii', 8, 12) !== 'WAVE') return null;
  let offset = 12;
  let byteRate = 0;
  while (offset + 8 <= buf.length) {
    const id = buf.toString('ascii', offset, offset + 4);
    const size = buf.readUInt32LE(offset + 4);
    if (id === 'fmt ') byteRate = buf.readUInt32LE(offset + 16);
    if (id === 'data' && byteRate) return Math.round(((Math.min(size, buf.length - offset - 8)) / byteRate) * 1000);
    offset += 8 + size + (size % 2);
  }
  return null;
}

function probeDurationMs(file) {
  const r = spawnSync('ffprobe', ['-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', file], { encoding: 'utf8' });
  const seconds = Number.parseFloat(r.stdout);
  if (r.status !== 0 || !Number.isFinite(seconds)) throw new Error(`could not read the length of ${path.basename(file)} (is ffprobe installed?)`);
  return Math.round(seconds * 1000);
}

const clipName = (index) => String(index).padStart(2, '0');

function googleVoice(outDir) {
  const voiceName = process.env.VOICE_NAME || 'en-US-Neural2-J';
  const languageCode = voiceName.split('-').slice(0, 2).join('-');
  // Bills the call to this project; left out, Google bills the signed-in account's own project.
  const project = process.env.GOOGLE_TTS_QUOTA_PROJECT || '';
  let token = process.env.GOOGLE_TTS_TOKEN || '';
  const getToken = () => {
    if (token) return token;
    const r = spawnSync('gcloud', ['auth', 'print-access-token'], { encoding: 'utf8' });
    if (r.status !== 0 || !r.stdout.trim()) throw new Error('VOICE=google-tts needs a gcloud sign-in (gcloud auth print-access-token failed)');
    token = r.stdout.trim();
    return token;
  };
  return {
    kind: 'google-tts',
    describe: `Google Cloud Text-to-Speech, voice ${voiceName}`,
    async clipFor(index, text) {
      const headers = { Authorization: `Bearer ${getToken()}`, 'Content-Type': 'application/json; charset=utf-8' };
      if (project) headers['x-goog-user-project'] = project;
      const res = await fetch('https://texttospeech.googleapis.com/v1/text:synthesize', {
        method: 'POST',
        headers,
        body: JSON.stringify({
          input: { text: spokenText(text) },
          voice: { languageCode, name: voiceName },
          audioConfig: { audioEncoding: 'LINEAR16', sampleRateHertz: 24000, speakingRate: Number(process.env.VOICE_RATE || 1) },
        }),
      });
      if (!res.ok) {
        const detail = (await res.text()).slice(0, 300).replace(/\s+/g, ' ');
        throw new Error(`Text-to-Speech answered HTTP ${res.status}: ${detail}`);
      }
      const { audioContent } = await res.json();
      const buf = Buffer.from(audioContent, 'base64');
      const file = path.join(outDir, 'voice', `${clipName(index)}.wav`);
      await writeFile(file, buf);
      return { file, ms: wavDurationMs(buf) ?? probeDurationMs(file) };
    },
  };
}

function recordedVoice(dir) {
  if (!dir || !existsSync(dir)) throw new Error(`VOICE=recorded needs VOICE_DIR, a folder of clips named 01.m4a, 02.m4a, ... (got "${dir || ''}")`);
  const files = readdirSync(dir);
  return {
    kind: 'recorded',
    describe: `recorded clips in ${dir}`,
    async clipFor(index) {
      const name = files.find((f) => f.replace(/\.[^.]+$/, '') === clipName(index));
      if (!name) return null; // a missing clip leaves that caption silent
      const file = path.resolve(dir, name);
      return { file, ms: probeDurationMs(file) };
    },
  };
}

export function createVoice(outDir) {
  const kind = (process.env.VOICE || 'none').toLowerCase();
  if (kind === 'none' || kind === '') return { kind: 'none', describe: 'no voice', clipFor: async () => null };
  if (kind === 'google-tts') return googleVoice(outDir);
  if (kind === 'recorded') return recordedVoice(process.env.VOICE_DIR);
  throw new Error(`Unknown VOICE "${kind}". Use none, google-tts or recorded.`);
}

// How long a caption stays up: its line plus a breath, never shorter than a
// viewer with the sound off needs to read it. Without a voice, the fixed pause.
export function holdMs(clipMs, pauseMs, minWithVoiceMs = 4500) {
  if (clipMs == null) return pauseMs;
  return Math.max(clipMs + 900, minWithVoiceMs);
}

const stamp = (ms, sep) => {
  const t = Math.max(0, Math.round(ms));
  const h = Math.floor(t / 3600000);
  const m = Math.floor((t % 3600000) / 60000);
  const s = Math.floor((t % 60000) / 1000);
  const f = t % 1000;
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}${sep}${String(f).padStart(3, '0')}`;
};

// Caption tracks from the timeline: SRT for LinkedIn or YouTube uploads, WebVTT
// for a <track> on the site, and the plain script (the lines to read aloud).
export function captionTracks(timeline) {
  // A cue ends when its line has been spoken (or the next one starts), not at the
  // next caption: between steps the page changes and the burned-in caption is gone.
  const cues = timeline.map((c, i) => ({ ...c, end: timeline[i + 1] ? Math.min(timeline[i + 1].startMs, c.endMs) : c.endMs }));
  const srt = cues.map((c, i) => `${i + 1}\n${stamp(c.startMs, ',')} --> ${stamp(c.end, ',')}\n${c.text}\n`).join('\n');
  const vtt = `WEBVTT\n\n${cues.map((c, i) => `${i + 1}\n${stamp(c.startMs, '.')} --> ${stamp(c.end, '.')}\n${c.text}\n`).join('\n')}`;
  // A line with its own spoken wording shows both: read the "say" text aloud.
  const lines = cues.map((c) => `${clipName(c.index)}  ${c.text}${c.say ? `\n    say: ${c.say}` : ''}`).join('\n') + '\n';
  return { srt, vtt, lines };
}

export async function writeCaptionTracks(outDir, name, timeline) {
  const { srt, vtt, lines } = captionTracks(timeline);
  await writeFile(path.join(outDir, `${name}.srt`), srt);
  await writeFile(path.join(outDir, `${name}.vtt`), vtt);
  await writeFile(path.join(outDir, `${name}.lines.txt`), lines);
  await writeFile(path.join(outDir, `${name}.timeline.json`), JSON.stringify(timeline, null, 2));
}
