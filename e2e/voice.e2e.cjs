/*
 * Browser end-to-end tests for the voice pipeline.
 *
 * A real Chromium plays Piper-rendered speech into getUserMedia (fake capture
 * device), so the full chain runs for real: AudioWorklet capture -> WebSocket
 * -> Silero VAD -> faster-whisper -> chat -> Piper -> Web Audio playback.
 * Only the LLM is scripted (e2e/server.py).
 *
 *   node e2e/voice.e2e.cjs            (needs: models downloaded, UI built, playwright)
 */
const { spawn } = require("child_process");
const path = require("path");
const fs = require("fs");
const os = require("os");
const { chromium } = require("playwright");

const ROOT = path.resolve(__dirname, "..");
const PY = process.platform === "win32" ? path.join(ROOT, ".venv", "Scripts", "python.exe") : path.join(ROOT, ".venv", "bin", "python");
const PORT = 8799;
const URL = `http://127.0.0.1:${PORT}/`;
const CACHE = path.join(__dirname, ".cache");
const DB = path.join(fs.mkdtempSync(path.join(os.tmpdir(), "jarvis-e2e-")), "e2e.db");
const SHOTS = process.env.E2E_SHOTS || path.join(CACHE, "shots");

let server = null;

function startServer() {
  server = spawn(PY, [path.join(__dirname, "server.py"), "--port", String(PORT), "--db", DB], {
    cwd: path.join(ROOT, "backend"),
    stdio: ["ignore", "inherit", "inherit"],
  });
  return waitFor(async () => (await fetch(URL + "api/health").catch(() => null))?.ok, 20000, "server start");
}

async function stopServer() {
  if (!server) return;
  const s = server;
  server = null;
  s.kill("SIGTERM");
  await new Promise((r) => s.once("exit", r));
}

async function waitFor(fn, timeout, what) {
  const end = Date.now() + timeout;
  while (Date.now() < end) {
    if (await fn()) return;
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`timed out waiting for ${what}`);
}

async function launch({ wav, grantMic = true }) {
  const args = ["--use-fake-device-for-media-stream", "--autoplay-policy=no-user-gesture-required"];
  if (grantMic) args.push("--use-fake-ui-for-media-stream");
  if (wav) args.push(`--use-file-for-fake-audio-capture=${path.join(CACHE, wav)}`);
  const browser = await chromium.launch({ args });
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  if (grantMic) await context.grantPermissions(["microphone"], { origin: URL.slice(0, -1) });
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => m.type() === "error" && !/Failed to load resource/.test(m.text()) && errors.push(m.text()));
  await page.goto(URL);
  await page.waitForSelector(".link--online", { timeout: 15000 });
  return { browser, page, errors };
}

async function activity() {
  return (await (await fetch(URL + "api/activity?limit=200")).json()).map((a) => `${a.action}|${a.detail}`);
}

const results = [];
async function scenario(name, fn) {
  const t0 = Date.now();
  try {
    await fn();
    results.push([name, "PASS", Date.now() - t0]);
    console.log(`PASS  ${name} (${((Date.now() - t0) / 1000).toFixed(1)}s)`);
  } catch (err) {
    results.push([name, "FAIL", Date.now() - t0, err.message]);
    console.log(`FAIL  ${name}: ${err.message}`);
  }
}

