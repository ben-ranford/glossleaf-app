import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";
import path from "node:path";
import process from "node:process";
import { chromium, webkit } from "playwright";

const [url, fixture, downloads, engine = "chromium", mode] = process.argv.slice(2);
if (
  !url ||
  !fixture ||
  !downloads ||
  !["chromium", "webkit"].includes(engine) ||
  (mode !== undefined && mode !== "--sample-only")
) {
  throw new Error(
    "Usage: node scripts/e2e_browser.mjs URL FIXTURE DOWNLOADS [chromium|webkit] [--sample-only]",
  );
}

const browser = await { chromium, webkit }[engine].launch({ headless: true });
const context = await browser.newContext({ acceptDownloads: true });
const page = await context.newPage();
const forwardTab =
  engine === "webkit" && process.platform === "darwin" ? "Alt+Tab" : "Tab";
const previewEndpoint = "**/api/books/*/preview";

function nextPreviewRequest() {
  return page.waitForRequest((request) => request.url().endsWith("/preview"));
}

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

function assertLayoutPair(boxes, stacked, clientWidth, label) {
  const tolerance = 1;
  const measured = `${label}: ${JSON.stringify(boxes)}`;
  for (const box of boxes) {
    assert(
      box &&
        box.width >= 120 &&
        box.height > 0 &&
        box.left >= -tolerance &&
        box.right <= clientWidth + tolerance,
      `${measured} must be usable within the ${clientWidth}px page`,
    );
  }
  const [first, second] = boxes;
  if (stacked) {
    assert(
      Math.abs(second.left - first.left) <= tolerance &&
        Math.abs(second.right - first.right) <= tolerance &&
        second.top >= first.bottom - tolerance,
      `${measured} must stack in reading order`,
    );
  } else {
    assert(
      Math.abs(second.top - first.top) <= tolerance &&
        second.left >= first.right - tolerance,
      `${measured} must sit side by side in reading order`,
    );
  }
}

async function checkResponsiveLayout() {
  const original = page.viewportSize();
  assert(original);
  await expectVisible(page, "#comparison");
  const cases = [
    { width: 480, stackFields: true, stackReader: true },
    { width: 481, stackFields: false, stackReader: true },
    { width: 800, stackFields: false, stackReader: true },
    { width: 801, stackFields: false, stackReader: false },
  ];
  try {
    for (const expected of cases) {
      const { width, stackFields, stackReader } = expected;
      await page.setViewportSize({ width, height: original.height });
      const layout = await page.evaluate(async () => {
        await document.fonts.ready;
        await new Promise((resolve) =>
          requestAnimationFrame(() => requestAnimationFrame(resolve)),
        );
        function measure(selector) {
          const box = document.querySelector(selector)?.getBoundingClientRect();
          if (!box) {
            return null;
          }
          const { left, right, top, bottom, width, height } = box;
          return { left, right, top, bottom, width, height };
        }
        const { clientWidth, scrollWidth } = document.documentElement;
        return {
          width: innerWidth,
          stackFields: matchMedia("(max-width: 480px)").matches,
          stackReader: matchMedia("(max-width: 800px)").matches,
          clientWidth,
          scrollWidth,
          fields: ["label:has(> #density)", "label:has(> #reading-level)"].map(
            measure,
          ),
          reader: [".reader-source", ".reader-settings"].map(measure),
          comparison: ["article:has(> #before)", "article:has(> #after)"].map(
            measure,
          ),
        };
      });
      const label = `${engine} at ${width}px`;
      assert.deepEqual(
        {
          width: layout.width,
          stackFields: layout.stackFields,
          stackReader: layout.stackReader,
        },
        expected,
        `${label} media queries`,
      );
      assert.equal(
        layout.scrollWidth,
        layout.clientWidth,
        `${label} horizontal overflow`,
      );
      const pairs = [
        ["settings fields", layout.fields, stackFields],
        ["reader panels", layout.reader, stackReader],
        ["comparison", layout.comparison, stackReader],
      ];
      for (const [name, boxes, stacked] of pairs) {
        assertLayoutPair(boxes, stacked, layout.clientWidth, `${label} ${name}`);
      }
      console.log(`${label} layout passed`);
    }
  } finally {
    await page.setViewportSize(original);
  }
}

async function recoverSettingsPreview() {
  let failRefresh;
  const pending = new Promise((resolve) => {
    failRefresh = resolve;
  });
  await page.route(
    previewEndpoint,
    async (route) => {
      await pending;
      await route.fulfill({ status: 503, json: { error: "Preview unavailable." } });
    },
    { times: 1 },
  );
  const request = nextPreviewRequest();
  const density = page.locator("#density");
  const comparison = page.locator("#comparison");
  const exportButton = page.locator("#export");
  assert.equal(await comparison.isVisible(), true);
  assert.equal(await exportButton.isVisible(), true);
  try {
    await density.focus();
    await density.selectOption("standard");
    await request;
    assert.equal(
      await comparison.isVisible(),
      false,
      "comparison hidden while refreshing",
    );
    assert.equal(
      await exportButton.isVisible(),
      false,
      "export hidden while refreshing",
    );
  } finally {
    failRefresh();
  }
  const retry = page.locator("#retry");
  await retry.waitFor({ state: "visible" });
  assert.match(await page.locator("#status").textContent(), /Preview unavailable/);
  assert.equal(await comparison.isVisible(), false, "comparison hidden after failure");
  assert.equal(await exportButton.isVisible(), false, "export hidden after failure");
  await expectFocused("#density");

  const retriedRequest = nextPreviewRequest();
  const retriedResponse = page.waitForResponse((response) =>
    response.url().endsWith("/preview") && response.ok(),
  );
  await retry.focus();
  await page.keyboard.press("Enter");
  assert.equal((await retriedRequest).postDataJSON().density, "standard");
  const { revision } = await (await retriedResponse).json();
  assert.ok(revision, "Retry returned a preview revision");
  await waitForPreview();
  await expectFocused("#comparison-heading");
  await comparison.waitFor({ state: "visible" });
  const exportRequest = page.waitForRequest((request) =>
    request.url().endsWith("/export"),
  );
  await download("sample-preview-retried.epub");
  assert.equal((await exportRequest).postDataJSON().revision, revision);
}

async function run() {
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
  if (mode === "--sample-only") {
    return;
  }
  await checkResponsiveLayout();
  await recoverSettingsPreview();

  // Leave the sample request pending while keyboard navigation moves elsewhere.
  let finishPreview;
  const pendingPreview = new Promise((resolve) => {
    finishPreview = resolve;
  });
  await page.route(
    previewEndpoint,
    async (route) => {
      await pendingPreview;
      await route.continue();
    },
    { times: 1 },
  );
  const request = nextPreviewRequest();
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
}

try {
  await run();
} finally {
  await context.close();
  await browser.close();
}

async function expectVisible(target, selector) {
  await target.locator(selector).waitFor({ state: "visible" });
}
