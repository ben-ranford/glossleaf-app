import { describeError, revisionMatches, settingsFrom } from "./app.js";

/** @typedef {{text: string, hint?: string}} PreviewPart */
/** @typedef {{before: string, after: PreviewPart[], count: number, revision: string, message?: string, source_language?: string, language?: string, advanced?: {omission_reasons?: Record<string, number>}}} Preview */
/** @typedef {{tag: string, autonym: string, direction: "ltr" | "rtl", offline: boolean}} Locale */
/** @typedef {{tag: string, label: string}} SourceLanguage */
/** @typedef {{id: string, label: string, configured: boolean}} Provider */
/** @typedef {() => Promise<void>} Retry */
/** @typedef {{book: string | null, preview: Preview | null, revision: string | null, retry: Retry | null, busy: boolean, locales: Locale[], providers: Provider[], advancedResolved: boolean, activeProvider: string, lmstudioRequest: number, lmstudioRefreshPending: boolean}} ReaderState */

/** @type {ReaderState} */
const state = {
  book: null,
  preview: null,
  revision: null,
  retry: null,
  busy: false,
  locales: [],
  providers: [],
  advancedResolved: false,
  activeProvider: "",
  lmstudioRequest: 0,
  lmstudioRefreshPending: false,
};

/**
 * @param {string} id
 * @returns {HTMLElement}
 */
const $ = (id) => {
  const element = document.getElementById(id);
  if (element === null) {
    throw new Error(`Missing reader element: ${id}`);
  }
  return element;
};

/**
 * @param {string} id
 * @returns {HTMLInputElement}
 */
function input(id) {
  const element = $(id);
  if (!(element instanceof HTMLInputElement)) {
    throw new Error(`Expected a text input: ${id}`);
  }
  return element;
}

/**
 * @param {string} id
 * @returns {HTMLSelectElement}
 */
function select(id) {
  const element = $(id);
  if (!(element instanceof HTMLSelectElement)) {
    throw new Error(`Expected a select control: ${id}`);
  }
  return element;
}

/** @param {unknown} error */
function errorMessage(error) {
  return error instanceof Error
    ? error.message
    : "The conversion could not finish. Try again.";
}

/** @param {Preview} preview */
function omissionSummary(preview) {
  const reasons = preview.advanced?.omission_reasons;
  if (!reasons || typeof reasons !== "object") {
    return "";
  }
  const entries = Object.entries(reasons).filter(
    ([, count]) => Number.isInteger(count) && count > 0,
  );
  const labels = /** @type {Record<string, string>} */ ({
    provider_skipped: "The provider skipped hints",
    unavailable_or_invalid: "Missing or invalid hints",
    overlapping_or_clipped: "Overlapping hints or hints crossing an excerpt boundary",
    selection_limit: "Selection limit omitted hints",
  });
  return entries.length
    ? ` ${entries
        .map(([reason, count]) => `${labels[reason] ?? "Hints omitted"}: ${count}.`)
        .join(" ")}`
    : "";
}

/** @param {string} text @param {boolean} [failure] */
function message(text, failure = false) {
  $("status").textContent = text;
  $("status").dataset.state = failure ? "failure" : "ready";
  $("retry").hidden = !failure || state.retry === null;
}

function followFocus() {
  const navigation = new AbortController();
  const cancel = () => navigation.abort();
  const options = { signal: navigation.signal };
  document.addEventListener("focusin", cancel, options);
  document.addEventListener("pointerdown", cancel, options);
  document.addEventListener("keydown", cancel, { ...options, capture: true });
  document.addEventListener("wheel", cancel, { ...options, passive: true });
  return (/** @type {HTMLElement} */ target) => {
    if (!navigation.signal.aborted) {
      cancel();
      target.focus();
    }
  };
}

function sourceFocusTarget() {
  if (!$("retry").hidden) {
    return $("retry");
  }
  return $("comparison").hidden ? $("placement") : $("comparison-heading");
}

