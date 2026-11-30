import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";
import path from "node:path";
import process from "node:process";
import { chromium, webkit } from "playwright";

const [url, fixture, downloads, engine = "chromium"] = process.argv.slice(2);
if (!url || !fixture || !downloads || !["chromium", "webkit"].includes(engine)) {
  throw new Error(
    "Usage: node scripts/e2e_browser.mjs URL FIXTURE DOWNLOADS [chromium|webkit]",
  );
}

const browser = await { chromium, webkit }[engine].launch({ headless: true });
const context = await browser.newContext({ acceptDownloads: true });
const page = await context.newPage();

async function waitForPreview() {
  await page.waitForFunction(() =>
    document.querySelector("#status")?.textContent?.includes("Preview ready."),
  );
}

async function download(name) {
  const event = page.waitForEvent("download");
  await page.locator("#export").click();
  const result = await event;
  const target = path.join(downloads, name);
  await result.saveAs(target);
}

try {
  await mkdir(downloads, { recursive: true });

  await page.setViewportSize({ width: 1680, height: 1000 });
  await page.goto(url, { waitUntil: "networkidle" });
  await page
    .locator("#language option[value='zh-Hans']")
    .waitFor({ state: "attached" });
  const wide = await page.locator(".reader-shell").boundingBox();
  assert(wide && wide.width > 900, "the desktop reader must use a wide layout");
  assert(wide && wide.width <= 1680, "the reader must stay within the viewport");

  await page.locator("#sample").click();
  await waitForPreview();
  await page.locator("#density").selectOption("dense");
  await waitForPreview();
  await page
    .locator("#advanced-provider option[value='openai']")
    .waitFor({ state: "attached" });
  await page.locator("#advanced-provider").selectOption("openai");
  await page.locator("#hint-type").selectOption("translate");
  await page.locator("#language").selectOption("ar");
  await page.locator("#placement").selectOption("above");
  await waitForPreview();
  await expectVisible(page, "#comparison");
  await download("sample-above.epub");

  const checkbox = page.locator("#advanced-enabled");
  assert.equal(
    await checkbox.isDisabled(),
    true,
    "an unconfigured provider must not enable Advanced consent",
  );
  assert.equal(
    await page.locator("#language").isDisabled(),
    false,
    "the target-language preference must not require an Advanced route",
  );

  await page.locator("#advanced-provider").selectOption("lmstudio");
  await page
    .locator("#advanced-model option[value='stub-model']")
    .waitFor({ state: "attached" });
  await page.locator("#hint-type").selectOption("define");
  await waitForPreview();
  await page.locator("#advanced-enabled").check();
  await waitForPreview();
  await expectVisible(page, "#advanced-preview");
  await page.locator("#advanced-preview").click();
  await page.waitForFunction(() =>
    document.querySelector("#status")?.textContent?.includes("Advanced preview ready."),
  );
  await page.locator("#after").getByText("water current").first().waitFor();
  await download("sample-advanced.epub");

  await page.setViewportSize({ width: 390, height: 844 });
  const source = await page.locator(".reader-source").boundingBox();
  const settings = await page.locator(".reader-settings").boundingBox();
  assert(
    source && settings && settings.y > source.y,
    "small screens must stack controls",
  );

  await page.locator("#book").setInputFiles(fixture);
  await waitForPreview();
  await page.locator("#advanced-enabled").uncheck();
  await waitForPreview();
  await page.locator("#placement").selectOption("beside");
  await waitForPreview();
  await download("uploaded-beside.epub");
} finally {
  await context.close();
  await browser.close();
}

async function expectVisible(target, selector) {
  await target.locator(selector).waitFor({ state: "visible" });
}
