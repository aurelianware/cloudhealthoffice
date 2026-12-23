// Lays a walkthrough's voice clips onto its video, at the times the recorder
// put each caption on screen, and writes <name>-narrated.mp4 (H.264 + AAC).
// The captions are already burned into the picture; the .srt and .vtt beside
// it carry the same words for players and uploads that want a caption track.
//
//   node narrate.mjs [out-dir] [name]
//
// Needs <name>.webm and <name>.timeline.json from a take recorded with
// VOICE=google-tts or VOICE=recorded (see narration.js), and ffmpeg.
// NARRATION_OFFSET_MS shifts every clip (negative = earlier) if the voice
// leads or trails the captions on a given machine.

import { spawnSync } from 'node:child_process';
import { existsSync, readFileSync, readdirSync } from 'node:fs';
import path from 'node:path';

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

  const output = path.join(dir, `${name}-narrated.mp4`);
  const r = spawnSync('ffmpeg', mixArgs({ video, clips, offsetMs: Number(process.env.NARRATION_OFFSET_MS || 0), output }), { stdio: 'inherit' });
  if (r.status !== 0) throw new Error(`ffmpeg failed (exit ${r.status})`);
  const probe = spawnSync('ffprobe', ['-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', output], { encoding: 'utf8' });
  const seconds = Number.parseFloat(probe.stdout);
  const lastEnd = Math.max(...timeline.map((c) => c.endMs)) / 1000;
  console.log(`Wrote ${path.basename(output)}: ${clips.length} spoken lines, ${seconds.toFixed(1)} s`);
  if (Number.isFinite(seconds) && Math.abs(seconds - lastEnd) > 3) {
    console.log(`Note: the video runs ${seconds.toFixed(1)} s but the captions end at ${lastEnd.toFixed(1)} s; check that the voice lines up.`);
  }
}

if (import.meta.url === `file://${process.argv[1]}`) {
  try { main(); } catch (err) { console.error(err.message); process.exit(1); }
}