/** @param {boolean} busy */
function setBusy(busy) {
  state.busy = busy;
  const controls =
    /** @type {(HTMLButtonElement | HTMLInputElement | HTMLSelectElement)[]} */ (
      Array.from(document.querySelectorAll("button, input, select"))
    );
  for (const control of controls) {
    control.disabled = busy;
  }
  if (!busy) {
    updateLanguageControl();
    updateAdvancedControls();
    if (state.lmstudioRefreshPending) {
      state.lmstudioRefreshPending = false;
      void refreshLMStudioPreview();
    }
  }
}

/**
 * @param {string} url
 * @param {RequestInit} options
 * @returns {Promise<Response>}
 */
async function request(url, options) {
  const response = await fetch(url, options);
  if (response.ok) {
    return response;
  }
  let body;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  throw new Error(describeError(body));
}

function resetBook() {
  state.book = null;
  state.preview = null;
  state.revision = null;
  $("comparison").hidden = true;
  $("export").hidden = true;
  updateAdvancedControls();
}

/** @returns {Locale | undefined} */
function selectedLocale() {
  return state.locales.find((locale) => locale.tag === select("language").value);
}

function pronunciationMode() {
  return select("hint-type").value === "pronunciation";
}

function updateLanguageControl() {
  const pronunciation = pronunciationMode();
  $("reading-level-field").hidden = pronunciation;
  $("language-field").hidden = pronunciation;
  $("source-language-field").hidden = !pronunciation;
  const translating = select("hint-type").value === "translate";
  const locale = selectedLocale();
  $("language-help").textContent = translating
    ? locale?.offline
      ? "Available locally."
      : "Requires configured Advanced mode."
    : "Kept for Translate. Define uses English.";
}

function selectedProviderIsConfigured() {
  return state.providers.some(
    (route) => route.id === select("advanced-provider").value && route.configured,
  );
}

function updateAdvancedControls() {
  const pronunciation = pronunciationMode();
  $("advanced-options").hidden = pronunciation;
  const available = !pronunciation && selectedProviderIsConfigured();
  const consent = input("advanced-enabled");
  if (pronunciation) {
    consent.checked = false;
  }
  consent.disabled = state.busy || !available;
  const enabled = consent.checked;
  const local = select("advanced-provider").value === "lmstudio";
  $("advanced-model-field").hidden = !local;
  select("advanced-model").disabled = state.busy || !local;
  input("colloquialisms").disabled = state.busy || !enabled;
  const modelReady = !local || select("advanced-model").value !== "";
  $("advanced-preview").hidden = !(
    available &&
    enabled &&
    modelReady &&
    state.book &&
    state.revision &&
    state.preview
  );
}

function advancedHelp() {
  if (!selectedProviderIsConfigured()) {
    return "Set up the selected provider on the computer running Glossleaf to use Advanced hints.";
  }
  if (select("advanced-provider").value === "lmstudio") {
    return "Glossleaf uses the configured LM Studio server. Passages are sent only when you choose Use Advanced hints.";
  }
  return "Credentials stay on the computer running Glossleaf. Passages are sent only when you choose Use Advanced hints.";
}

/** @param {Provider[]} providers */
function showProviders(providers) {
  state.providers = providers;
  const provider = select("advanced-provider");
  const selected = provider.value;
  provider.replaceChildren();
  for (const route of providers) {
    const option = document.createElement("option");
    option.value = route.id;
    option.textContent = route.configured
      ? route.label
      : `${route.label} (setup required)`;
    provider.append(option);
  }
  const preferred = providers.find((route) => route.configured) ?? providers[0];
  provider.value = providers.some((route) => route.id === selected)
    ? selected
    : (preferred?.id ?? "");
  state.activeProvider = provider.value;
  $("advanced-help").textContent = advancedHelp();
  updateAdvancedControls();
  if (provider.value === "lmstudio") {
    discoverLMStudioModels();
  }
}

function discoverLMStudioModels() {
  void loadLMStudioModels().then((loaded) => {
    if (loaded) {
      void refreshLMStudioPreview();
    }
  });
}

/** @param {string[]} models */
function showLMStudioModels(models) {
  const model = select("advanced-model");
  const selected = model.value;
  model.replaceChildren();
  for (const identifier of models) {
    const option = document.createElement("option");
    option.value = identifier;
    option.textContent = identifier;
    model.append(option);
  }
  model.value = models.includes(selected) ? selected : (models[0] ?? "");
  $("advanced-model-help").textContent = models.length
    ? "Models available from the LM Studio server."
    : "No text-generation models are available. Start LM Studio and load a model.";
  $("advanced-model-retry").hidden = models.length > 0;
}

