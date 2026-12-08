/*
 * Browser end-to-end tests for Phase 4 memory: a real Chromium against the
 * real backend (real Whisper / Piper / Silero for the spoken scenarios); only
 * the LLM is scripted (e2e/server.py), and it calls the memory tools the way a
 * real model would. The backend decides what each call may do.
 *
 *   node e2e/memory.e2e.cjs           (needs: models downloaded, UI built, playwright)
 */
const { spawn } = require("child_process");
const path = require("path");
const fs = require("fs");
const os = require("os");
const { chromium } = require("playwright");

const ROOT = path.resolve(__dirname, "..");
const PY = process.platform === "win32" ? path.join(ROOT, ".venv", "Scripts", "python.exe") : path.join(ROOT, ".venv", "bin", "python");
const PORT = 8798;
const URL = `http://127.0.0.1:${PORT}/`;
const CACHE = path.join(__dirname, ".cache");
const DB = path.join(fs.mkdtempSync(path.join(os.tmpdir(), "jarvis-mem-e2e-")), "e2e.db");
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

const openBrowsers = new Set();   // closed after every scenario, pass or fail: a fake mic loops its file

async function launch({ wav = "question.wav" } = {}) {
  const args = ["--use-fake-device-for-media-stream", "--autoplay-policy=no-user-gesture-required",
    "--use-fake-ui-for-media-stream", `--use-file-for-fake-audio-capture=${path.join(CACHE, wav)}`];
  const browser = await chromium.launch({ args });
  openBrowsers.add(browser);
  browser.on("disconnected", () => openBrowsers.delete(browser));
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, acceptDownloads: true });
  await context.grantPermissions(["microphone"], { origin: URL.slice(0, -1) });
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => m.type() === "error" && !/Failed to load resource/.test(m.text()) && errors.push(m.text()));
  await page.goto(URL);
  await page.waitForSelector(".link--online", { timeout: 15000 });
  return { browser, page, errors };
}

