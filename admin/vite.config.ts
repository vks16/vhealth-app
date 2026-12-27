import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';
import path from 'path';

// Code shared with admin/ lives in ../packages/shared. It has no
// node_modules of its own, so bare imports from it resolve against this app (dedupe).
const shared = path.resolve(__dirname, '../packages/shared/src');

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
      '@shared': shared,
    },
    dedupe: [
      'react', 'react-dom', 'react-router-dom', '@tanstack/react-query',
      '@radix-ui/react-dialog', 'lucide-react', 'clsx', 'tailwind-merge',
    ],
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
  },
  server: {
    port: 5174,
    fs: { allow: ['..'] },
  },
  test: {
    include: ['src/**/*.test.{ts,tsx}', '../packages/shared/src/**/*.test.{ts,tsx}'],
  },
});
