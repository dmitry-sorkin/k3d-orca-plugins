import js from "@eslint/js";
import globals from "globals";

export default [
  js.configs.recommended,
  {
    files: ["plugins/**/*.js"],
    languageOptions: {
      sourceType: "script",
      ecmaVersion: 2022,
      globals: { ...globals.browser, orca: "readonly", calculatorMounts: "readonly" },
    },
    rules: {
      "no-unused-vars": [
        "error",
        { varsIgnorePattern: "^(mountPage|createWizardSteps)$", caughtErrors: "none" },
      ],
      eqeqeq: [
        "error",
        "always",
        { null: "ignore" },
      ],
      "no-var": "error",
      "prefer-const": "error",
      "no-eval": "error",
      "no-implied-eval": "error",
      "no-throw-literal": "error",
      "no-return-assign": "error",
    },
  },
  {
    files: ["plugins/{pressure-advance,max-flowrate,retraction}/**/page.js"],
    languageOptions: { globals: { createWizardSteps: "readonly" } },
  },
  {
    files: ["tests/**/*.mjs"],
    languageOptions: { globals: { ...globals.node, ...globals.browser } },
  },
];
