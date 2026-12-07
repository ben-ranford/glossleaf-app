import { readFile } from "node:fs/promises";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

function response(body, status = 200) {
  return new Response(body instanceof Blob ? body : JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

async function settle() {
  for (let count = 0; count < 4; count += 1) {
    await new Promise((resolve) => setTimeout(resolve, 0));
  }
}

async function load(
  queue,
  prepare = () => {},
  catalogue = undefined,
  providers = undefined,
) {
  vi.resetModules();
  document.body.innerHTML = await readFile("src/glossleaf/static/index.html", "utf8");
  prepare();
  globalThis.fetch = vi.fn((url) => {
    if (url === "/api/locales") {
      return Promise.resolve(
        catalogue ??
          response({
            locales: [
              { tag: "en", autonym: "English", direction: "ltr", offline: true },
              { tag: "ar", autonym: "العربية", direction: "rtl", offline: true },
            ],
            pronunciation_languages: [
              { tag: "zh", label: "Mandarin Chinese (pinyin)" },
              { tag: "ko", label: "Korean (romanization)" },
            ],
          }),
      );
    }
    if (url === "/api/providers") {
      return Promise.resolve(
        providers ??
          response({
            providers: [{ id: "openrouter", label: "OpenRouter", configured: true }],
          }),
      );
    }
    const next = queue.shift();
    return typeof next === "function" ? next() : Promise.resolve(next);
  });
  URL.createObjectURL = vi.fn(() => "blob:test");
  URL.revokeObjectURL = vi.fn();
  await import("../../src/glossleaf/static/reader.js");
}

function chooseSample() {
  document.querySelector("#sample").click();
}

describe("reader page", () => {
  beforeEach(() => vi.resetModules());
  afterEach(() => vi.restoreAllMocks());

  it("runs the sample preview with semantic ruby", async () => {
    await load([
      response({ id: "sample" }),
      response({
        before: "A swirl",
        after: [{ text: "A " }, { text: "swirl", hint: "round water motion" }],
        count: 1,
        revision: "one",
      }),
    ]);
    chooseSample();
    await settle();
    expect(fetch).toHaveBeenCalledTimes(4);
    expect(document.querySelector("ruby")?.textContent).toBe("swirlround water motion");
    expect(document.querySelector("rt")?.textContent).toBe("round water motion");
    expect(document.querySelector("#export").hidden).toBe(false);
    expect(document.activeElement).toBe(document.querySelector("#comparison-heading"));
  });

  it("renders beside hints and does not offer empty-plan output", async () => {
    await load([
      response({ id: "sample" }),
      response({
        before: "Plain text",
        after: [],
        count: 0,
        revision: "none",
        message:
          "No words qualified for hints. Check the reading level and your known words.",
      }),
      response({
        before: "A swirl",
        after: [{ text: "A " }, { text: "swirl", hint: "round water motion" }],
        count: 1,
        revision: "one",
      }),
    ]);
    document.querySelector("#placement").value = "beside";
    chooseSample();
    await settle();
    expect(document.querySelector("#export").hidden).toBe(true);
    expect(document.querySelector("#comparison").hidden).toBe(true);
    expect(document.querySelector("#status").textContent).toContain("reading level");
    const placement = document.querySelector("#placement");
    expect(document.activeElement).toBe(placement);
    placement.dispatchEvent(new Event("change", { bubbles: true }));
    await settle();
    expect(document.activeElement).toBe(placement);
    expect(document.querySelector(".glossleaf-hint")?.textContent).toBe(
      " (round water motion)",
    );
  });

  it.each([
    ["focus moves", () => document.querySelector("summary").focus()],
    [
      "the reader presses Page Down",
      () =>
        document.activeElement.dispatchEvent(
          new KeyboardEvent("keydown", { key: "PageDown", bubbles: true }),
        ),
    ],
    [
      "the reader uses the wheel",
      () => document.dispatchEvent(new WheelEvent("wheel", { deltaY: 250 })),
    ],
  ])("keeps focus during a delayed source preview when %s", async (_, navigate) => {
    let finishPreview;
    const pending = new Promise((resolve) => {
      finishPreview = resolve;
    });
    await load([response({ id: "sample" }), pending]);
    const sample = document.querySelector("#sample");
    sample.focus();
    chooseSample();
    await settle();
    navigate();
    const lastFocus = document.activeElement;

    finishPreview(
      response({
        before: "A swirl",
        after: [{ text: "swirl", hint: "round water motion" }],
        count: 1,
        revision: "one",
      }),
    );
    await settle();
    expect(document.querySelector("#comparison").hidden).toBe(false);
    expect(document.activeElement).toBe(lastFocus);
  });

  it("focuses a source preview after an explicit retry", async () => {
    await load([
      response({ id: "sample" }),
      response({ error: "Preview unavailable." }, 503),
      response({
        before: "A swirl",
        after: [{ text: "swirl", hint: "round water motion" }],
        count: 1,
        revision: "one",
      }),
    ]);
    chooseSample();
    await settle();
    const retry = document.querySelector("#retry");
    expect(document.activeElement).toBe(retry);
    expect(document.querySelector("#export").hidden).toBe(true);

    retry.click();
    await settle();
    expect(document.activeElement).toBe(document.querySelector("#comparison-heading"));
    expect(document.querySelector("#export").hidden).toBe(false);
  });

  it("hides the old comparison during a failed settings refresh and its retry", async () => {
    let finishRefresh;
    let finishRetry;
    await load([
      response({ id: "sample" }),
      response({
        before: "Old text",
        after: [{ text: "Old text", hint: "old hint" }],
        count: 1,
        revision: "old",
      }),
      new Promise((resolve) => (finishRefresh = resolve)),
      new Promise((resolve) => (finishRetry = resolve)),
    ]);
    chooseSample();
    await settle();
    const comparison = document.querySelector("#comparison");
    const exportButton = document.querySelector("#export");
    expect(comparison.hidden).toBe(false);
    expect(exportButton.hidden).toBe(false);

    const placement = document.querySelector("#placement");
    placement.focus();
    placement.value = "beside";
    placement.dispatchEvent(new Event("change", { bubbles: true }));
    expect(comparison.hidden).toBe(true);
    expect(exportButton.hidden).toBe(true);
    finishRefresh(response({ error: "Preview unavailable." }, 503));
    await settle();
    expect(document.activeElement).toBe(placement);
    expect(comparison.hidden).toBe(true);
    expect(exportButton.hidden).toBe(true);

    const retry = document.querySelector("#retry");
    expect(retry.hidden).toBe(false);
    retry.focus();
    retry.click();
    expect(placement.disabled).toBe(true);
    expect(comparison.hidden).toBe(true);
    expect(exportButton.hidden).toBe(true);
    expect(JSON.parse(fetch.mock.calls.at(-1)[1].body)).toMatchObject({
      placement: "beside",
    });
    const summary = document.querySelector("summary");
    summary.focus();
    finishRetry(
      response({
        before: "Current text",
        after: [{ text: "Current text", hint: "current hint" }],
        count: 1,
        revision: "current",
      }),
    );
    await settle();
    expect(document.activeElement).toBe(summary);
    expect(comparison.textContent).toContain("current hint");
    expect(comparison.textContent).not.toContain("old hint");
    expect(comparison.hidden).toBe(false);
    expect(exportButton.hidden).toBe(false);
  });

  it("loads the shared catalogue and keeps a target language for definitions", async () => {
    await load([
      response({ id: "sample" }),
      response({
        before: "A swirl",
        after: [{ text: "A " }, { text: "swirl", hint: "دوامة" }],
        count: 1,
        revision: "one",
      }),
    ]);
    await settle();
    const language = document.querySelector("#language");
    const hintType = document.querySelector("#hint-type");
    expect(language.options).toHaveLength(2);
    expect(language.disabled).toBe(false);
    language.value = "ar";
    hintType.value = "translate";
    document.querySelector("#settings").dispatchEvent(new Event("change"));
    await settle();
    expect(document.querySelector("#reading-level").value).toBe("A1");
    expect(language.disabled).toBe(false);
    chooseSample();
    await settle();
    const settings = JSON.parse(fetch.mock.calls.at(-1)[1].body);
    expect(settings).toMatchObject({
      schema_version: 2,
      reading_level: "A1",
      hint_type: "translate",
      language: "ar",
    });
    expect(document.querySelector("rt")?.lang).toBe("ar");
    expect(document.querySelector("rt")?.dir).toBe("rtl");
    hintType.value = "define";
    document.querySelector("#settings").dispatchEvent(new Event("change"));
    await settle();
    expect(language.value).toBe("ar");
    expect(document.querySelector("#language-help").textContent).toContain(
      "Define uses English",
    );
  });

  it("previews and exports pronunciation with the language and placement selected", async () => {
    const pronunciation = {
      before: "我学中文。",
      after: [{ text: "我学" }, { text: "中文", hint: "zhōng wén" }, { text: "。" }],
      count: 1,
      source_language: "zh",
      language: "zh-Latn-pinyin",
    };
    await load([
      response({ id: "book" }, 201),
      response({ ...pronunciation, revision: "auto" }),
      response({ ...pronunciation, revision: "mandarin" }),
      response({ ...pronunciation, revision: "beside" }),
      response(new Blob(["epub"])),
    ]);
    await settle();
    const hintType = document.querySelector("#hint-type");
    const level = document.querySelector("#reading-level");
    const consent = document.querySelector("#advanced-enabled");
    level.value = "B2";
    consent.checked = true;
    hintType.value = "pronunciation";
    hintType.dispatchEvent(new Event("change", { bubbles: true }));
    await settle();
    expect(level.value).toBe("B2");
    expect(consent.checked).toBe(false);
    expect(document.getElementById("reading-level-field").hidden).toBe(true);
    expect(document.getElementById("language-field").hidden).toBe(true);
    expect(document.getElementById("source-language-field").hidden).toBe(false);
    expect(document.getElementById("advanced-options").hidden).toBe(true);

    const book = document.querySelector("#book");
    Object.defineProperty(book, "files", {
      value: [new File(["epub"], "Mandarin.epub", { type: "application/epub+zip" })],
    });
    book.dispatchEvent(new Event("change"));
    await settle();
    const source = document.getElementById("source-language");
    expect(Array.from(source.options, (option) => option.value)).toEqual([
      "",
      "zh",
      "ko",
    ]);
    expect(JSON.parse(fetch.mock.calls.at(-1)[1].body)).toEqual({
      schema_version: 2,
      hint_type: "pronunciation",
      placement: "above",
      density: "unlimited",
      known_words: [],
    });
    expect(document.querySelector("#before").lang).toBe("zh");
    expect(document.querySelector("#after").lang).toBe("zh");
    expect(document.querySelector("rt").lang).toBe("zh-Latn-pinyin");
    expect(document.querySelector("ruby").textContent).toBe("中文zhōng wén");

    source.value = "zh";
    source.dispatchEvent(new Event("change", { bubbles: true }));
    await settle();
    expect(JSON.parse(fetch.mock.calls.at(-1)[1].body).source_language).toBe("zh");

    const placement = document.getElementById("placement");
    placement.value = "beside";
    placement.dispatchEvent(new Event("change", { bubbles: true }));
    await settle();
    const hint = document.querySelector("#after .glossleaf-hint");
    expect(hint.textContent).toBe(" (zhōng wén)");
    expect(hint.lang).toBe("zh-Latn-pinyin");
    expect(document.getElementById("export").hidden).toBe(false);
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    document.getElementById("export").click();
    await settle();
    expect(JSON.parse(fetch.mock.calls.at(-1)[1].body)).toEqual({ revision: "beside" });
    expect(fetch.mock.calls.some(([url]) => url.endsWith("/advanced"))).toBe(false);
  });

  it("keeps Advanced resolution behind a separate consented action", async () => {
    await load([
      response({ id: "sample" }),
      response({
        before: "A swirl",
        after: [{ text: "A " }, { text: "swirl", hint: "دوامة" }],
        count: 1,
        revision: "local",
      }),
      response({
        before: "A swirl",
        after: [{ text: "A " }, { text: "swirl", hint: "context دوامة" }],
        count: 2,
        revision: "advanced",
        advanced: { omission_reasons: { unavailable_or_invalid: 1 } },
      }),
      response({ error: "Configured route unavailable." }, 503),
      response({
        before: "",
        after: [],
        count: 0,
        revision: "empty",
        advanced: {
          omission_reasons: { provider_skipped: 3, added_later: 1, selection_limit: 0 },
        },
      }),
    ]);
    await settle();
    document.querySelector("#advanced-preview").click();
    await settle();
    expect(document.querySelector("#status").textContent).toContain("Refresh");
    document.querySelector("#reading-level").value = "A1";
    document.querySelector("#hint-type").value = "translate";
    document.querySelector("#language").value = "ar";
    document.querySelector("#advanced-enabled").checked = true;
    chooseSample();
    await settle();
    const previewCall = fetch.mock.calls.at(-1);
    expect(previewCall[0]).toBe("/api/books/sample/preview");
    expect(JSON.parse(previewCall[1].body)).toMatchObject({
      schema_version: 3,
      hint_type: "translate",
      language: "ar",
      advanced: { enabled: true, provider: "openrouter" },
    });
    expect(fetch.mock.calls.some(([url]) => url.endsWith("/advanced"))).toBe(false);
    expect(document.querySelector("#advanced-preview").hidden).toBe(false);
    expect(document.querySelector("#export").hidden).toBe(true);

    document.querySelector("#advanced-preview").click();
    await settle();
    const advancedCall = fetch.mock.calls.at(-1);
    expect(advancedCall[0]).toBe("/api/books/sample/advanced");
    expect(JSON.parse(advancedCall[1].body)).toEqual({ revision: "local" });
    expect(document.querySelector("#status").textContent).toContain(
      "Advanced preview ready",
    );
    expect(document.querySelector("#status").textContent).toContain(
      "Missing or invalid hints: 1",
    );

    document.querySelector("#advanced-preview").click();
    await settle();
    expect(document.querySelector("#status").textContent).toContain(
      "Configured route unavailable",
    );

    document.querySelector("#advanced-preview").click();
    await settle();
    expect(document.querySelector("#status").textContent).toContain(
      "No Advanced hints qualified",
    );
    expect(document.querySelector("#status").textContent).toContain(
      "The provider skipped hints: 3",
    );
    expect(document.querySelector("#status").textContent).toContain("Hints omitted: 1");
  });

  it("does not offer unconfigured Advanced routes", async () => {
    await load([], () => {}, undefined, response({ providers: [] }));
    await settle();
    expect(document.querySelector("#advanced-provider").disabled).toBe(false);
    expect(document.querySelector("#advanced-enabled").disabled).toBe(true);
    expect(document.querySelector("#advanced-help").textContent).toContain(
      "Set up the selected provider",
    );

    await load([], () => {}, undefined, response({ invalid: true }));
    await settle();
    expect(document.querySelector("#advanced-help").textContent).toContain(
      "could not be read",
    );
  });

  it("allows provider and language selection without Advanced consent", async () => {
    await load(
      [],
      () => {},
      undefined,
      response({
        providers: [
          { id: "openai", label: "OpenAI", configured: false },
          { id: "anthropic", label: "Anthropic", configured: false },
        ],
      }),
    );
    await settle();
    const route = document.querySelector("#advanced-provider");
    const target = document.querySelector("#language");
    const consent = document.querySelector("#advanced-enabled");
    expect(route.disabled).toBe(false);
    expect(consent.disabled).toBe(true);
    expect(target.disabled).toBe(false);
    route.value = "anthropic";
    route.dispatchEvent(new Event("change", { bubbles: true }));
    target.value = "ar";
    target.dispatchEvent(new Event("change", { bubbles: true }));
    expect(route.value).toBe("anthropic");
    expect(target.value).toBe("ar");
    expect(consent.checked).toBe(false);
    expect(fetch.mock.calls.map(([url]) => url)).toEqual([
      "/api/locales",
      "/api/providers",
    ]);
  });

  it("describes LM Studio as a local route", async () => {
    await load(
      [response({ models: ["local-reader"] })],
      () => {},
      undefined,
      response({
        providers: [{ id: "lmstudio", label: "LM Studio", configured: true }],
      }),
    );
    await settle();
    expect(document.querySelector("#advanced-help").textContent).toContain(
      "configured LM Studio server",
    );
    expect(document.querySelector("#advanced-model").value).toBe("local-reader");
    expect(fetch.mock.calls.map(([url]) => url)).toContain("/api/lmstudio/models");
  });

  it("reads local models only after LM Studio is selected", async () => {
    await load(
      [response({ models: ["local-reader"] })],
      () => {},
      undefined,
      response({
        providers: [
          { id: "openrouter", label: "OpenRouter", configured: true },
          { id: "lmstudio", label: "LM Studio", configured: true },
        ],
      }),
    );
    await settle();
    expect(fetch.mock.calls.map(([url]) => url)).not.toContain("/api/lmstudio/models");

    document.querySelector("#advanced-provider").value = "lmstudio";
    document.querySelector("#settings").dispatchEvent(new Event("change"));
    await settle();
    document.querySelector("#advanced-enabled").click();
    await settle();
    expect(fetch.mock.calls.map(([url]) => url)).toContain("/api/lmstudio/models");
    expect(document.querySelector("#advanced-model").value).toBe("local-reader");
    expect(document.querySelector("#reading-level").value).toBe("A1");
  });

  it("retries an unavailable or empty local model list", async () => {
    await load(
      [
        response({ error: "LM Studio is unavailable." }, 503),
        response({ models: [] }),
        response({ models: [1] }),
        response({ models: ["local-reader"] }),
      ],
      () => {},
      undefined,
      response({
        providers: [{ id: "lmstudio", label: "LM Studio", configured: true }],
      }),
    );
    await settle();
    expect(document.querySelector("#advanced-model-help").textContent).toContain(
      "unavailable",
    );
    expect(document.querySelector("#advanced-model-retry").hidden).toBe(false);

    document.querySelector("#advanced-model-retry").click();
    await settle();
    expect(document.querySelector("#advanced-model-help").textContent).toContain(
      "No text-generation models",
    );
    expect(document.querySelector("#advanced-model-retry").hidden).toBe(false);

    document.querySelector("#advanced-model-retry").click();
    await settle();
    expect(document.querySelector("#advanced-model-help").textContent).toContain(
      "could not be read",
    );
    expect(document.querySelector("#advanced-model-retry").hidden).toBe(false);

    document.querySelector("#advanced-model-retry").click();
    await settle();
    expect(document.querySelector("#advanced-model").value).toBe("local-reader");
    expect(document.querySelector("#advanced-model-retry").hidden).toBe(true);
  });

  it("waits for a local model before enabling or refreshing Advanced hints", async () => {
    await load(
      [
        response({ models: [] }),
        response({ id: "sample" }),
        response({
          before: "A swirl",
          after: [{ text: "A " }, { text: "swirl", hint: "water motion" }],
          count: 1,
          revision: "initial",
        }),
        response({
          models: ["local-reader"],
        }),
        response({
          before: "A swirl",
          after: [{ text: "A " }, { text: "swirl", hint: "water motion" }],
          count: 1,
          revision: "with-model",
        }),
      ],
      () => {},
      undefined,
      response({
        providers: [{ id: "lmstudio", label: "LM Studio", configured: true }],
      }),
    );
    await settle();
    chooseSample();
    await settle();
    document.querySelector("#advanced-enabled").click();
    await settle();
    expect(document.querySelector("#advanced-preview").hidden).toBe(true);
    expect(
      fetch.mock.calls.filter(([url]) => url === "/api/books/sample/preview"),
    ).toHaveLength(1);
    document.querySelector("#advanced-preview").click();
    await settle();
    expect(document.querySelector("#status").textContent).toContain(
      "Refresh a consenting preview",
    );

    document.querySelector("#advanced-model-retry").click();
    await settle();
    const previewCall = fetch.mock.calls.at(-1);
    expect(previewCall[0]).toBe("/api/books/sample/preview");
    expect(JSON.parse(previewCall[1].body)).toMatchObject({
      advanced: { provider: "lmstudio", model: "local-reader" },
    });
    expect(document.querySelector("#advanced-preview").hidden).toBe(false);
  });

  it("keeps basic previews available when no local model is loaded", async () => {
    await load(
      [
        response({ models: [] }),
        response({ id: "sample" }),
        response({
          before: "A swirl",
          after: [{ text: "A " }, { text: "swirl", hint: "water motion" }],
          count: 1,
          revision: "initial",
        }),
        response({
          before: "A swirl",
          after: [{ text: "A " }, { text: "swirl", hint: "water motion" }],
          count: 1,
          revision: "changed",
        }),
      ],
      () => {},
      undefined,
      response({
        providers: [{ id: "lmstudio", label: "LM Studio", configured: true }],
      }),
    );
    await settle();
    chooseSample();
    await settle();
    document.querySelector("#placement").value = "beside";
    document.querySelector("#settings").dispatchEvent(new Event("change"));
    await settle();
    const previewCall = fetch.mock.calls.at(-1);
    expect(previewCall[0]).toBe("/api/books/sample/preview");
    expect(JSON.parse(previewCall[1].body)).toMatchObject({
      placement: "beside",
    });
    expect(document.querySelector("#export").hidden).toBe(false);
  });

  it("rebuilds an Advanced preview after delayed startup model discovery", async () => {
    let finishModels;
    await load(
      [
        () =>
          new Promise((resolve) => {
            finishModels = resolve;
          }),
        response({ id: "sample" }),
        response({
          before: "A swirl",
          after: [{ text: "A " }, { text: "swirl", hint: "water motion" }],
          count: 1,
          revision: "basic",
        }),
        response({
          before: "A swirl",
          after: [{ text: "A " }, { text: "swirl", hint: "water motion" }],
          count: 1,
          revision: "advanced",
        }),
      ],
      () => {},
      undefined,
      response({
        providers: [{ id: "lmstudio", label: "LM Studio", configured: true }],
      }),
    );
    await settle();
    chooseSample();
    await settle();
    expect(document.querySelector("#export").hidden).toBe(false);

    document.querySelector("#advanced-enabled").checked = true;
    document.querySelector("#settings").dispatchEvent(new Event("change"));
    await settle();
    expect(document.querySelector("#export").hidden).toBe(true);
    expect(document.querySelector("#comparison").hidden).toBe(true);
    expect(
      fetch.mock.calls.filter(([url]) => url === "/api/books/sample/preview"),
    ).toHaveLength(1);

    finishModels(response({ models: ["local-reader"] }));
    await settle();
    const previewCall = fetch.mock.calls.at(-1);
    expect(previewCall[0]).toBe("/api/books/sample/preview");
    expect(JSON.parse(previewCall[1].body)).toMatchObject({
      advanced: { provider: "lmstudio", model: "local-reader" },
    });
    expect(document.querySelector("#export").hidden).toBe(true);
  });

  it("queues a delayed model refresh behind an active basic preview", async () => {
    let finishModels;
    let finishBasic;
    await load(
      [
        () =>
          new Promise((resolve) => {
            finishModels = resolve;
          }),
        response({ id: "sample" }),
        () =>
          new Promise((resolve) => {
            finishBasic = resolve;
          }),
        response({
          before: "A swirl",
          after: [{ text: "A " }, { text: "swirl", hint: "water motion" }],
          count: 1,
          revision: "advanced",
        }),
      ],
      () => {},
      undefined,
      response({
        providers: [{ id: "lmstudio", label: "LM Studio", configured: true }],
      }),
    );
    await settle();
    chooseSample();
    await settle();
    document.querySelector("#reading-level").value = "A1";
    document.querySelector("#advanced-enabled").checked = true;
    finishModels(response({ models: ["local-reader"] }));
    await settle();
    finishBasic(
      response({
        before: "A swirl",
        after: [{ text: "A " }, { text: "swirl", hint: "water motion" }],
        count: 1,
        revision: "basic",
      }),
    );
    await settle();
    const previewCall = fetch.mock.calls.at(-1);
    expect(previewCall[0]).toBe("/api/books/sample/preview");
    expect(JSON.parse(previewCall[1].body)).toMatchObject({
      advanced: { provider: "lmstudio", model: "local-reader" },
    });
  });

  it("does not apply a late model response after changing routes", async () => {
    let finish;
    await load(
      [
        () =>
          new Promise((resolve) => {
            finish = resolve;
          }),
      ],
      () => {},
      undefined,
      response({
        providers: [
          { id: "openrouter", label: "OpenRouter", configured: true },
          { id: "lmstudio", label: "LM Studio", configured: true },
        ],
      }),
    );
    await settle();
    document.querySelector("#advanced-enabled").checked = true;
    document.querySelector("#advanced-provider").value = "lmstudio";
    document.querySelector("#settings").dispatchEvent(new Event("change"));
    await settle();
    document.querySelector("#advanced-provider").value = "openrouter";
    document.querySelector("#settings").dispatchEvent(new Event("change"));
    document
      .querySelector("#advanced-model-retry")
      .dispatchEvent(new MouseEvent("click"));
    finish(response({ models: ["late-model"] }));
    await settle();
    document
      .querySelector("#advanced-model-retry")
      .dispatchEvent(new MouseEvent("click"));
    await settle();
    expect(document.querySelector("#advanced-provider").value).toBe("openrouter");
    expect(document.querySelector("#advanced-model").value).not.toBe("late-model");
  });

  it("offers Advanced discovery when the local plan has no hints", async () => {
    await load([
      response({ id: "sample" }),
      response({
        before: "",
        after: [],
        count: 0,
        revision: "local-empty",
        message: "No words qualified for hints.",
      }),
      response({
        before: "An idiom",
        after: [{ text: "An " }, { text: "idiom", hint: "new hint" }],
        count: 1,
        revision: "discovered",
      }),
    ]);
    await settle();
    document.querySelector("#reading-level").value = "A1";
    document.querySelector("#advanced-enabled").checked = true;
    document.querySelector("#colloquialisms").checked = true;
    chooseSample();
    await settle();
    expect(document.querySelector("#advanced-preview").hidden).toBe(false);
    expect(document.querySelector("#export").hidden).toBe(true);

    document.querySelector("#advanced-preview").click();
    await settle();
    expect(document.querySelector("#export").hidden).toBe(false);
  });

  it("keeps the selected configured route when the route list loads", async () => {
    await load([], () => {
      document.querySelector("#advanced-provider option").value = "openrouter";
    });
    await settle();
    expect(document.querySelector("#advanced-provider").value).toBe("openrouter");
  });

  it("shows the configured-provider path and handles a bad catalogue", async () => {
    await load(
      [
        response({ id: "sample" }),
        response({
          before: "A swirl",
          after: [{ text: "A " }, { text: "swirl", hint: "water motion" }],
          count: 1,
          revision: "one",
        }),
        response({
          before: "A swirl",
          after: [{ text: "A " }, { text: "swirl", hint: "water motion" }],
          count: 1,
          revision: "two",
        }),
      ],
      () => {},
      response({ locales: [], pronunciation_languages: [] }),
    );
    await settle();
    document.querySelector("#hint-type").value = "translate";
    document.querySelector("#placement").value = "above";
    document.querySelector("#settings").dispatchEvent(new Event("change"));
    await settle();
    expect(document.querySelector("#language-help").textContent).toContain(
      "configured Advanced mode",
    );
    chooseSample();
    await settle();
    expect(document.querySelector("rt")?.lang).toBe("en");
    expect(document.querySelector("rt")?.dir).toBe("ltr");
    document.querySelector("#placement").value = "beside";
    document.querySelector("#settings").dispatchEvent(new Event("change"));
    await settle();
    expect(document.querySelector(".glossleaf-hint")?.lang).toBe("en");
    expect(document.querySelector(".glossleaf-hint")?.dir).toBe("ltr");

    await load([], () => {}, response({ invalid: true }));
    await settle();
    expect(document.querySelector("#language-help").textContent).toContain(
      "could not be read",
    );

    await load([], () => {}, response({ error: "Language service unavailable." }, 503));
    await settle();
    expect(document.querySelector("#language-help").textContent).toContain(
      "Language service unavailable",
    );
  });

  it("retries an expired sample with the next request", async () => {
    await load([
      response({ error: "This job expired. Choose the book again." }, 404),
      response({ id: "sample" }),
      response({
        before: "A",
        after: [{ text: "A" }],
        count: 0,
        revision: "two",
      }),
    ]);
    chooseSample();
    await settle();
    expect(document.querySelector("#status").textContent).toContain("expired");
    expect(document.querySelector("#retry").hidden).toBe(false);
    document.querySelector("#retry").click();
    await settle();
    expect(document.querySelector("#book-name").textContent).toBe("Glossleaf sample");
  });

  it("releases a prior job before a dropped replacement", async () => {
    await load([
      response({ id: "old" }),
      response({
        before: "A",
        after: [{ text: "A" }],
        count: 0,
        revision: "one",
      }),
      new Response(null, { status: 204 }),
      response({ id: "new" }),
      response({
        before: "B",
        after: [{ text: "B" }],
        count: 0,
        revision: "two",
      }),
    ]);
    chooseSample();
    await settle();
    const file = new File(["book"], "book.epub", {
      type: "application/epub+zip",
    });
    const event = new Event("drop", { bubbles: true, cancelable: true });
    Object.defineProperty(event, "dataTransfer", { value: { files: [file] } });
    document.querySelector("#drop-zone").dispatchEvent(event);
    await settle();
    expect(fetch.mock.calls).toContainEqual(["/api/books/old", { method: "DELETE" }]);
    expect(document.querySelector("#book-name").textContent).toBe("book.epub");
  });

  it("exports a validated preview through the download button", async () => {
    await load([
      response({ id: "sample" }),
      response({
        before: "A",
        after: [{ text: "A", hint: "letter" }],
        count: 1,
        revision: "one",
      }),
      response(new Blob(["epub"])),
    ]);
    chooseSample();
    await settle();
    document.querySelector("#export").click();
    await settle();
    expect(URL.createObjectURL).toHaveBeenCalled();
    expect(document.querySelector("#status").textContent).toContain(
      "ready to download",
    );
  });

  it("keeps a failed export actionable", async () => {
    await load([
      response({ id: "sample" }),
      response({
        before: "A",
        after: [{ text: "A", hint: "letter" }],
        count: 1,
        revision: "one",
      }),
      response({ error: "Validation failed." }, 422),
    ]);
    chooseSample();
    await settle();
    document.querySelector("#export").click();
    await settle();
    expect(document.querySelector("#status").textContent).toContain(
      "Validation failed",
    );
    expect(document.querySelector("#retry").hidden).toBe(false);
    expect(document.activeElement).toBe(document.querySelector("#retry"));
  });

  it("uses plural preview status for more than one hint", async () => {
    await load([
      response({ id: "sample" }),
      response({
        before: "A",
        after: [{ text: "A", hint: "letter" }],
        count: 2,
        revision: "one",
      }),
    ]);
    chooseSample();
    await settle();
    expect(document.querySelector("#status").textContent).toContain("2 hints");
  });

  it("reports malformed and rejected requests", async () => {
    await load([new Response("not JSON", { status: 500 })]);
    document.querySelector("#settings").dispatchEvent(new Event("change"));
    await settle();
    expect(document.querySelector("#status").textContent).toContain("Choose an EPUB");
    const file = new File(["bad"], "bad.epub", {
      type: "application/epub+zip",
    });
    Object.defineProperty(document.querySelector("#book"), "files", {
      value: [file],
    });
    document.querySelector("#book").dispatchEvent(new Event("change"));
    await settle();
    expect(document.querySelector("#status").textContent).toContain("could not finish");
  });

  it("retries a rejected replacement without revealing the previous export", async () => {
    await load([
      response({ id: "sample" }),
      response({
        before: "A",
        after: [{ text: "A", hint: "letter" }],
        count: 1,
        revision: "one",
      }),
      new Response(null, { status: 204 }),
      response({ error: "Choose a supported EPUB." }, 422),
      response({ error: "Choose a supported EPUB." }, 422),
    ]);
    chooseSample();
    await settle();
    expect(document.querySelector("#export").hidden).toBe(false);
    const file = new File(["bad"], "bad.epub", {
      type: "application/epub+zip",
    });
    Object.defineProperty(document.querySelector("#book"), "files", {
      value: [file],
    });
    document.querySelector("#book").dispatchEvent(new Event("change"));
    await settle();
    expect(document.activeElement).toBe(document.querySelector("#retry"));
    expect(document.querySelector("#export").hidden).toBe(true);
    document.querySelector("#retry").click();
    await settle();
    expect(fetch.mock.calls.filter(([url]) => url === "/api/books")).toHaveLength(2);
    expect(document.querySelector("#comparison").hidden).toBe(true);
    expect(document.querySelector("#export").hidden).toBe(true);
  });

  it("tracks drag state and ignores duplicate actions while busy", async () => {
    let resolveSample;
    const pending = new Promise((resolve) => {
      resolveSample = resolve;
    });
    await load([pending]);
    const zone = document.querySelector("#drop-zone");
    zone.dispatchEvent(new Event("dragover", { cancelable: true }));
    expect(zone.dataset.dragging).toBe("true");
    zone.dispatchEvent(new Event("dragleave"));
    expect(zone.dataset.dragging).toBeUndefined();
    chooseSample();
    document.querySelector("#sample").dispatchEvent(new Event("click"));
    document.querySelector("#retry").dispatchEvent(new Event("click"));
    await settle();
    expect(fetch).toHaveBeenCalledTimes(3);
    resolveSample(response({ id: "sample" }));
    await settle();
  });

  it("keeps incomplete input and stale export safe", async () => {
    await load([]);
    document.querySelector("#book").dispatchEvent(new Event("change"));
    document.querySelector("#export").click();
    await settle();
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(fetch.mock.calls[0][0]).toBe("/api/locales");
    expect(document.querySelector("#status").textContent).toContain("Refresh");
  });

  it("fails clearly when its shipped book element is absent", async () => {
    await expect(
      load([], () => document.querySelector("#book").remove()),
    ).rejects.toThrow("Missing reader element: book");
  });

  it("fails clearly when its shipped book element has the wrong type", async () => {
    await expect(
      load([], () => {
        const replacement = document.createElement("div");
        replacement.id = "book";
        document.querySelector("#book").replaceWith(replacement);
      }),
    ).rejects.toThrow("Expected a text input: book");
  });

  it("fails clearly when a preview control has the wrong type", async () => {
    await load([response({ id: "sample" })]);
    const replacement = document.createElement("input");
    replacement.id = "placement";
    document.querySelector("#placement").replaceWith(replacement);
    chooseSample();
    await settle();
    expect(document.querySelector("#status").textContent).toContain(
      "Expected a select control: placement",
    );
  });

  it("gives a generic message for a non-Error network failure", async () => {
    await load([() => Promise.reject("offline")]);
    chooseSample();
    await settle();
    expect(document.querySelector("#status").textContent).toContain("could not finish");
  });
});
