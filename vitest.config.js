import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    environment: "jsdom",
    include: ["tests/frontend/**/*.test.js"],
    coverage: {
      provider: "v8",
      include: ["src/glossleaf/static/**/*.js"],
      reporter: ["text", "json"],
      perFile: true,
      thresholds: { lines: 98, branches: 98, functions: 98, statements: 98 },
    },
  },
});
