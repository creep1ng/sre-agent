import { expect, request, test, type Page } from "@playwright/test";

/*
 * The RC-2 inbox (#870) against the REAL stack: web proxy, FastAPI, PostgreSQL, seeded by
 * e2e/run-inbox-real.sh (INBOX_STAMP). inc-vc-ip<stamp> opened last night and waits for a
 * mitigation decision; inc-vc-ir<stamp> opened last night and recovered this run; two change
 * events of checkout happened last night. Ways this can fail, written first:
 * 1. the pending decision is not first, not amber, or lacks its service, alert, proposal or an
 *    action that opens the incident;
 * 2. amber appears anywhere else on the page, or stays once the decision is taken;
 * 3. a section shows without data, or explains why it is empty;
 * 4. the recovered incident or last night's events are missing, out of order, or invented;
 * 5. the inbox breaks in the light theme or in English;
 * 6. a link does not open its incident;
 * 7. after a read that never gets an answer the inbox or the incident page stops asking, says
 *    nothing about it, blanks what it showed, or takes a whole poll interval to be fresh again;
 * 8. a poll of an incident where nothing happened reads its runs again;
 * 9. a hidden inbox keeps asking for more than the alerts its tab title counts, or is not read
 *    again as soon as it is shown.
 */
const STAMP = process.env.INBOX_STAMP ?? "";
const KEY = process.env.DEMO_HUMAN_API_KEY ?? "";
const BASE = process.env.BASE_URL ?? "http://web";
const PENDING = `inc-vc-ip${STAMP}`;
const RECOVERED = `inc-vc-ir${STAMP}`;
const SHOTS = "e2e/artifacts/inbox";

test.skip(process.env.INBOX_REAL !== "1" || !STAMP || !KEY, "run through e2e/run-inbox-real.sh");
test.use({ video: "off" });
test.describe.configure({ mode: "serial" });

async function open(page: Page, action = "Conectar API", path = "./") {
  await page.goto(path);
  await page.getByRole("button", { name: action }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Clave de API").fill(KEY);
  await dialog.getByRole("button", { name: "Conectar", exact: true }).click();
  await expect(page.getByRole("heading", { level: 1 })).not.toHaveText(/API|bandeja|inbox/, { timeout: 30_000 });
}

/** Every element whose computed colours use --star or --star-ink, and whether it is the decision. */
function amberUse(page: Page) {
  return page.evaluate(() => {
    const probe = document.body.appendChild(document.createElement("i"));
    const tone = (name: string) => ((probe.style.color = `var(${name})`), getComputedStyle(probe).color);
    const amber = new Set([tone("--star"), tone("--star-ink")]);
    probe.remove();
    const properties = ["color", "background-color", "border-top-color", "border-left-color", "outline-color", "fill", "stroke"];
    return [...document.querySelectorAll("body *")].flatMap((element) => {
      const style = getComputedStyle(element);
      const property = properties.find((name) => amber.has(style.getPropertyValue(name)));
      return property ? [{ decision: Boolean(element.closest("[data-decision]")), property, text: element.textContent?.slice(0, 40) }] : [];
    });
  });
}

async function expectDecisionFirstInAmber(page: Page) {
  const decision = page.locator("article[data-decision]");
  await expect(decision).toHaveCount(1);
  await expect(decision).toContainText("paymentservice");
  await expect(decision).toContainText("Elevated error rate on paymentservice.");
  await expect(decision).toContainText("Turn the paymentFailure feature flag off.");
  // The decision comes before every other section.
  expect(await page.evaluate(() => document.querySelector("article[data-decision], main section")?.tagName)).toBe("ARTICLE");
  const star = await page.evaluate(() => {
    const probe = document.body.appendChild(document.createElement("i"));
    const tone = (name: string) => ((probe.style.color = `var(${name})`), getComputedStyle(probe).color);
    const tones = { star: tone("--star"), ink: tone("--star-ink") };
    probe.remove();
    return tones;
  });
  await expect(decision).toHaveCSS("border-left-color", star.star);
  await expect(decision.locator("div").first()).toHaveCSS("color", star.ink);
  const used = await amberUse(page);
  expect(used.filter((use) => !use.decision)).toEqual([]);
  expect(used.length).toBeGreaterThan(0);
}

for (const { locale, scheme, name, connect, texts } of [
  { locale: "es-CO", scheme: "dark", name: "es-night", connect: "Conectar API",
    texts: ["Una decisión te espera.", "Revisar y decidir", "Mientras te tomas el café, mira esto.", "paymentservice se recuperó.", "Anoche"] },
  { locale: "es-CO", scheme: "light", name: "es-day", connect: "Conectar API",
    texts: ["Una decisión te espera.", "Revisar y decidir", "Anoche"] },
  { locale: "en-US", scheme: "dark", name: "en-night", connect: "Connect API",
    texts: ["One decision is waiting for you.", "Review and decide", "While you have your coffee, look at this.", "paymentservice recovered.", "Last night"] },
  { locale: "en-US", scheme: "light", name: "en-day", connect: "Connect API",
    texts: ["One decision is waiting for you.", "Review and decide", "Last night"] },
] as const) {
  test.describe(name, () => {
    test.use({ locale, colorScheme: scheme });

    test(`${name}: the decision leads in amber, then the digest and last night`, async ({ page }) => {
      await open(page, connect);
      await expect(page.locator("html")).toHaveClass(scheme === "dark" ? /dark/ : /^(?!.*dark)/);
      for (const text of texts) await expect(page.locator("main")).toContainText(text);
      await expectDecisionFirstInAmber(page);
      // Last night, in order: deploy 21:12, recovered incident 22:05, failed CI 22:40, pending 23:40.
      const rows = page.locator("main section ol > li");
      await expect(rows.locator("time")).toHaveText(["21:12", "22:05", "22:40", "23:40"]);
      await expect(rows.nth(0)).toContainText("checkout checkout:1.5.0.");
      await expect(rows.nth(2)).toContainText(locale === "es-CO" ? "Falló." : "Failed.");
      await page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: true });
    });
  });
}

