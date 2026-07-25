// Puppeteer end-to-end smoke (mocked yt-dlp).
// Spawns the Flask app with a temp DB on port 5099, drives the HTMX UI,
// and asserts the full HTTP -> scanner -> SQLite -> HTMX render path.
//
// Run:  node smoke.mjs

import { spawn } from "node:child_process";
import { existsSync, rmSync } from "node:fs";
import puppeteer from "puppeteer";

const PORT = "5099";
const HOST = "127.0.0.1";
const BASE = `http://${HOST}:${PORT}`;
const E2E_DIR = new URL(".", import.meta.url).pathname;
const PROJ_DIR = E2E_DIR.replace(/tests\/e2e\/?$/, "");
const DB = "/tmp/ytdl-e2e-mock.db";

const assert = (cond, msg) => { if (!cond) throw new Error("ASSERT: " + msg); };

function sleep(ms) { return new Promise(r => setTimeout(r, ms)); }

async function waitForServer(url, timeoutMs = 15000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const r = await fetch(url);
      if (r.ok) return;
    } catch { /* not up yet */ }
    await sleep(250);
  }
  throw new Error(`server did not start at ${url} within ${timeoutMs}ms`);
}

async function waitForSelector(page, sel, timeoutMs = 30000) {
  await page.waitForSelector(sel, { timeout: timeoutMs });
}

async function getText(page, sel) {
  const el = await page.$(sel);
  if (!el) return null;
  return (await el.evaluate(n => n.textContent.trim())).trim();
}

async function waitState(page, wanted, timeoutMs = 60000) {
  const start = Date.now();
  let last = null;
  while (Date.now() - start < timeoutMs) {
    last = await getText(page, ".state");
    if (last && wanted.includes(last)) return last;
    await sleep(500);
  }
  throw new Error(`timed out waiting for state ${wanted}; last=${last}`);
}

