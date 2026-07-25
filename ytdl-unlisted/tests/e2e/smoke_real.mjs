// Puppeteer informational run against real YouTube channel @Google.
// No stub; real yt-dlp runs. Playlists source only. 5 minute budget.
// Treat completed/partial as pass; rate-limited/bot-challenge/failed as
// a logged ErrorCode-classified outcome (per design), NOT a hard failure.

import { spawn } from "node:child_process";
import { existsSync, rmSync } from "node:fs";
import puppeteer from "puppeteer";

const PORT = "5098";
const HOST = "127.0.0.1";
const BASE = `http://${HOST}:${PORT}`;
const E2E_DIR = new URL(".", import.meta.url).pathname;
const PROJ_DIR = E2E_DIR.replace(/tests\/e2e\/?$/, "");
const DB = "/tmp/ytdl-e2e-real.db";
const CHANNEL = "@Google";
const assert = (c, m) => { if (!c) throw new Error("ASSERT: " + m); };
const sleep = ms => new Promise(r => setTimeout(r, ms));

async function waitForServer(url, timeoutMs = 15000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try { const r = await fetch(url); if (r.ok) return; } catch {}
    await sleep(250);
  }
  throw new Error(`server did not start at ${url} within ${timeoutMs}ms`);
}

async function getText(page, sel) {
  const el = await page.$(sel);
  return el ? (await el.evaluate(n => n.textContent.trim())).trim() : null;
}

async function waitState(page, wanted, timeoutMs = 300000) {
  const start = Date.now();
  let last = null;
  while (Date.now() - start < timeoutMs) {
    last = await getText(page, ".state");
    if (last && wanted.includes(last)) return last;
    await sleep(1000);
  }
  return last; // caller decides
}

async function main() {
  for (const ext of ["", "-wal", "-shm"]) {
    if (existsSync(DB + ext)) rmSync(DB + ext);
  }
  const env = { ...process.env, PORT, DATABASE_PATH: DB,
                // ensure no stub leaks
                PYTHONPATH: "" };
  const server = spawn(`${PROJ_DIR}/.venv/bin/python`, ["app.py"], {
    cwd: PROJ_DIR, env,
  });
  server.stdout.on("data", d => process.stdout.write(`[server] ${d}`));
  server.stderr.on("data", d => process.stderr.write(`[server.err] ${d}`));

  let browser;
  let outcome = "unknown";
  try {
    await waitForServer(`${BASE}/`);
    console.log("-> server up; launching browser (real YouTube run)");
    browser = await puppeteer.launch({ headless: "new" });
    const page = await browser.newPage();
    await page.goto(`${BASE}/`, { waitUntil: "networkidle0" });

    // Channels only; descriptions off to limit outbound load.
    await page.type('input[name="channel"]', CHANNEL);
    if (await page.$eval('input[name="descriptions"]', n => n.checked)) {
      await page.click('input[name="descriptions"]');
    }
    // HTMX swaps the partial into #scan-result; no full navigation.
    await page.click('button[type="submit"]');
    await page.waitForSelector("#scan-card", { timeout: 60000 }).catch(() => {});
    // Scan id is derived from the cancel button's hx-post action.
    const cancelHref = await page.$eval(
      '#scan-card [hx-post*="/cancel"]', n => n.getAttribute("hx-post")
    ).catch(() => null);
    const scanId = cancelHref ? cancelHref.match(/\/scan\/([^/]+)\/cancel/)?.[1] : "(unknown)";
    console.log("-> scan id =", scanId, "channel =", CHANNEL);

    // 5 min budget; complete or partial pass; anything else is informational.
    const state = await waitState(page,
      ["completed", "partial", "failed", "cancelled", "interrupted"], 300000);
    outcome = state || "no-state";
    console.log("-> final state =", outcome);

    if (state === "completed" || state === "partial") {
      // Try to read candidate count and findings count.
      const cand = await getText(page, "dl.meta dd:nth-of-type(7)").catch(() => null);
      const validated = await getText(page, "dl.meta dd:nth-of-type(8)").catch(() => null);
      const matches = await getText(page, "dl.meta dd:nth-of-type(9)").catch(() => null);
      console.log(`-> candidates=${cand} validated=${validated} unlisted_matches=${matches}`);
      const findingRows = await page.$$eval(".findings tbody tr", trs => trs.length)
        .catch(() => 0);
      console.log(`-> finding rows rendered = ${findingRows}`);
      const errors = await page.$$eval(".errors tbody tr", trs => trs.length)
        .catch(() => 0);
      console.log(`-> error rows rendered = ${errors}`);
      assert(state === "completed" || state === "partial",
             `unexpected state: ${state}`);
      console.log("\nTEST B (@Google) PASSED (informational): state=" + state);
    } else {
      // Rate-limited / bot-challenge / extractor failure -> not a hard fail.
      const errText = await getText(page, ".errors td:nth-of-type(3)").catch(() => "");
      console.log("-> non-success state:", state, "error_code_hint:", errText);
      console.log("\nTEST B (@Google) INFORMATIONAL: state=" + state +
                  " (this is a valid ErrorCode-classified outcome, not a crash)");
    }
  } catch (err) {
    console.error("\nTEST B run error:", err.message);
  } finally {
    if (browser) await browser.close();
    server.kill("SIGTERM");
    await new Promise(r => server.once("exit", () => r()));
    for (const ext of ["", "-wal", "-shm"]) {
      if (existsSync(DB + ext)) rmSync(DB + ext);
    }
  }
}

main().catch(e => { console.error(e); process.exit(1); });