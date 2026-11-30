import js from "@eslint/js";
import globals from "globals";

export default [
  {
    files: ["src/glossleaf/static/**/*.js"],
    languageOptions: {
      ecmaVersion: "latest",
      globals: globals.browser,
      sourceType: "module",
    },
    rules: js.configs.recommended.rules,
  },
  {
    files: ["tests/frontend/**/*.js"],
    languageOptions: {
      ecmaVersion: "latest",
      globals: { ...globals.browser, ...globals.node },
      sourceType: "module",
    },
    rules: js.configs.recommended.rules,
  },
];
