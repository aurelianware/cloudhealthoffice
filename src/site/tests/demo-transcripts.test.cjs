// Every narrated demo video's watch page carries its transcript, written from
// the video's own captions file, so the page says what the narrator says.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { execFileSync } = require("node:child_process");
const site = path.resolve(__dirname, "..");
const script = path.resolve(site, "../../scripts/demo/walkthrough/transcript-to-page.mjs");

test("each watch page's transcript matches its captions file", () => {
  execFileSync(process.execPath, [script, "--check"], { cwd: site, stdio: "pipe" });
});

test("a transcript sits after its video, never before it", () => {
  for (const vtt of fs.readdirSync(path.join(site, "media/demo")).filter((f) => f.endsWith(".vtt"))) {
    const name = vtt.replace(/\.vtt$/, "");
    const page = fs.readdirSync(site).filter((f) => f.endsWith(".html"))
      .map((f) => fs.readFileSync(path.join(site, f), "utf8"))
      .find((h) => h.includes(`<!-- transcript:${name} start`));
    if (!page) continue; // a video with no watch page of its own
    const video = page.indexOf(`<source src="/media/demo/${name}.mp4"`);
    assert(video >= 0, `${name}: the transcript's page has no video`);
    assert(video < page.indexOf(`<!-- transcript:${name} start`), `${name}: transcript comes before the video`);
  }
});