(async () => {
  if (!fs.existsSync(path.join(CACHE, "question.wav"))) {
    await new Promise((res, rej) =>
      spawn(PY, [path.join(__dirname, "server.py"), "--db", DB, "--make-audio", CACHE], { cwd: path.join(ROOT, "backend"), stdio: "inherit" })
        .on("exit", (c) => (c === 0 ? res() : rej(new Error("audio render failed")))),
    );
  }
  fs.mkdirSync(SHOTS, { recursive: true });
  await startServer();

  await scenario("microphone is off on load and never auto-enabled", async () => {
    const { browser, page } = await launch({ wav: "question.wav" });
    await page.waitForTimeout(1500);
    const chip = await page.textContent(".mic-chip");
    if (!/mic off/i.test(chip)) throw new Error(`chip says ${chip}`);
    const tracks = await page.evaluate(() => document.querySelectorAll("audio").length);
    if ((await activity()).some((a) => a.startsWith("microphone on"))) throw new Error("mic was turned on");
    void tracks;
    await browser.close();
  });

  await scenario("spoken question -> live transcript -> answer -> spoken reply", async () => {
    const { browser, page, errors } = await launch({ wav: "question.wav" });
    // Watch for the transient states from the start (they last only a second or two).
    let sawPartial = false;
    let sawHearing = false;
    page.waitForSelector(".msg--partial", { timeout: 20000 }).then(() => (sawPartial = true)).catch(() => {});
    page.waitForSelector(".core--hearing", { timeout: 20000 }).then(async () => {
      sawHearing = true;
      await page.screenshot({ path: path.join(SHOTS, "hearing.png") }).catch(() => {});
    }).catch(() => {});
    await page.click("button.mic");
    await page.waitForSelector(".mic-chip--live", { timeout: 5000 });
    await page.waitForSelector(".mic-status--listening", { timeout: 15000 });
    const userMsg = await page.waitForSelector(".msg--user:not(.msg--partial) .msg__body", { timeout: 15000 });
    const said = (await userMsg.textContent()).toLowerCase();
    if (!said.includes("capital of france")) throw new Error(`transcribed: ${said}`);
    await page.waitForSelector(".msg--assistant:not(.msg--live) >> text=Paris", { timeout: 15000 });
    await page.waitForSelector(".mic-status--speaking", { timeout: 10000 });
    await page.screenshot({ path: path.join(SHOTS, "speaking.png") });
    await page.waitForSelector(".mic-status--speaking", { state: "detached", timeout: 15000 });
    if (!sawPartial) throw new Error("no live (partial) transcription was shown");
    if (!sawHearing) throw new Error("the HUD never showed the hearing state");
    await page.click("button.mic");
    await page.waitForSelector(".mic-chip:not(.mic-chip--live)", { timeout: 5000 });
    const acts = await activity();
    if (!acts.some((a) => a.startsWith("microphone on")) || !acts.some((a) => a === "microphone off|turned off by user"))
      throw new Error("microphone on/off not logged");
    if (errors.length) throw new Error("page errors: " + errors.join("; "));
    await browser.close();
  });

  await scenario("barge-in: speaking over JARVIS stops it and answers the new request", async () => {
    const { browser, page, errors } = await launch({ wav: "barge_in.wav" });
    await page.click("button.mic");
    await page.waitForSelector(".msg--user:not(.msg--partial) >> text=/history/i", { timeout: 20000 });
    await page.waitForSelector(".mic-status--speaking", { timeout: 15000 });
    // The second utterance arrives while JARVIS is still mid-answer.
    await page.waitForSelector(".core--hearing", { timeout: 20000 });
    const speakingDuringHearing = await page.$(".mic-status--speaking");
    if (speakingDuringHearing) throw new Error("playback did not stop when the user spoke");
    await page.waitForSelector(".msg--user:not(.msg--partial) >> text=/joke/i", { timeout: 15000 });
    await page.waitForSelector(".msg--assistant:not(.msg--live) >> text=/recharge/i", { timeout: 15000 });
    await page.screenshot({ path: path.join(SHOTS, "barge-in.png") });
    const acts = await activity();
    if (!acts.some((a) => a.startsWith("barge-in"))) throw new Error("barge-in not logged");
    if (errors.length) throw new Error("page errors: " + errors.join("; "));
    await browser.close();
  });

  await scenario("microphone failures (no permission, denied, missing, busy) show clear errors", async () => {
    const micOnBefore = (await activity()).filter((a) => a.startsWith("microphone on")).length;
    // 1) Real browser refusal: no permission granted at all.
    const { browser, page } = await launch({ wav: null, grantMic: false });
    await page.click("button.mic");
    let text = await (await page.waitForSelector(".voice-error", { timeout: 10000 })).textContent();
    if (!/permission|blocked/i.test(text)) throw new Error(`unexpected message: ${text}`);
    if (!/mic off/i.test(await page.textContent(".mic-chip"))) throw new Error("mic should be off after a failure");
    // 2) Each getUserMedia failure the browser can report.
    for (const [name, expect] of [["NotAllowedError", /blocked/i], ["NotFoundError", /no microphone/i], ["NotReadableError", /in use/i]]) {
      await page.evaluate((n) => {
        navigator.mediaDevices.getUserMedia = () => Promise.reject(new DOMException("test", n));
      }, name);
      await page.click("button.mic");
      await page.waitForFunction((re) => new RegExp(re, "i").test(document.querySelector(".voice-error")?.textContent ?? ""), expect.source, { timeout: 5000 });
    }
    const micOnAfter = (await activity()).filter((a) => a.startsWith("microphone on")).length;
    if (micOnAfter !== micOnBefore) throw new Error("backend was told the mic was on");
    await browser.close();
  });

  await scenario("voice settings persist across reloads", async () => {
    const { browser, page } = await launch({ wav: null });
    await page.click("button[aria-label=\"Voice settings\"]");
    await page.selectOption("#vs-voice", "en_US-ryan-high");
    await page.locator("#vs-speed").fill("1.35");
    await page.locator("#vs-volume").fill("0.55");
    await page.check("text=Also speak replies to typed messages");
    await page.screenshot({ path: path.join(SHOTS, "settings.png") });
    await page.waitForTimeout(800); // debounce + save
    await page.reload();
    await page.waitForSelector(".link--online");
    await page.click("button[aria-label=\"Voice settings\"]");
    await page.waitForTimeout(300);
    const v = await page.evaluate(() => ({
      voice: document.querySelector("#vs-voice").value,
      speed: document.querySelector("#vs-speed").value,
      volume: document.querySelector("#vs-volume").value,
      typed: document.querySelectorAll(".checks input")[1].checked,
    }));
    if (v.voice !== "en_US-ryan-high" || v.speed !== "1.35" || v.volume !== "0.55" || !v.typed)
      throw new Error("not persisted: " + JSON.stringify(v));
    // Typed message is now spoken with the chosen voice
    await page.keyboard.press("Escape");
    await page.fill("textarea", "What is the capital of France?");
    await page.keyboard.press("Enter");
    await page.waitForSelector(".mic-status--speaking", { timeout: 15000 });
    await page.waitForSelector(".mic-status--speaking", { state: "detached", timeout: 15000 });
    // restore defaults for any later runs
    await fetch(URL + "api/voice/settings", { method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ voice: "en_GB-alan-medium", speed: 1, volume: 0.9, speak_typed: false }) });
    await browser.close();
  });

  await scenario("backend restart: mic pauses, then resumes listening", async () => {
    const { browser, page } = await launch({ wav: "question.wav" });
    await page.click("button.mic");
    await page.waitForSelector(".mic-status--listening", { timeout: 15000 });
    await stopServer();
    await page.waitForSelector(".mic-chip >> text=/paused/i", { timeout: 10000 });
    await page.waitForSelector(".mic-status--paused", { timeout: 5000 });
    await startServer();
    await page.waitForSelector(".mic-status--listening", { timeout: 20000 });
    const chip = await page.textContent(".mic-chip");
    if (!/mic live/i.test(chip)) throw new Error(`chip says ${chip}`);
    await browser.close();
  });

  await stopServer();
  const failed = results.filter((r) => r[1] === "FAIL");
  console.log(`\n${results.length - failed.length}/${results.length} voice E2E scenarios passed`);
  process.exit(failed.length ? 1 : 0);
})().catch(async (e) => {
  console.error(e);
  await stopServer();
  process.exit(1);
});
