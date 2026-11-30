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
const forwardTab =
  engine === "webkit" && process.platform === "darwin" ? "Alt+Tab" : "Tab";

async function waitForPreview() {
  await page.waitForFunction(() =>
    document.querySelector("#status")?.textContent?.includes("Preview ready."),
  );
}

async function download(name, activate = () => page.locator("#export").click()) {
  const event = page.waitForEvent("download");
  await activate();
  const result = await event;
  assert.equal(result.suggestedFilename(), "annotated.epub");
  const target = path.join(downloads, name);
  await result.saveAs(target);
}

async function expectFocused(selector) {
  await page.waitForFunction(
    (target) => document.activeElement?.matches(target),
    selector,
  );
}

async function chooseSampleWithKeyboard() {
  await page.locator("#book").focus();
  await page.keyboard.press(forwardTab);
  await expectFocused("#sample");
  await page.keyboard.press("Enter");
}

async function offlineExport(viewport, name) {
  await page.setViewportSize(viewport);
  await chooseSampleWithKeyboard();
  await waitForPreview();
  await expectFocused("#comparison-heading");
  const positions = await page.evaluate(() => {
    const top = (selector) =>
      Math.round(
        document.querySelector(selector).getBoundingClientRect().top + scrollY,
      );
    return { comparison: top("#comparison"), export: top("#export") };
  });
  console.log(
    `Reader ${viewport.width} × ${viewport.height} ${JSON.stringify(positions)}`,
  );
  for (let count = 0; count < 4; count += 1) {
    await page.keyboard.press(forwardTab);
    if (
      await page
        .locator("#export")
        .evaluate((button) => document.activeElement === button)
    ) {
      break;
    }
  }
  await expectFocused("#export");
  await download(name, () => page.keyboard.press("Enter"));
  await page.waitForFunction(() =>
    document.querySelector("#status")?.textContent?.includes("ready to download"),
  );
}

try {
  await mkdir(downloads, { recursive: true });

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(url, { waitUntil: "networkidle" });
  await page
    .locator("#language option[value='zh-Hans']")
    .waitFor({ state: "attached" });
  const summary = page.locator(".reader-advanced summary");
  const provider = page.locator("#advanced-provider");
  assert.equal(await provider.isVisible(), false, "Advanced settings start closed");
  assert.equal(await page.locator("#comparison").isVisible(), false);
  await offlineExport({ width: 390, height: 844 }, "sample-keyboard-mobile.epub");
  await offlineExport({ width: 1680, height: 1000 }, "sample-keyboard-wide.epub");
  const wide = await page.locator(".reader-shell").boundingBox();
  assert(wide && wide.width > 900, "the desktop reader must use a wide layout");
  assert(wide && wide.width <= 1680, "the reader must stay within the viewport");

  // Leave the sample request pending while keyboard navigation moves elsewhere.
  let finishPreview;
  const pendingPreview = new Promise((resolve) => {
    finishPreview = resolve;
  });
  const previewEndpoint = "**/api/books/*/preview";
  await page.route(
    previewEndpoint,
    async (route) => {
      await pendingPreview;
      await route.continue();
    },
    { times: 1 },
  );
  const request = page.waitForRequest((item) => item.url().endsWith("/preview"));
  try {
    await chooseSampleWithKeyboard();
    await request;
    await summary.focus();
  } finally {
    finishPreview();
  }
  await waitForPreview();
  await expectFocused(".reader-advanced summary");

  await page.locator("#density").focus();
  await page.locator("#density").selectOption("dense");
  await waitForPreview();
  await expectFocused("#density");

  await summary.focus();
  await page.keyboard.press("Enter");
  await provider.waitFor({ state: "visible" });
  await page
    .locator("#advanced-provider option[value='openai']")
    .waitFor({ state: "attached" });
  await provider.selectOption("openai");
  await page.locator("#advanced-model-field").waitFor({ state: "hidden" });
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

  await summary.focus();
  await page.keyboard.press("Enter");
  await provider.waitFor({ state: "hidden" });
  await page.keyboard.press("Enter");
  await provider.waitFor({ state: "visible" });
  assert.equal(await provider.inputValue(), "openai");
  assert.equal(await page.locator("#language").inputValue(), "ar");

  await provider.selectOption("lmstudio");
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
  await expectFocused("#comparison-heading");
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