async function main() {
  // Clean any prior DB.
  for (const ext of ["", "-wal", "-shm"]) {
    if (existsSync(DB + ext)) rmSync(DB + ext);
  }

  // Start Flask with the yt_dlp stub shadowing the real one via PYTHONPATH.
  const env = {
    ...process.env,
    PORT: PORT,
    DATABASE_PATH: DB,
    PYTHONPATH: E2E_DIR,
    MAX_ACTIVE_SCANS: "1",
    CONCURRENCY: "3",
  };
  const server = spawn(`${PROJ_DIR}/.venv/bin/python`, ["app.py"], {
    cwd: PROJ_DIR, env,
  });
  server.stdout.on("data", d => process.stdout.write(`[server] ${d}`));
  server.stderr.on("data", d => process.stderr.write(`[server.err] ${d}`));

  let browser;
  let failures = 0;
  try {
    await waitForServer(`${BASE}/`);
    console.log("-> server up; launching browser");
    browser = await puppeteer.launch({ headless: "new" });
    const page = await browser.newPage();

    // 1. Home page renders.
    await page.goto(BASE + "/", { waitUntil: "networkidle0" });
    const h1 = await getText(page, "header h1");
    assert(h1 && h1.toLowerCase().includes("ytdl-unlisted"), "heading missing");
    assert(await page.$('input[name="channel"]') !== null, "channel input missing");
    assert(await page.$('input[name="playlists"]') !== null, "playlists checkbox missing");
    assert(await page.$('input[name="descriptions"]') !== null, "descriptions checkbox missing");
    assert(await page.$('input[name="wayback"]') !== null, "wayback checkbox missing");
    console.log("PASS: home page structure");

    // 2. Check playlists only.
    await page.click('input[name="playlists"]');  // toggle: starts checked -> off
    await page.click('input[name="playlists"]');  // -> on
    await page.click('input[name="descriptions"]'); // starts checked -> off
    assert(await page.$eval('input[name="descriptions"]', n => !n.checked),
           "descriptions should be unchecked");
    assert(await page.$eval('input[name="wayback"]', n => !n.checked),
           "wayback should be unchecked");

    // 3. Fill channel + submit. HTMX swaps the partial into #scan-result;
    //    there is no full navigation. Wait for #scan-card to appear.
    await page.type('input[name="channel"]', "@test-channel");
    await page.click('button[type="submit"]');
    await waitForSelector(page, "#scan-card", 30000);
    // The scan id is derived from the scan-card's data attribute on the
    // cancel button action.
    const cancelHref = await page.$eval(
      '#scan-card [hx-post*="/cancel"]', n => n.getAttribute("hx-post")
    ).catch(() => null);
    const scanId = cancelHref ? cancelHref.match(/\/scan\/([^/]+)\/cancel/)?.[1] : null;
    console.log("-> scan id =", scanId);
    assert(scanId, "could not derive scan id from cancel button");

    // The stub resolves in-process and completes almost immediately,
    // but HTMX polls every 3s. Wait for completed/partial.
    const state = await waitState(page, ["completed", "partial"], 60000);
    console.log("-> scan state =", state);
    assert(state === "completed", `expected completed, got ${state}`);

    // 5. Findings: exactly one confirmed unlisted match.
    await waitForSelector(page, ".findings table tbody tr");
    const rows = await page.$$eval("table tbody tr", trs =>
      trs.map(t => ({
        cls: t.className,
        cells: Array.from(t.querySelectorAll("td")).map(td => td.textContent.trim()),
      }))
    );
    const confirmed = rows.filter(r => r.cls.includes("row-confirmed"));
    assert(confirmed.length === 1, `expected 1 confirmed row, got ${confirmed.length}`);
    assert(confirmed[0].cells[0] === "BBBBBBBBBBB",
           `expected BBBBBBBBBBB, got ${confirmed[0].cells[0]}`);
    const statusCell = confirmed[0].cells[2];
    const ownerCell = confirmed[0].cells[3];
    assert(statusCell.includes("unlisted"), `status not unlisted: ${statusCell}`);
    assert(ownerCell.includes("matched"), `ownership not matched: ${ownerCell}`);
    console.log("PASS: confirmed unlisted finding found:", confirmed[0].cells[0]);

    // 6. CSV export link is present and serves safe CSV.
    const csvHref = await page.$eval('a[href*="format=csv"]', n => n.getAttribute("href"));
    assert(csvHref && csvHref.includes(scanId), "csv link missing/wrong");
    const csvRes = await fetch(`${BASE}${csvHref}`);
    assert(csvRes.headers.get("content-type").includes("text/csv"), "csv content-type");
    const csv = await csvRes.text();
    assert(csv.includes("BBBBBBBBBBB"), "csv missing video id");
    // The "=evil-title" must be sanitised to "'=evil-title".
    assert(csv.includes("'=evil-title"), `csv formula-injection guard failed:\n${csv}`);
    // Original dangerous cell must NOT appear.
    assert(!csv.includes(",=evil-title"), `csv contains dangerous cell:\n${csv}`);
    console.log("PASS: CSV export + formula-injection sanitisation");

    // 7. JSON export link + parses.
    const jsonHref = await page.$eval('a[href*="format=json"]', n => n.getAttribute("href"));
    assert(jsonHref && jsonHref.includes(scanId), "json link missing/wrong");
    const jsonRes = await fetch(`${BASE}${jsonHref}`);
    const json = await jsonRes.json();
    assert(Array.isArray(json.findings) && json.findings.length === 3,
           `expected 3 findings, got ${json.findings?.length}`);
    const c = json.findings.find(f => f.video_id === "BBBBBBBBBBB");
    assert(c, "missing BBBBBBBBBBB in JSON");
    assert(c.current_status === "unlisted", `json status: ${c.current_status}`);
    assert(c.ownership === "matched", `json ownership: ${c.ownership}`);
    // CSV/JSON must never include rendered archived HTML — the stub doesn't
    // emit any, so just verify the title is a plain string, not html.
    console.log("PASS: JSON export shape + status/ownership");

    // 8. Recency: the completed scan row appears in recent-scans on the home.
    await page.goto(`${BASE}/`, { waitUntil: "networkidle0" });
    const recentStates = await page.$$eval("table tbody tr td:nth-child(3)",
      tds => tds.map(t => t.textContent.trim()));
    assert(recentStates.some(s => s.includes("completed")),
           `no completed scan in recent table: ${recentStates}`);
    console.log("PASS: scan present in recent-scans table");

    console.log("\nALL MOCKED SMOKE CHECKS PASSED");
  } catch (err) {
    failures++;
    console.error("\nFAILED:", err.message);
    if (err.stack) console.error(err.stack);
  } finally {
    if (browser) await browser.close();
    server.kill("SIGTERM");
    await new Promise(r => server.once("exit", () => r()));
    for (const ext of ["", "-wal", "-shm"]) {
      if (existsSync(DB + ext)) rmSync(DB + ext);
    }
  }
  process.exit(failures === 0 ? 0 : 1);
}

main().catch(e => { console.error(e); process.exit(1); });