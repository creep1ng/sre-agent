// Screenshot the war room of one real incident (#718). Env: BASE_URL, DEMO_HUMAN_API_KEY, INCIDENT_ID, OUT.
import { chromium } from "@playwright/test";
const { BASE_URL, DEMO_HUMAN_API_KEY: key, INCIDENT_ID: incident, OUT } = process.env;
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
await page.goto(`${BASE_URL}/public/incident-ui/war-room.html?incident_id=${incident}`);
if (await page.locator("#console-session").isHidden()) await page.locator("#session-chip").click();
await page.locator("#api-key").fill(key);
await page.locator("#connect-button").click();
await page.locator("#hypothesis-block").waitFor({ state: "visible", timeout: 30000 });
await page.locator("#reasoning-section").scrollIntoViewIfNeeded();
await page.waitForTimeout(1500);
await page.locator("#reasoning-section").screenshot({ path: `${OUT}/war-room-reasoning.png` });
await page.screenshot({ path: `${OUT}/war-room-full.png`, fullPage: true });
await browser.close();
