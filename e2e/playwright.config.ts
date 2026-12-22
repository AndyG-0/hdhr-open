// Smoke tests for a demo preview copy of hdhr-open. claude-queue runs them after every preview deploy, against the
// demo profile only (.preview/preview.toml `e2e`). See README.md for running them yourself.
import { defineConfig, devices } from '@playwright/test';

const baseURL = process.env.BASE_URL;
if (!baseURL) throw new Error('BASE_URL must be the frontend of a demo preview copy, e.g. http://localhost:3000');

export default defineConfig({
	testDir: './tests',
	// Runs on an Intel N100 with a few capped cores, next to the app it tests.
	workers: 1,
	retries: 1,
	timeout: 60_000,
	expect: { timeout: 15_000 },
	// Plain text, because the log ends up in a PR comment.
	reporter: [['list']],
	use: {
		baseURL,
		locale: 'en-US',
		trace: 'off',
		screenshot: 'off',
		...devices['Desktop Chrome'],
		// Local runs can point at a Chromium they already have; the e2e image brings its own.
		launchOptions: process.env.CHROMIUM_PATH ? { executablePath: process.env.CHROMIUM_PATH } : {},
	},
});
