export const DENSITIES = new Set(["unlimited", "sparse", "standard", "dense"]);
export const PLACEMENTS = new Set(["above", "beside"]);
export const READING_LEVELS = new Set(["A1", "A2", "B1", "B2", "C1", "C2"]);
export const HINT_TYPES = new Set(["define", "translate", "pronunciation"]);

/** @typedef {{density: string, max_hints?: number, placement: string, known_words: string[], schema_version?: number, reading_level?: string, hint_type?: string, language?: string, source_language?: string, advanced?: {enabled: boolean, provider: string, model?: string, colloquialisms: boolean}}} Settings */
/** @typedef {{text: string, hint?: string}} PreviewPart */

/**
 * @param {FormData | Map<string, string>} form
 * @returns {Settings}
 */
export function settingsFrom(form) {
  const density = form.get("density") ?? "unlimited";
  const maximum = form.get("max-hints") ?? "";
  if (
    maximum !== "" &&
    (typeof maximum !== "string" ||
      !/^[1-9]\d*$/.test(maximum) ||
      !Number.isSafeInteger(Number(maximum)))
  ) {
    throw new Error("Enter a positive whole number for maximum hints.");
  }
  const placement = form.get("placement");
  const knownWords = form.get("known-words");
  const readingLevel = form.get("reading-level") ?? "";
  const hintType = form.get("hint-type") ?? "define";
  const language = form.get("language") ?? "en";
  const advancedEnabled = form.get("advanced-enabled") === "true";
  const advancedProvider = form.get("advanced-provider") ?? "";
  const advancedModel = form.get("advanced-model") ?? "";
  const colloquialisms = form.get("colloquialisms") === "true";
  if (
    typeof density !== "string" ||
    typeof placement !== "string" ||
    typeof knownWords !== "string" ||
    typeof readingLevel !== "string" ||
    typeof hintType !== "string" ||
    typeof language !== "string" ||
    typeof advancedProvider !== "string" ||
    typeof advancedModel !== "string" ||
    !DENSITIES.has(density) ||
    !PLACEMENTS.has(placement)
  ) {
    throw new Error("Choose a supported hint setting.");
  }
  const settings = {
    density,
    ...(maximum === "" ? {} : { max_hints: Number(maximum) }),
    placement,
    known_words: [
      ...new Set(
        knownWords
          .split(",")
          .map((word) => word.trim())
          .filter(Boolean),
      ),
    ],
  };
  if (hintType === "pronunciation") {
    const sourceLanguage = form.get("source-language") ?? "";
    if (typeof sourceLanguage !== "string") {
      throw new Error("Choose a supported book language.");
    }
    return {
      ...settings,
      schema_version: 2,
      hint_type: hintType,
      ...(sourceLanguage ? { source_language: sourceLanguage } : {}),
    };
  }
  if (!readingLevel && hintType === "define" && language === "en" && !advancedEnabled) {
    return settings;
  }
  if (!READING_LEVELS.has(readingLevel) || !HINT_TYPES.has(hintType)) {
    throw new Error("Choose a reading level for translated or level-aware hints.");
  }
  const profile = {
    ...settings,
    schema_version: 2,
    reading_level: readingLevel,
    hint_type: hintType,
    language,
  };
  if (!advancedEnabled) {
    return profile;
  }
  if (!advancedProvider) {
    throw new Error("Choose a configured Advanced route.");
  }
  return {
    ...profile,
    schema_version: 3,
    advanced: {
      enabled: true,
      provider: advancedProvider,
      ...(advancedProvider === "lmstudio" && advancedModel
        ? { model: advancedModel }
        : {}),
      colloquialisms,
    },
  };
}

/** @param {unknown} response */
export function describeError(response) {
  if (
    !response ||
    typeof response !== "object" ||
    !("error" in response) ||
    typeof response.error !== "string" ||
    !response.error
  ) {
    return "The conversion could not finish. Try again.";
  }
  return response.error;
}

/** @param {PreviewPart[]} parts */
export function annotatedText(parts) {
  return parts
    .map((part) => (part.hint ? `${part.text} (${part.hint})` : part.text))
    .join("");
}

/** @param {unknown} current @param {unknown} supplied */
export function revisionMatches(current, supplied) {
  return typeof current === "string" && current.length > 0 && current === supplied;
}
