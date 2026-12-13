// Final design audit: every console screen and the widget, light and dark, desktop and phone, Bangla and English
// widget. Writes tests/audit/<theme>-<device>-<screen>.png and a list for the contact sheets. Needs a build first.
import { spawn } from "node:child_process";
import { createRequire } from "node:module";
import { mkdirSync, rmSync, writeFileSync } from "node:fs";
import { delimiter, dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const require = createRequire(import.meta.url);
const extra = (process.env.ONECHAT_NODE_MODULES || "").split(delimiter).filter(Boolean);
const load = (n) => { try { return require(n); } catch { for (const d of extra) { try { return require(join(d, n)); } catch { /* next */ } } throw new Error(`missing ${n}`); } };
const { chromium } = load("playwright");
const API = "http://localhost:8090";
const APP = `${API}/app`;
const SITE = "http://localhost:8091";
const out = join(here, "audit");
rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
const server = spawn(process.execPath, [join(here, "..", "mock", "server.mjs")], { stdio: ["ignore", "pipe", "inherit"] });
await new Promise((r) => server.stdout.on("data", (d) => d.toString().includes("customer site") && r()));
process.on("exit", () => server.kill());

const OWNER = ["overview", "documents", "websites", "faqs", "vocabulary", "playground", "prompts", "branding", "widget", "account"];
const ADMIN = ["admin", "admin/workspaces", "admin/users", "admin/providers", "admin/models", "admin/plans", "admin/audit"];
const DEVICES = { desktop: { viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 }, phone: { viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true } };
const shots = [];
const browser = await chromium.launch();

async function signIn(page, email) {
  await page.goto(`${APP}/`);
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill("demo-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.locator(".main h1").first().waitFor();
}
async function settle(page) {
  // not "networkidle": pages that poll (documents, websites) never go idle
  await page.locator(".sk").first().waitFor({ state: "detached", timeout: 5000 }).catch(() => {});
  await page.waitForTimeout(450);
}
async function snap(page, name, full) {
  const file = join(out, `${name}.png`);
  await page.screenshot({ path: file, fullPage: full });
  shots.push(name);
}

for (const theme of ["light", "dark"]) {
  for (const [device, opts] of Object.entries(DEVICES)) {
    const full = device === "desktop";
    // landing page (English and Bangla) and the integration guide; the site follows the system colour scheme
    for (const lang of ["en", "bn"]) {
      const ctx = await browser.newContext({ ...opts, colorScheme: theme, reducedMotion: "reduce" });
      await ctx.addInitScript((l) => localStorage.setItem("oc:site-lang", l), lang);
      const page = await ctx.newPage();
      await page.goto(`${API}/`);
      await page.locator(".plan").first().waitFor({ timeout: 5000 }).catch(() => {});
      await page.waitForTimeout(400);
      await snap(page, `${theme}-${device}-landing-${lang}`, true);
      if (lang === "en") {
        await page.goto(`${API}/docs/`);
        await page.waitForTimeout(300);
        await snap(page, `${theme}-${device}-guide`, full);
      }
      await ctx.close();
    }
    // login
    {
      const ctx = await browser.newContext({ ...opts, colorScheme: theme, reducedMotion: "reduce" });
      await ctx.addInitScript((t) => localStorage.setItem("oc:theme", t), theme);
      const page = await ctx.newPage();
      await page.goto(`${APP}/`);
      await page.getByLabel("Email").waitFor();
      await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
      await snap(page, `${theme}-${device}-login`, false);
      await page.getByRole("link", { name: "Create a workspace" }).click();
      await page.getByLabel("Business name").waitFor();
      await page.getByRole("button", { name: "Read the notice" }).click();
      await snap(page, `${theme}-${device}-signup`, full);
      await ctx.close();
    }
    for (const [who, routes] of [["owner@acmecloud.example", OWNER], ["admin@onechat.example", ADMIN]]) {
      const ctx = await browser.newContext({ ...opts, colorScheme: theme, reducedMotion: "reduce" });
      await ctx.addInitScript((t) => localStorage.setItem("oc:theme", t), theme);
      const page = await ctx.newPage();
      await signIn(page, who);
      for (const r of routes) {
        await page.goto(`${APP}/#/${r}`);
        await page.locator(".main h1").first().waitFor();
        await settle(page);
        if (r === "playground") {
          await page.getByLabel("Question").fill("refund kotodin lage?");
          await page.getByRole("button", { name: "Ask" }).click();
          await page.locator(".wf").waitFor({ timeout: 10000 });
          await settle(page);
        }
        await snap(page, `${theme}-${device}-${r.replace("/", "-")}`, full);
      }
      await ctx.close();
    }
    // widget on the demo customer site, both languages
    for (const lang of ["bn", "en"]) {
      const ctx = await browser.newContext({ ...opts, colorScheme: theme, reducedMotion: "reduce" });
      await ctx.addInitScript((l) => localStorage.setItem("oc:lang", l), lang);
      const page = await ctx.newPage();
      await page.goto(SITE);
      const host = page.locator("[data-onechat]");
      await host.locator(".oc-launch").waitFor();
      if (lang === "bn") await snap(page, `${theme}-${device}-widget-closed`, false);
      await host.locator(".oc-launch").click();
      await host.locator(".oc-panel").waitFor();
      await settle(page);
      await snap(page, `${theme}-${device}-widget-${lang}-open`, false);
      await host.locator(".oc-sugs button").first().click();
      await host.locator(".oc-acts").first().waitFor({ timeout: 10000 });
      await settle(page);
      await snap(page, `${theme}-${device}-widget-${lang}-answer`, false);
      await ctx.close();
    }
  }
}
await browser.close();
writeFileSync(join(out, "index.json"), JSON.stringify(shots, null, 1));
console.log(`${shots.length} screenshots in tests/audit/`);
process.exit(0);
