/*
 * Browser end-to-end tests for the voice pipeline.
 *
 * A real Chromium plays Piper-rendered speech into getUserMedia (fake capture
 * device), so the full chain runs for real: AudioWorklet capture -> WebSocket
 * -> Silero VAD -> faster-whisper -> chat -> Piper -> Web Audio playback.
 * Only the LLM is scripted (e2e/server.py). Phase 2 scenarios use the
 * mic-button activation; Phase 3 scenarios cover the "Hey JARVIS" wake word.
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

async function launch({ wav, grantMic = true, autoplay = true }) {
  const args = ["--use-fake-device-for-media-stream"];
  if (autoplay) args.push("--autoplay-policy=no-user-gesture-required");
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

async function setPrefs(prefs) {
  const r = await fetch(URL + "api/voice/settings", {
    method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(prefs),
  });
  if (!r.ok) throw new Error(`settings PUT failed: ${r.status}`);
}

async function userMessages(page) {
  return page.$$eval(".msg--user:not(.msg--partial) .msg__body", (els) => els.map((e) => e.textContent.trim()));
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
  const clips = ["question.wav", "barge_in.wav", "wake.wav", "nearmiss.wav", "late_question.wav"];
  if (!clips.every((c) => fs.existsSync(path.join(CACHE, c)))) {
    await new Promise((res, rej) =>
      spawn(PY, [path.join(__dirname, "server.py"), "--db", DB, "--make-audio", CACHE], { cwd: path.join(ROOT, "backend"), stdio: "inherit" })
        .on("exit", (c) => (c === 0 ? res() : rej(new Error("audio render failed")))),
    );
  }
  fs.mkdirSync(SHOTS, { recursive: true });
  await startServer();
  await setPrefs({ activation: "manual" });   // Phase 2 scenarios: mic button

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
      typed: [...document.querySelectorAll(".checks label")]
        .find((l) => /typed messages/.test(l.textContent)).querySelector("input").checked,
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

  // ---- Phase 3: wake word ------------------------------------------------

  await scenario("wake word: ignores talk without it, answers after 'Hey JARVIS'", async () => {
    await setPrefs({ activation: "wake_word", followup_s: 0 });
    const { browser, page, errors } = await launch({ wav: "wake.wav" });
    let sawArmed = false;
    page.waitForSelector(".core--armed", { timeout: 8000 }).then(async () => {
      sawArmed = true;
      await page.screenshot({ path: path.join(SHOTS, "armed.png") }).catch(() => {});
    }).catch(() => {});
    await page.click("button.mic");
    await page.waitForSelector(".mic-chip--live", { timeout: 5000 });
    await page.waitForSelector(".mic-status--armed", { timeout: 15000 });
    const label = await page.textContent(".core__label");
    if (!/hey jarvis/i.test(label)) throw new Error(`core label: ${label}`);
    // "Tell me the history of the archives." (no wake word) plays at 4 s: nothing may happen.
    await page.waitForTimeout(6500);
    if ((await userMessages(page)).length) throw new Error("speech without the wake word became a request");
    // "Hey Jarvis, what is the capital of France?" at ~10 s.
    const msg = await page.waitForSelector(".msg--user:not(.msg--partial) .msg__body", { timeout: 20000 });
    const said = (await msg.textContent()).trim();
    if (!/^what is the capital of france/i.test(said)) throw new Error(`request was: ${said}`);
    await page.waitForSelector(".msg--assistant:not(.msg--live) >> text=Paris", { timeout: 15000 });
    await page.waitForSelector(".mic-status--speaking", { timeout: 10000 });
    await page.waitForSelector(".mic-status--speaking", { state: "detached", timeout: 15000 });
    await page.waitForSelector(".mic-status--armed", { timeout: 10000 });   // back to waiting
    const users = await userMessages(page);
    if (users.length !== 1) throw new Error(`requests: ${JSON.stringify(users)}`);
    if (!sawArmed) throw new Error("the HUD never showed the armed state");
    const acts = await activity();
    if (!acts.some((a) => /^wake word\|'Hey JARVIS' heard/.test(a))) throw new Error("wake not logged");
    if (!acts.some((a) => /^microphone on\|waiting for 'Hey JARVIS'/.test(a))) throw new Error("mic-on detail missing");
    if (errors.length) throw new Error("page errors: " + errors.join("; "));
    await page.click("button.mic");
    await browser.close();
  });

  await scenario("wake word: a near-miss ('Hey Travis') never reaches the assistant", async () => {
    await setPrefs({ activation: "wake_word" });
    const { browser, page, errors } = await launch({ wav: "nearmiss.wav" });
    await page.click("button.mic");
    await page.waitForSelector(".mic-status--armed", { timeout: 15000 });
    await page.waitForTimeout(13000);
    const users = await userMessages(page);
    if (users.length) throw new Error(`near-miss became a request: ${JSON.stringify(users)}`);
    if (errors.length) throw new Error("page errors: " + errors.join("; "));
    await page.click("button.mic");
    await browser.close();
  });

  await scenario("wake word: 'Talk now' takes a request without the phrase", async () => {
    await setPrefs({ activation: "wake_word" });
    const { browser, page } = await launch({ wav: "late_question.wav" });
    await page.click("button.mic");
    await page.waitForSelector(".mic-status--armed", { timeout: 15000 });
    await page.waitForTimeout(3000);
    await page.click("text=Talk now");                       // question plays at 9 s
    await page.waitForSelector(".msg--user:not(.msg--partial) >> text=/capital of france/i", { timeout: 20000 });
    const acts = await activity();
    if (!acts.includes("wake word|listening on request")) throw new Error("manual wake not logged");
    await page.click("button.mic");
    await browser.close();
  });

  await scenario("disabling the wake word returns to the mic button at once", async () => {
    await setPrefs({ activation: "wake_word" });
    const { browser, page } = await launch({ wav: "late_question.wav" });
    await page.click("button.mic");
    await page.waitForSelector(".mic-status--armed", { timeout: 15000 });
    await page.click("button[aria-label=\"Voice settings\"]");
    await page.waitForSelector("#vs-sens");
    await page.waitForTimeout(500);                 // let the dialog finish fading in
    await page.screenshot({ path: path.join(SHOTS, "wake-settings.png") });
    await page.check("text=Mic button: everything said");
    await page.keyboard.press("Escape");
    // The session restarts in manual mode while the mic stays open.
    await page.waitForSelector(".core--listening", { timeout: 10000 });
    if (await page.$(".mic-status--armed")) throw new Error("still waiting for the wake word");
    await page.waitForSelector(".msg--user:not(.msg--partial) >> text=/capital of france/i", { timeout: 20000 });
    const acts = await activity();
    if (!acts.some((a) => /voice settings updated\|.*wake word off/.test(a))) throw new Error("change not logged");
    await page.click("button.mic");
    await browser.close();
  });

  await scenario("opt-in: listen for the wake word when JARVIS opens (needs a click to start audio)", async () => {
    await setPrefs({ activation: "wake_word", wake_autostart: true });
    const before = (await activity()).filter((a) => a.startsWith("microphone on")).length;
    // A normal browser autoplay policy: audio may not run until the user interacts.
    const { browser, page } = await launch({ wav: "question.wav", autoplay: false });
    await page.waitForSelector(".mic-chip--live", { timeout: 10000 });   // the mic is visibly open
    const gate = await page.$(".voice-notice >> text=/click anywhere/i");
    if (gate) {
      await page.mouse.click(5, 5);
      await page.waitForSelector(".voice-notice >> text=/click anywhere/i", { state: "detached", timeout: 5000 });
    }
    await page.waitForSelector(".mic-status--armed", { timeout: 15000 });
    const after = (await activity()).filter((a) => a.startsWith("microphone on")).length;
    if (after !== before + 1) throw new Error("automatic mic start was not logged");
    await setPrefs({ wake_autostart: false });
    await page.reload();
    await page.waitForSelector(".link--online");
    await page.waitForTimeout(1500);
    if (!/mic off/i.test(await page.textContent(".mic-chip"))) throw new Error("mic opened without the opt-in");
    await browser.close();
  });

  await scenario("diagnostics: live wake score, counts, latency and speaker test", async () => {
    await setPrefs({ activation: "wake_word", followup_s: 0, wake_autostart: false });
    const { browser, page, errors } = await launch({ wav: "wake.wav" });
    await page.click("button.mic");
    await page.waitForSelector(".mic-status--armed", { timeout: 15000 });
    await page.click("button[aria-label=\"Voice diagnostics\"]");
    await page.waitForSelector(".score-meter", { timeout: 5000 });
    // "Hey Jarvis, what is the capital of France?" plays at ~10 s.
    await waitFor(async () => (await page.textContent("[data-testid=diag-confirmed]")).trim() === "1", 25000, "a confirmed wake");
    await page.waitForSelector(".diag-checks li.ok", { timeout: 5000 });
    await waitFor(async () => /\d/.test(await page.textContent("[data-testid=diag-total]")), 30000, "latency figures");
    const stt = await page.textContent("[data-testid=diag-stt]");
    if (!/\(.* audio\)/.test(stt)) throw new Error(`stt latency: ${stt}`);
    await page.waitForSelector(".mic-status--armed", { timeout: 20000 });
    await page.waitForTimeout(500);
    await page.screenshot({ path: path.join(SHOTS, "diagnostics.png") });
    await page.click("text=Speaker test");
    await page.waitForSelector(".mic-status--speaking", { timeout: 10000 });
    await page.waitForSelector(".mic-status--speaking", { state: "detached", timeout: 30000 });
    await page.waitForTimeout(1500);
    const during = (await page.textContent("[data-testid=diag-during-playback]")).trim();
    if (during !== "0") throw new Error(`woke during the speaker test: ${during}`);
    if ((await userMessages(page)).length !== 1) throw new Error("the speaker test became a request");
    const acts = await activity();
    // The text heard while checking the wake word is shown in the panel only.
    if (acts.some((a) => a.startsWith("wake word") && /capital|france/i.test(a))) throw new Error("heard text logged");
    if (errors.length) throw new Error("page errors: " + errors.join("; "));
    await page.keyboard.press("Escape");
    await page.click("button.mic");
    await browser.close();
  });

  await scenario("opt-in auto-start in the JARVIS window (run.ps1 -Open): listening without a click", async () => {
    await setPrefs({ activation: "wake_word", wake_autostart: true });
    // The app window is started with the same autoplay flag as jarvis/launcher.py.
    const { browser, page } = await launch({ wav: "question.wav", autoplay: true });
    await page.waitForSelector(".mic-status--armed", { timeout: 15000 });
    if (await page.$(".voice-notice >> text=/click anywhere/i")) throw new Error("still asked for a click");
    await setPrefs({ wake_autostart: false });
    await browser.close();
  });

  await setPrefs({ activation: "wake_word", followup_s: 6, wake_autostart: false });
  await stopServer();
  const failed = results.filter((r) => r[1] === "FAIL");
  console.log(`\n${results.length - failed.length}/${results.length} voice E2E scenarios passed`);
  process.exit(failed.length ? 1 : 0);
})().catch(async (e) => {
  console.error(e);
  await stopServer();
  process.exit(1);
});
