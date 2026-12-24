import { defineConfig, devices } from '@playwright/test';
import { fileURLToPath } from 'node:url';
import { SITE_ENV, SITE_URL } from './tests/site/secrets';

/** The private shots website, built and served by a stand-in for Vercel. No monitor runs here. */
export default defineConfig({
  testDir: './tests/site',
  testMatch: '**/*.spec.ts',
  workers: 1,
  retries: 0,
  reporter: 'list',
  use: { ...devices['Desktop Chrome'], viewport: { width: 390, height: 844 }, baseURL: SITE_URL },
  webServer: {
    command: 'node build.mjs && node tests/serve.mjs',
    cwd: fileURLToPath(new URL('../shots-site', import.meta.url)),
    url: SITE_URL,
    env: SITE_ENV,
    reuseExistingServer: false,
  },
});
