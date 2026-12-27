import js from '@eslint/js';
import { defineConfig, globalIgnores } from 'eslint/config';
import jsdoc from 'eslint-plugin-jsdoc';
import reactHooks from 'eslint-plugin-react-hooks';
import globals from 'globals';
import tseslint from 'typescript-eslint';

const rules = {
  extends: [js.configs.recommended, tseslint.configs.recommended],
  languageOptions: { ecmaVersion: 2022, globals: globals.browser },
  plugins: { 'react-hooks': reactHooks, jsdoc },
  rules: {
    'react-hooks/rules-of-hooks': 'error',
    'react-hooks/exhaustive-deps': 'warn',
    // Every exported component, hook and helper says what it does.
    'jsdoc/require-jsdoc': ['error', {
      publicOnly: true,
      require: { FunctionDeclaration: true, ArrowFunctionExpression: true, FunctionExpression: true, ClassDeclaration: true },
    }],
  },
};

export default defineConfig([
  globalIgnores(['**/dist']),
  // `npm run lint` runs from the repo root with --config so ../packages/shared is in scope.
  { files: ['**/*.{ts,tsx}'], ...rules },
]);