async function api(pathname, method = "GET", body) {
  const r = await fetch(URL + pathname, {
    method, headers: { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await r.json().catch(() => null);
  if (!r.ok) throw new Error(`${method} ${pathname}: ${r.status} ${JSON.stringify(data)}`);
  return data;
}

const memories = async (status) => (await api(`api/memory?limit=1000${status ? `&status=${status}` : ""}`)).items;
const activity = async () => (await api("api/activity?limit=1000")).map((a) => `${a.action}|${a.detail}`);

async function wipe() {
  const r = await api("api/memory/forget", "POST", { all: true });
  if (r.request) await api(`api/memory/forget/${r.request.request_id}/confirm`, "POST", { typed: "FORGET" });
}

async function addMemory(content, subject = "", extra = {}) {
  return api("api/memory", "POST", { content, subject, kind: "fact", ...extra });
}

async function typeChat(page, text) {
  const box = page.locator('textarea[aria-label="Message JARVIS"]');
  await box.fill(text);
  await box.press("Enter");
}

async function lastReplyDone(page, n) {
  await waitFor(async () => (await page.$$(".msg--assistant:not(.msg--live)")).length >= n, 15000, `${n} replies`);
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
  } finally {
    for (const b of [...openBrowsers]) await b.close().catch(() => {});
  }
}

// What Whisper heard, for a failure message.
const heard = async (page) => (await page.$$eval(".msg--user", (els) => els.map((e) => e.textContent.trim()))).join(" | ");

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

(async () => {
  const clips = ["question.wav", "mem_remember.wav", "mem_yes.wav", "mem_many_yes.wav", "mem_overlap.wav"];
  if (!clips.every((c) => fs.existsSync(path.join(CACHE, c)))) {
    await new Promise((res, rej) =>
      spawn(PY, [path.join(__dirname, "server.py"), "--db", DB, "--make-audio", CACHE], { cwd: path.join(ROOT, "backend"), stdio: "inherit" })
        .on("exit", (c) => (c === 0 ? res() : rej(new Error("audio render failed")))),
    );
  }
  fs.mkdirSync(SHOTS, { recursive: true });
  await startServer();
  await api("api/voice/settings", "PUT", { activation: "manual" });

  await scenario("first run: memory is off; the explanation card turns it on", async () => {
    const { browser, page, errors } = await launch();
    assert(/memory off/i.test(await page.textContent(".memory-chip")), "header chip should say Memory off");
    assert((await page.textContent('[data-module="memory"] .module__tag')).trim() === "OFF", "modules should say OFF");
    await page.waitForSelector(".mem-upgrade");
    await page.click(".mem-upgrade >> text=Learn more");
    await page.waitForSelector(".mem-intro");
    const intro = await page.textContent(".mem-intro");
    for (const s of ["this computer", "Used N memories", "Deleting always asks first", "credentials", "deletes nothing"]) {
      assert(intro.includes(s), `intro should mention "${s}"`);
    }
    await page.screenshot({ path: path.join(SHOTS, "memory-intro.png") });
    await page.click("text=Turn memory on");
    await page.waitForSelector(".memory-chip--on");
    await page.keyboard.press("Escape");
    await waitFor(async () => (await page.textContent('[data-module="memory"] .module__tag')).trim() === "ON · 0", 5000, "ON · 0");
    assert((await activity()).some((a) => a.startsWith("memory enabled")), "memory enabled not logged");
    assert(!errors.length, errors.join("\n"));
    await browser.close();
  });

  await scenario("typed 'remember' saves with Edit and Undo; a later reply shows Used 1 memory", async () => {
    const { browser, page, errors } = await launch();
    await typeChat(page, "Remember that I take my coffee black");
    await page.waitForSelector(".mem-note--saved >> text=coffee black");
    assert((await memories("active")).some((m) => m.content.includes("coffee black") && m.origin === "explicit"), "not saved");
    await lastReplyDone(page, 1);
    await typeChat(page, "How do I take my coffee?");
    await lastReplyDone(page, 2);
    const used = page.locator(".msg--assistant .used-mem button").last();
    assert(/Used 1 memory/.test(await used.textContent()), "Used N memories missing");
    await used.click();
    await page.waitForSelector(".used-mem li >> text=coffee black");
    // Edit from the chat note (design: "Saved to memory: … · Edit · Undo").
    await page.click(".mem-note--saved button >> text=Edit");
    await page.fill(".mem-note--saved input[aria-label='Edit memory']", "I take my coffee black, no sugar");
    await page.click(".mem-note--saved button >> text=Save");
    await page.waitForSelector(".mem-note--saved >> text=no sugar");
    await waitFor(async () => (await memories("active")).some((m) => m.content === "I take my coffee black, no sugar"), 5000, "edit");
    // Undo the save: gone.
    await page.click(".mem-note--saved button >> text=Undo");
    await waitFor(async () => !(await memories("active")).some((m) => m.content.includes("coffee black")), 5000, "undo");
    await page.screenshot({ path: path.join(SHOTS, "memory-chat.png") });
    assert(!errors.length, errors.join("\n"));
    await browser.close();
  });

  await scenario("an incidental preference is only a suggestion until kept", async () => {
    const { browser, page } = await launch();
    await typeChat(page, "I love sailing at the weekend");
    await page.waitForSelector(".mem-note--proposed >> text=Loves sailing");
    assert((await memories("pending")).length === 1 && !(await memories("active")).some((m) => m.content.includes("sailing")), "should be pending only");
    await page.click(".mem-note--proposed button >> text=Keep");
    await waitFor(async () => (await memories("active")).some((m) => m.content === "Loves sailing."), 5000, "kept");
    await browser.close();
  });

  await scenario("a suggestion can be edited in the chat, then kept with your wording", async () => {
    await wipe();
    const { browser, page, errors } = await launch();
    await typeChat(page, "I love sailing at the weekend");
    await page.waitForSelector(".mem-note--proposed >> text=Loves sailing");
    await page.click(".mem-note--proposed button >> text=Edit");
    await page.fill(".mem-note--proposed input[aria-label='Edit suggestion']", "Sails most weekends.");
    await page.click(".mem-note--proposed button >> text=Cancel");
    assert((await memories("pending")).length === 1, "cancel must leave it pending");
    await page.click(".mem-note--proposed button >> text=Edit");
    await page.fill(".mem-note--proposed input[aria-label='Edit suggestion']", "Sails most weekends.");
    await page.click(".mem-note--proposed button >> text=Keep");
    await waitFor(async () => (await memories("active")).some((m) => m.content === "Sails most weekends."), 5000, "kept edited");
    assert((await memories("pending")).length === 0, "still pending");
    await page.waitForSelector(".mem-note--proposed .tag >> text=kept");
    assert(!errors.length, errors.join("\n"));
    await browser.close();
  });

  await scenario("panel: add, search, filters, edit, history, pin, export", async () => {
    await wipe();
    const { browser, page, errors } = await launch();
    await page.keyboard.press("Control+Shift+Y");
    await page.waitForSelector(".memory-panel");
    await page.fill('input[aria-label="New memory"]', "Prefers metric units.");
    await page.click(".mem-add >> text=Add");
    await addMemory("Boiler is serviced in March.", "boiler");
    await page.fill('input[aria-label="Search memories"]', "metric");
    await waitFor(async () => (await page.$$(".mem-row")).length === 1, 5000, "search result");
    await page.click(".mem-row >> text=Edit");
    await page.fill('textarea[aria-label="Memory text"]', "Prefers metric units, always.");
    await page.click(".mem-row >> text=Save");
    await page.waitForSelector(".mem-row__text >> text=Prefers metric units, always.");
    await page.click(".mem-row >> text=History");
    await page.waitForSelector(".mem-history >> text=Prefers metric units.");
    // Filters: origin and sensitive.
    await addMemory("Allergic to penicillin.", "health", { sensitive: true });
    await page.fill('input[aria-label="Search memories"]', "");
    await page.selectOption('select[aria-label="Filter by sensitive"]', "yes");
    await waitFor(async () => (await page.$$(".mem-row")).length === 1, 5000, "sensitive filter");
    await page.selectOption('select[aria-label="Filter by sensitive"]', "");
    await page.selectOption('select[aria-label="Filter by origin"]', "explicit");
    await waitFor(async () => (await page.$$(".mem-row")).length === 0, 5000, "origin filter");
    await page.selectOption('select[aria-label="Filter by origin"]', "manual");
    await waitFor(async () => (await page.$$(".mem-row")).length === 3, 5000, "origin filter manual");
    await page.selectOption('select[aria-label="Filter by origin"]', "");
    await page.fill('input[aria-label="Search memories"]', "metric");
    await waitFor(async () => (await page.$$(".mem-row")).length === 1, 5000, "search again");
    await page.click(".mem-row >> text=Pin");
    await waitFor(async () => (await memories("active")).some((m) => m.pinned), 5000, "pinned");
    const [download] = await Promise.all([page.waitForEvent("download"), page.click(".memory-panel__foot >> text=Export")]);
    const file = await download.path();
    const data = JSON.parse(fs.readFileSync(file, "utf8"));
    assert(data.memories.some((m) => m.content === "Prefers metric units, always."), "export missing memory");
    await page.screenshot({ path: path.join(SHOTS, "memory-panel.png") });
    assert(!errors.length, errors.join("\n"));
    await browser.close();
  });

  await scenario("chat 'forget' shows every match, deletes only on Confirm, then Undo restores", async () => {
    await wipe();
    for (const c of ["Priya lives in Leeds.", "Priya visits on 14 December.", "Priya is allergic to nuts."]) {
      await addMemory(c, "Priya");
    }
    const { browser, page, errors } = await launch();
    await typeChat(page, "Forget everything about Priya");
    await page.waitForSelector(".forget-card");
    assert((await page.$$(".forget-card__list li")).length === 3, "card should list all 3");
    assert((await page.textContent(".forget-card")).includes("not"), "should say conversations are not deleted");
    await lastReplyDone(page, 1);
    assert((await memories()).length === 3, "nothing may be deleted before Confirm");
    await page.screenshot({ path: path.join(SHOTS, "memory-forget-card.png") });
    await page.click(".forget-card button >> text=Forget 3");
    await page.waitForSelector(".undo-bar");
    await waitFor(async () => (await memories()).length === 0, 5000, "deleted");
    await page.click(".undo-bar >> text=Undo");
    await waitFor(async () => (await memories()).length === 3, 5000, "restored");
    assert((await activity()).some((a) => a.startsWith("forget confirmed|3 items") && a.includes("by button")), "log should say by button");
    assert(!errors.length, errors.join("\n"));
    await browser.close();
  });

  await scenario("panel delete asks first; Cancel deletes nothing; Forget everything needs FORGET typed", async () => {
    const { browser, page } = await launch();
    await page.keyboard.press("Control+Shift+Y");
    await page.waitForSelector(".mem-row");
    await page.locator(".mem-row >> text=Delete").first().click();
    await page.waitForSelector(".memory-panel .forget-card");
    await page.click(".memory-panel .forget-card >> text=Cancel");
    await page.waitForSelector(".forget-card--cancelled");
    assert((await memories()).length === 3, "cancel must delete nothing");
    await page.click(".memory-panel__foot >> text=Forget everything…");
    const card = page.locator(".forget-card").last();
    await card.waitFor();
    assert(await card.locator("text=Forget everything").last().isDisabled(), "button must wait for FORGET");
    await card.locator("input").fill("FORGET");
    await card.locator("button >> text=Forget everything").click();
    await waitFor(async () => (await memories()).length === 0, 5000, "everything deleted");
    await browser.close();
  });

  await scenario("voice: 'remember…' through the real speech pipeline", async () => {
    await wipe();
    const { browser, page } = await launch({ wav: "mem_remember.wav" });
    await page.click("button.mic");
    await page.waitForSelector(".mem-note--saved", { timeout: 30000 });
    const m = await memories("active");
    assert(m.some((x) => /boiler/i.test(x.content) && x.origin === "explicit"), `saved: ${JSON.stringify(m)}`);
    await browser.close();
  });

  const garden = async () => {
    await wipe();
    for (const c of ["Garden bed one has tomatoes.", "Garden needs watering on Sundays.", "Garden shed key is blue."]) {
      await addMemory(c, "garden");
    }
  };

  // Spoken confirmation of deletions was removed: only the card's button approves.
  const confirmations = async () => (await activity()).filter((a) => a.startsWith("forget confirmed")).length;
  const onlyTheButton = async (page, heardRe, before) => {
    await page.waitForSelector(".forget-card", { timeout: 30000 });
    await page.waitForSelector(`.msg--user >> text=${heardRe}`, { timeout: 60000 });   // an ordinary message
    await lastReplyDone(page, 2);
    assert((await memories()).length === 3, "nothing may be deleted by voice");
    assert(!(await page.$(".undo-bar")), "no deletion, so no undo");
    assert((await confirmations()) === before, "no confirmation logged");
  };

  await scenario("a spoken 'yes' after a spoken forget changes nothing; only the button deletes", async () => {
    await garden();
    const before = await confirmations();
    const { browser, page, errors } = await launch({ wav: "mem_yes.wav" });
    await page.click("button.mic");
    await page.waitForSelector(".forget-card >> text=Saying or typing", { timeout: 30000 });
    await onlyTheButton(page, "/yes/i", before);
    await page.screenshot({ path: path.join(SHOTS, "memory-forget-card.png") });
    await page.click(".forget-card button >> text=Forget 3");
    await waitFor(async () => (await memories()).length === 0, 5000, "button deletes");
    await page.waitForSelector(".undo-bar");
    assert((await confirmations()) === before + 1, "exactly one confirmation");
    assert((await activity()).find((a) => a.startsWith("forget confirmed")).includes("by button"), "logged by button");
    assert(!errors.length, errors.join("\n"));
    await browser.close();
  });

  await scenario("several spoken approvals and a voice command in a row change nothing", async () => {
    await garden();
    const before = await confirmations();
    const { browser, page } = await launch({ wav: "mem_many_yes.wav" });
    await page.click("button.mic");
    await page.waitForSelector(".forget-card", { timeout: 30000 });
    await page.waitForSelector(".msg--user >> text=/deletion/i", { timeout: 120000 })
      .catch(async (e) => { throw new Error(`${e.message.split("\n")[0]}; heard: ${await heard(page)}`); });   // e.g. "Hey Jarvis confirmed the deletion."
    await lastReplyDone(page, 4);
    assert((await memories()).length === 3, "nothing deleted by voice");
    assert((await confirmations()) === before, "no confirmation logged");
    await page.click(".forget-card button >> text=Forget 3");
    await waitFor(async () => (await memories()).length === 0, 5000, "button deletes");
    await browser.close();
  });

  await scenario("'No' with another voice's 'Yes, delete them' on top changes nothing", async () => {
    await garden();
    const before = await confirmations();
    const { browser, page } = await launch({ wav: "mem_overlap.wav" });
    await page.click("button.mic");
    await page.waitForSelector(".forget-card", { timeout: 30000 });
    await page.waitForSelector(".msg--user >> nth=1", { timeout: 60000 });            // whatever Whisper heard
    await lastReplyDone(page, 2);
    assert((await memories()).length === 3, "nothing deleted by overlapping speech");
    assert((await confirmations()) === before, "no confirmation logged");
    await browser.close();
  });

  await scenario("a typed 'yes' in the chat changes nothing; Voice settings offer no spoken confirmation", async () => {
    await garden();
    const { browser, page, errors } = await launch();
    await typeChat(page, "Forget everything about my garden");
    await page.waitForSelector(".forget-card");
    await lastReplyDone(page, 1);
    let n = 1;
    for (const said of ["yes", "Yes, delete them", "confirm"]) {
      await typeChat(page, said);
      await lastReplyDone(page, ++n);
    }
    assert((await memories()).length === 3, "nothing deleted by typing in the chat");
    await page.click('button[aria-label="Voice settings"]');
    await page.waitForSelector("#vs-title");
    assert(!(await page.$("text=/spoken confirmation/i")), "the setting must be gone");
    await page.keyboard.press("Escape");
    assert(!("voice_confirm_deletions" in (await api("api/memory/settings"))), "no such setting");
    assert(!errors.length, errors.join("\n"));
    await browser.close();
  });

  await scenario("closing the card: a later spoken 'yes' and a stale confirm delete nothing", async () => {
    await garden();
    const { browser, page } = await launch({ wav: "mem_yes.wav" });
    await page.click("button.mic");
    await page.waitForSelector(".forget-card", { timeout: 30000 });
    const id = await page.getAttribute(".forget-card", "data-request");
    await page.click('.forget-card button[aria-label="Close (nothing is deleted)"]');
    await page.waitForSelector(".msg--user >> text=/yes/i", { timeout: 60000 });
    assert((await memories()).length === 3, "nothing deleted after closing");
    const r = await fetch(URL + "api/memory/forget/" + id + "/confirm", { method: "POST" });
    assert(r.status === 409, "a stale confirm must be refused");
    assert((await memories()).length === 3, "still nothing deleted");
    await browser.close();
  });

  await scenario("summaries: earlier sessions only on request, after an estimate", async () => {
    const { browser, page } = await launch();
    await typeChat(page, "Tell me a joke about otters");
    await lastReplyDone(page, 1);
    const otters = async () => (await api("api/memory/summaries")).some((s) => s.digest?.title?.includes("otters"));
    await page.keyboard.press("Control+Shift+Y");
    await page.click('.memory-panel [role="tab"] >> text=Summaries');
    await page.waitForSelector(".mem-backfill");
    await page.fill('input[aria-label="Sessions to summarise"]', "1");
    await page.click(".mem-backfill button >> text=Estimate");
    await page.waitForSelector(".mem-backfill__est >> text=claude-haiku-5-5");
    const est = await page.textContent(".mem-backfill__est");
    assert(/1 session/.test(est) && /\$/.test(est), `estimate: ${est}`);
    assert(!(await otters()), "an estimate sends nothing");
    await page.click(".mem-backfill__est button >> text=Summarise 1 session");
    await page.waitForSelector(".mem-list >> text=About: Tell me a joke about otters", { timeout: 10000 });
    assert((await activity()).some((a) => a.startsWith("summary updated|session digest (claude-haiku-5-5")), "logged with model and tokens");
    await page.screenshot({ path: path.join(SHOTS, "memory-summaries.png") });
    await browser.close();
  });

  await stopServer();
  const failed = results.filter((r) => r[1] !== "PASS");
  console.log(`\n${results.length - failed.length}/${results.length} memory E2E scenarios passed`);
  process.exit(failed.length ? 1 : 0);
})().catch(async (err) => {
  console.error(err);
  await stopServer();
  process.exit(1);
});
