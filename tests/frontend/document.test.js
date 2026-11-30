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
      "placement",
      "known-words",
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

  it("keeps hidden actions out of the layout", async () => {
    const styles = await readFile("src/glossleaf/static/reader.css", "utf8");
    const style = document.createElement("style");
    style.textContent = styles;
    document.head.append(style);
    const action = document.createElement("button");
    action.className = "popup-button";
    action.hidden = true;
    document.body.append(action);
    expect(getComputedStyle(action).display).toBe("none");
  });
});