async function loadLMStudioModels() {
  if (select("advanced-provider").value !== "lmstudio") {
    return false;
  }
  const requestId = state.lmstudioRequest + 1;
  state.lmstudioRequest = requestId;
  $("advanced-model-retry").hidden = true;
  $("advanced-model-help").textContent = "Checking local LM Studio models.";
  try {
    const response = await request("/api/lmstudio/models", { method: "GET" });
    const result = await response.json();
    if (
      !result ||
      !Array.isArray(result.models) ||
      !(
        /** @type {unknown[]} */ (result.models).every(
          (model) => typeof model === "string",
        )
      )
    ) {
      throw new Error("Local LM Studio models could not be read.");
    }
    if (
      requestId === state.lmstudioRequest &&
      select("advanced-provider").value === "lmstudio"
    ) {
      showLMStudioModels(/** @type {string[]} */ (result.models));
      return true;
    }
  } catch (error) {
    if (
      requestId === state.lmstudioRequest &&
      select("advanced-provider").value === "lmstudio"
    ) {
      showLMStudioModels([]);
      $("advanced-model-help").textContent = errorMessage(error);
      $("advanced-model-retry").hidden = false;
    }
  }
  return false;
}

async function loadProviders() {
  try {
    const response = await request("/api/providers", { method: "GET" });
    const result = await response.json();
    if (!result || !Array.isArray(result.providers)) {
      throw new Error("The configured Advanced routes could not be read.");
    }
    showProviders(result.providers);
  } catch (error) {
    $("advanced-help").textContent = errorMessage(error);
  }
}

/** @param {Locale[]} locales */
function showLocales(locales) {
  state.locales = locales;
  const language = select("language");
  const selected = language.value;
  language.replaceChildren();
  for (const locale of locales) {
    const option = document.createElement("option");
    option.value = locale.tag;
    option.textContent = `${locale.autonym} (${locale.tag})`;
    language.append(option);
  }
  language.value = locales.some((locale) => locale.tag === selected) ? selected : "en";
  updateLanguageControl();
}

/** @param {SourceLanguage[]} languages */
function showSourceLanguages(languages) {
  const source = select("source-language");
  for (const language of languages) {
    const option = document.createElement("option");
    option.value = language.tag;
    option.textContent = language.label;
    source.append(option);
  }
}

async function loadLocales() {
  try {
    const response = await request("/api/locales", { method: "GET" });
    const result = await response.json();
    if (
      !result ||
      !Array.isArray(result.locales) ||
      !Array.isArray(result.pronunciation_languages)
    ) {
      throw new Error("The local language catalogue could not be read.");
    }
    showLocales(result.locales);
    showSourceLanguages(result.pronunciation_languages);
  } catch (error) {
    $("language-help").textContent = errorMessage(error);
  }
}

async function releaseBook() {
  if (!state.book) {
    return;
  }
  const id = state.book;
  resetBook();
  try {
    await request(`/api/books/${encodeURIComponent(id)}`, { method: "DELETE" });
  } catch {
    // Expiry removes an already missing or unreachable temporary job.
  }
}

/** @param {Preview} preview */
function showPreview(preview) {
  if (preview.count === 0) {
    $("comparison").hidden = true;
    $("export").hidden = true;
    updateAdvancedControls();
    return;
  }
  const before = $("before");
  before.textContent = preview.before;
  const after = $("after");
  before.lang = after.lang = preview.source_language ?? "en";
  const hintType = select("hint-type").value;
  const locale =
    hintType === "translate"
      ? selectedLocale()
      : { tag: preview.language ?? "en", direction: "ltr" };
  after.replaceChildren();
  for (const part of preview.after) {
    if (part.hint && select("placement").value === "above") {
      const ruby = document.createElement("ruby");
      ruby.append(part.text);
      const annotation = document.createElement("rt");
      annotation.textContent = part.hint;
      annotation.lang = locale?.tag ?? "en";
      annotation.dir = locale?.direction ?? "ltr";
      ruby.append(annotation);
      after.append(ruby);
    } else if (part.hint) {
      const span = document.createElement("span");
      span.className = "glossleaf-hint";
      span.textContent = ` (${part.hint})`;
      span.lang = locale?.tag ?? "en";
      span.dir = locale?.direction ?? "ltr";
      after.append(part.text, span);
    } else {
      after.append(part.text);
    }
  }
  $("hint-count").textContent =
    `${preview.count} hint${preview.count === 1 ? "" : "s"}`;
  $("comparison").hidden = false;
  $("export").hidden = input("advanced-enabled").checked && !state.advancedResolved;
  updateAdvancedControls();
}

