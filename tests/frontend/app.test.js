import { describe, expect, it } from "vitest";

import {
  annotatedText,
  describeError,
  revisionMatches,
  settingsFrom,
} from "../../src/glossleaf/static/app.js";

describe("reader interface helpers", () => {
  it("validates and normalizes profile settings", () => {
    const settings = settingsFrom(
      new Map([
        ["density", "standard"],
        ["placement", "beside"],
        ["known-words", " eddy, eddy, glow "],
      ]),
    );
    expect(settings).toEqual({
      density: "standard",
      placement: "beside",
      known_words: ["eddy", "glow"],
    });
    expect(
      settingsFrom(
        new Map([
          ["density", "dense"],
          ["placement", "above"],
          ["known-words", "eddy"],
          ["reading-level", "B2"],
          ["hint-type", "translate"],
          ["language", "ar"],
        ]),
      ),
    ).toEqual({
      schema_version: 2,
      density: "dense",
      placement: "above",
      known_words: ["eddy"],
      reading_level: "B2",
      hint_type: "translate",
      language: "ar",
    });
    expect(
      settingsFrom(
        new Map([
          ["density", "dense"],
          ["placement", "above"],
          ["known-words", "eddy"],
          ["reading-level", "A1"],
          ["hint-type", "define"],
          ["language", "en"],
          ["advanced-enabled", "true"],
          ["advanced-provider", "foundry"],
          ["colloquialisms", "true"],
        ]),
      ),
    ).toMatchObject({
      schema_version: 3,
      advanced: { enabled: true, provider: "foundry", colloquialisms: true },
    });
    expect(
      settingsFrom(
        new Map([
          ["density", "dense"],
          ["placement", "above"],
          ["known-words", "eddy"],
          ["reading-level", "A1"],
          ["hint-type", "define"],
          ["language", "en"],
          ["advanced-enabled", "true"],
          ["advanced-provider", "lmstudio"],
          ["advanced-model", "local-reader"],
          ["colloquialisms", "false"],
        ]),
      ),
    ).toMatchObject({
      schema_version: 3,
      advanced: {
        enabled: true,
        provider: "lmstudio",
        model: "local-reader",
        colloquialisms: false,
      },
    });
    expect(() =>
      settingsFrom(
        new Map([
          ["density", "fast"],
          ["placement", "above"],
        ]),
      ),
    ).toThrow();
    expect(() =>
      settingsFrom(
        new Map([
          ["density", "dense"],
          ["placement", "above"],
          ["known-words", ""],
          ["hint-type", "translate"],
          ["language", "ar"],
        ]),
      ),
    ).toThrow("reading level");
    expect(() =>
      settingsFrom(
        new Map([
          ["density", "dense"],
          ["placement", "above"],
          ["known-words", ""],
          ["reading-level", "A1"],
          ["advanced-enabled", "true"],
        ]),
      ),
    ).toThrow("configured Advanced route");
    expect(() =>
      settingsFrom(
        new Map([
          ["density", "dense"],
          ["placement", "sideways"],
        ]),
      ),
    ).toThrow();
  });

  it("uses unlimited defaults and accepts a manual maximum", () => {
    const fields = new Map([
      ["placement", "above"],
      ["known-words", ""],
    ]);
    expect(settingsFrom(fields)).toEqual({
      density: "unlimited",
      placement: "above",
      known_words: [],
    });
    fields.set("max-hints", "2");
    expect(settingsFrom(fields).max_hints).toBe(2);
    for (const invalid of ["0", "-1", "1.5", "999999999999999999999"]) {
      fields.set("max-hints", invalid);
      expect(() => settingsFrom(fields)).toThrow("positive whole number");
    }
  });

  it("keeps pronunciation settings independent of English reading settings", () => {
    const form = new FormData();
    form.set("placement", "beside");
    form.set("known-words", "谢谢");
    form.set("hint-type", "pronunciation");
    form.set("reading-level", "B2");
    form.set("language", "ar");
    form.set("advanced-enabled", "true");
    form.set("source-language", "zh");
    expect(settingsFrom(form)).toEqual({
      schema_version: 2,
      hint_type: "pronunciation",
      source_language: "zh",
      placement: "beside",
      density: "unlimited",
      known_words: ["谢谢"],
    });
    form.set("source-language", new File(["zh"], "language.txt"));
    expect(() => settingsFrom(form)).toThrow("Choose a supported book language.");
  });

  it("formats safe UI values", () => {
    expect(
      annotatedText([{ text: "A" }, { text: " swirl", hint: "round water motion" }]),
    ).toBe("A swirl (round water motion)");
    expect(annotatedText([])).toBe("");
    expect(describeError({ error: "Bad EPUB." })).toBe("Bad EPUB.");
    expect(describeError({})).toBe("The conversion could not finish. Try again.");
    expect(describeError(null)).toBe("The conversion could not finish. Try again.");
    expect(revisionMatches("abc", "abc")).toBe(true);
    expect(revisionMatches("", "")).toBe(false);
    expect(revisionMatches("abc", "def")).toBe(false);
  });
});