test("three days later the digest and last night are gone, the decision still waits", async ({ page }) => {
  await page.clock.setFixedTime(Date.now() + 3 * 24 * 60 * 60 * 1000);
  await open(page);
  await expect(page.locator("article[data-decision]")).toContainText(/\d+\sd/);
  await expect(page.locator("main section")).toHaveCount(0);
  await expect(page.locator("main")).not.toContainText(/café|Anoche/);
});

test("each item opens its incident", async ({ page }) => {
  await open(page);
  await page.getByRole("link", { name: "Revisar y decidir" }).click();
  await expect(page).toHaveURL(new RegExp(`/app/incidentes/${PENDING}$`));
  await page.goBack();
  await page.locator(`a[href$="/incidentes/${RECOVERED}"]`).first().click();
  await expect(page).toHaveURL(new RegExp(`/app/incidentes/${RECOVERED}$`));
});

test("a lost answer is said, and the page is fresh soon after the API answers again", async ({ browser }) => {
  const pages = [
    { name: "inbox", path: "./" },
    { name: "incident", path: `./incidentes/${PENDING}` },
  ].flatMap((target) => [
    { ...target, locale: "es-CO", scheme: "dark", width: 1280, connect: "Conectar API", words: "Sin conexión con la API" },
    { ...target, locale: "en-US", scheme: "light", width: 390, connect: "Connect API", words: "No connection to the API" },
  ] as const);
  await Promise.all(pages.map(async ({ name, path, locale, scheme, width, connect, words }) => {
    const page = await browser.newPage({ locale, colorScheme: scheme, viewport: { width, height: 900 } });
    await open(page, connect, path);
    // Until the incident has loaded, its heading is the loading message.
    if (name === "incident") await expect(page.locator("h1[data-title]")).toBeVisible();
    const stale = page.getByText(words);
    const heading = page.getByRole("heading", { level: 1 });
    const title = (await heading.textContent())!;
    await expect(stale).toHaveCount(0);
    // Every read is accepted and never answered, as by an API that hangs behind the proxy.
    await page.route("**/api/v1/**", () => undefined);
    await expect(stale).toBeVisible({ timeout: 45_000 });
    await expect(heading).toHaveText(title);
    await page.screenshot({ path: `${SHOTS}/stale-${name}-${scheme}-${width}.png` });
    // The console has one read in flight at most 20 s old; a poll interval on top of it is a failure.
    await page.unroute("**/api/v1/**");
    await expect(stale).toHaveCount(0, { timeout: 30_000 });
    await page.close();
  }));
});