async function preview() {
  if (!state.book) {
    message("Choose an EPUB or start the sample.", true);
    return;
  }
  invalidatePreview();
  if (
    input("advanced-enabled").checked &&
    select("advanced-provider").value === "lmstudio" &&
    select("advanced-model").value === ""
  ) {
    message("Waiting for an LM Studio model.");
    return;
  }
  message("Preparing your local preview.");
  try {
    const profile = settingsFrom(
      new Map([
        ["density", select("density").value],
        ["max-hints", input("max-hints").value],
        ["placement", select("placement").value],
        ["reading-level", select("reading-level").value],
        ["hint-type", select("hint-type").value],
        ["language", select("language").value],
        ["source-language", select("source-language").value],
        ["advanced-enabled", String(input("advanced-enabled").checked)],
        ["advanced-provider", select("advanced-provider").value],
        ["advanced-model", select("advanced-model").value],
        ["colloquialisms", String(input("colloquialisms").checked)],
        ["known-words", input("known-words").value],
      ]),
    );
    const response = await request(
      `/api/books/${encodeURIComponent(state.book)}/preview`,
      {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(profile),
      },
    );
    const result = /** @type {Preview} */ (await response.json());
    state.preview = result;
    state.revision = result.revision;
    state.retry = retryPreview;
    showPreview(result);
    message(
      result.count === 0
        ? (result.message ?? "No words qualified for hints.")
        : `Preview ready. ${result.count} hint${result.count === 1 ? "" : "s"} selected.`,
    );
  } catch (error) {
    state.retry = retryPreview;
    message(errorMessage(error), true);
  }
}

function invalidatePreview() {
  state.preview = null;
  state.revision = null;
  state.advancedResolved = false;
  $("comparison").hidden = true;
  $("export").hidden = true;
  updateAdvancedControls();
}

async function refreshLMStudioPreview() {
  if (
    !state.book ||
    !input("advanced-enabled").checked ||
    select("advanced-provider").value !== "lmstudio" ||
    select("advanced-model").value === ""
  ) {
    return;
  }
  if (state.busy) {
    state.lmstudioRefreshPending = true;
    return;
  }
  setBusy(true);
  await preview();
  setBusy(false);
}

async function advancedPreview() {
  if (
    state.busy ||
    !state.book ||
    !input("advanced-enabled").checked ||
    !revisionMatches(state.preview?.revision, state.revision)
  ) {
    message("Refresh a consenting preview before using Advanced hints.", true);
    return;
  }
  setBusy(true);
  message("Requesting Advanced hints from the configured route.");
  try {
    const response = await request(
      `/api/books/${encodeURIComponent(state.book)}/advanced`,
      {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ revision: state.revision }),
      },
    );
    const result = /** @type {Preview} */ (await response.json());
    state.preview = result;
    state.revision = result.revision;
    state.advancedResolved = true;
    state.retry = advancedPreview;
    showPreview(result);
    const outcome =
      result.count === 0
        ? (result.message ?? "No Advanced hints qualified.")
        : `Advanced preview ready. ${result.count} hint${result.count === 1 ? "" : "s"} selected.`;
    message(`${outcome}${omissionSummary(result)}`);
  } catch (error) {
    state.retry = advancedPreview;
    message(errorMessage(error), true);
  } finally {
    setBusy(false);
  }
}

async function retryPreview() {
  const focus = followFocus();
  setBusy(true);
  await preview();
  setBusy(false);
  focus(sourceFocusTarget());
}

