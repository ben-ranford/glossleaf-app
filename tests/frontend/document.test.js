import { readFile } from "node:fs/promises";
import { describe, expect, it } from "vitest";

describe("shipped document", () => {
  it("has every element used by the reader module", async () => {
    const documentText = await readFile("src/glossleaf/static/index.html", "utf8");
    document.body.innerHTML = documentText;
    for (const id of [
      "book",
      "drop-zone",
      "sample",
      "settings",
      "density",
      "max-hints",
      "placement",
      "known-words",
      "source-language",
      "source-language-field",
      "comparison",
      "before",
      "after",
      "hint-count",
      "export",
      "retry",
      "status",
      "book-name",
    ]) {
      expect(document.getElementById(id), `#${id}`).not.toBeNull();
    }
  });

  it("uses the reader controls required by the local interface", async () => {
    const documentText = await readFile("src/glossleaf/static/index.html", "utf8");
    document.body.innerHTML = documentText;
    for (const selector of [
      ".popup-shell",
      ".popup-brand",
      ".popup-intro",
      ".popup-section-label",
      ".popup-field",
      ".popup-help",
      ".popup-status",
      ".popup-button",
      ".popup-button--primary",
    ]) {
      expect(document.querySelector(selector), selector).not.toBeNull();
    }
  });

  it("starts with Advanced inside a closed native disclosure", async () => {
    const documentText = await readFile("src/glossleaf/static/index.html", "utf8");
    document.body.innerHTML = documentText;
    const advanced = document.querySelector("details:has(#advanced-settings)");
    expect(advanced).not.toBeNull();
    expect(advanced.open).toBe(false);
    expect(advanced.firstElementChild.tagName).toBe("SUMMARY");
    expect(advanced.firstElementChild.textContent).toBe("Advanced hints");
  });

  it("keeps hidden actions, fields, and comparison out of the layout", async () => {
    const styles = await readFile("src/glossleaf/static/reader.css", "utf8");
    const style = document.createElement("style");
    style.textContent = styles;
    document.head.append(style);
    for (const [tag, className] of [
      ["button", "popup-button"],
      ["label", "popup-field"],
      ["section", "reader-comparison"],
      ["details", "reader-advanced"],
    ]) {
      const element = document.createElement(tag);
      element.className = className;
      element.hidden = true;
      document.body.append(element);
      expect(getComputedStyle(element).display, className).toBe("none");
    }
  });
});