/** Matches a request or a response by a part of its address. */
const to = (part: string) => (sent: { url(): string }) => sent.url().includes(part);

/** The API paths the page asks for from now on. */
function askedBy(page: Page): string[] {
  const asked: string[] = [];
  page.on("request", (sent) => to("/api/v1/")(sent) && asked.push(new URL(sent.url()).pathname));
  return asked;
}

test("a poll of an incident where nothing happened reads no run again", async ({ page }) => {
  await page.clock.install();
  const asked = askedBy(page);
  await open(page, "Conectar API", `./incidentes/${PENDING}`);
  await expect(page.locator("h1[data-title]")).toBeVisible();
  // Its run waits for a person, so it has not ended.
  for (const poll of ["first", "second"]) {
    asked.length = 0;
    // The service's changes are the last read of this incident's poll, after its runs.
    const last = page.waitForResponse(to("/api/v1/changes?"));
    await page.clock.fastForward(16_000);
    await last;
    expect(asked.filter((path) => path.startsWith("/api/v1/incidents")), `${poll} poll`).toEqual([`/api/v1/incidents/${PENDING}`]);
  }
});

test("a hidden inbox asks only for the alerts of its title, and is read again when shown", async ({ page }) => {
  // A headless page is never hidden, so the test says it is, as the browser would.
  const show = (state: "hidden" | "visible") =>
    page.evaluate((value) => {
      Object.defineProperty(document, "visibilityState", { configurable: true, get: () => value });
      document.dispatchEvent(new Event("visibilitychange"));
    }, state);
  await page.clock.install();
  const asked = askedBy(page);
  await open(page);
  await expect(page.locator("article[data-decision]")).toContainText("Turn the paymentFailure feature flag off.");
  await show("hidden");
  // The poll already scheduled still runs; the proposal's words are its last read.
  const last = page.waitForResponse(to("/context"));
  await page.clock.fastForward(16_000);
  await last;
  asked.length = 0;
  for (let poll = 0; poll < 3; poll++) {
    const alerts = page.waitForResponse(to("/api/v1/alerts"));
    await page.clock.fastForward(16_000);
    await alerts;
  }
  expect(new Set(asked)).toEqual(new Set(["/api/v1/alerts"]));
  const fresh = page.waitForResponse(to("/context"), { timeout: 5_000 });
  await show("visible");
  await fresh;
  await expect(page.locator("article[data-decision]")).toContainText("Turn the paymentFailure feature flag off.");
});

test("once the decision is taken, nothing waits and nothing is amber", async ({ page }) => {
  const api = await request.newContext({ extraHTTPHeaders: { authorization: `Bearer ${KEY}` } });
  const row = async () =>
    ((await (await api.get(`${BASE}/api/v1/incidents?status=open&limit=100`)).json()).incidents as { incident_id: string; pending_decision: { run_id: string; incident_version: number } | null }[])
      .find((item) => item.incident_id === PENDING);
  const decision = (await row())!.pending_decision!;
  const sent = await api.post(`${BASE}/api/v1/incidents/${PENDING}/runs/${decision.run_id}/commands`, {
    headers: { "idempotency-key": `inbox-approve-${STAMP}-0001` },
    data: {
      command: "approve_mitigation",
      expected_incident_version: decision.incident_version,
      actor: "human",
      actor_reference: { reference_version: "1.0.0", principal_id: "demo-human" },
    },
  });
  expect(sent.status()).toBe(202);
  await expect.poll(async () => (await row())?.pending_decision ?? null, { timeout: 30_000 }).toBeNull();
  await open(page);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Nada te espera.");
  await expect(page.locator("[data-decision]")).toHaveCount(0);
  expect(await amberUse(page)).toEqual([]);
  await page.screenshot({ path: `${SHOTS}/es-night-decided.png`, fullPage: true });
});