/** @param {File | undefined} file */
async function selectBook(file) {
  if (!file || state.busy) {
    return;
  }
  const focus = followFocus();
  setBusy(true);
  await releaseBook();
  message("Checking your EPUB locally.");
  try {
    const response = await request("/api/books", {
      method: "POST",
      body: file,
      headers: { "content-type": "application/epub+zip" },
    });
    state.book = /** @type {{id: string}} */ (await response.json()).id;
    $("book-name").textContent = file.name;
    await preview();
  } catch (error) {
    state.retry = () => selectBook(file);
    message(errorMessage(error), true);
  } finally {
    setBusy(false);
    focus(sourceFocusTarget());
  }
}

async function sample() {
  if (state.busy) {
    return;
  }
  const focus = followFocus();
  setBusy(true);
  await releaseBook();
  message("Preparing the sample locally.");
  try {
    const response = await request("/api/sample", { method: "POST" });
    state.book = /** @type {{id: string}} */ (await response.json()).id;
    $("book-name").textContent = "Glossleaf sample";
    await preview();
  } catch (error) {
    state.retry = sample;
    message(errorMessage(error), true);
  } finally {
    setBusy(false);
    focus(sourceFocusTarget());
  }
}

async function exportBook() {
  if (
    state.busy ||
    !state.book ||
    !revisionMatches(state.preview?.revision, state.revision)
  ) {
    message("Refresh the preview before export.", true);
    return;
  }
  const focus = followFocus();
  setBusy(true);
  message("Creating and validating your annotated EPUB.");
  try {
    const response = await request(
      `/api/books/${encodeURIComponent(state.book)}/export`,
      {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ revision: state.revision }),
      },
    );
    const download = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = download;
    link.download = "annotated.epub";
    link.click();
    URL.revokeObjectURL(download);
    message("Your validated EPUB is ready to download.");
  } catch (error) {
    state.retry = exportBook;
    message(errorMessage(error), true);
  } finally {
    setBusy(false);
    focus($("retry").hidden ? $("export") : $("retry"));
  }
}

const bookInput = input("book");
const dropZone = /** @type {HTMLElement} */ ($("drop-zone"));

bookInput.addEventListener("change", () => void selectBook(bookInput.files?.[0]));
$("sample").addEventListener("click", sample);
$("settings").addEventListener("change", async () => {
  const active = /** @type {HTMLElement} */ (document.activeElement);
  const focus = followFocus();
  const selectedProvider = select("advanced-provider").value;
  const providerChanged = state.activeProvider !== selectedProvider;
  if (providerChanged) {
    state.activeProvider = selectedProvider;
    state.lmstudioRequest += 1;
    input("advanced-enabled").checked = false;
    if (selectedProvider === "lmstudio") {
      select("advanced-model").replaceChildren();
      discoverLMStudioModels();
    }
  }
  if (
    !pronunciationMode() &&
    select("reading-level").value === "" &&
    (select("hint-type").value !== "define" ||
      select("language").value !== "en" ||
      input("advanced-enabled").checked)
  ) {
    select("reading-level").value = "A1";
  }
  updateLanguageControl();
  updateAdvancedControls();
  $("advanced-help").textContent = advancedHelp();
  setBusy(true);
  await preview();
  setBusy(false);
  focus(active);
});
void loadLocales();
void loadProviders();
$("advanced-preview").addEventListener("click", advancedPreview);
$("advanced-model-retry").addEventListener("click", async () => {
  if (state.busy) {
    return;
  }
  setBusy(true);
  const loaded = await loadLMStudioModels();
  if (loaded && state.book && select("advanced-model").value !== "") {
    await preview();
  }
  setBusy(false);
});
$("export").addEventListener("click", exportBook);
$("retry").addEventListener("click", () => {
  if (!state.busy) {
    void state.retry?.();
  }
});
dropZone.addEventListener("dragover", (event) => {
  event.preventDefault();
  dropZone.dataset.dragging = "true";
});
dropZone.addEventListener("dragleave", () => {
  delete dropZone.dataset.dragging;
});
dropZone.addEventListener("drop", (event) => {
  event.preventDefault();
  delete dropZone.dataset.dragging;
  void selectBook(event.dataTransfer?.files[0]);
});
