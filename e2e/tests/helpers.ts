import { expect, type Page } from '@playwright/test';

// The admin backend/app/preview/seed.py creates, with its fixed PIN. Keep in step with seed.ADMIN_NAME/ADMIN_PIN.
export const ADMIN = { name: 'Preview Admin', pin: '1234' };

// The backend's own URL: the browser calls the API there directly, as in production.
export function apiURL(): string {
	const url = process.env.API_URL;
	if (!url) throw new Error('API_URL must be the backend of the same preview copy, e.g. http://localhost:8000');
	return url.replace(/\/$/, '');
}

/** Uncaught errors in the page: collected for the whole test and checked at the end. */
export function watchPageErrors(page: Page): string[] {
	const errors: string[] = [];
	page.on('pageerror', (err) => errors.push(err.message));
	return errors;
}

export async function logIn(page: Page): Promise<void> {
	await page.goto('/');
	await expect(page.getByRole('heading', { name: "Who's watching?" })).toBeVisible();
	await page.getByRole('button', { name: new RegExp(ADMIN.name) }).click();
	await expect(page.getByText(`Enter PIN for ${ADMIN.name}`)).toBeVisible();
	for (const digit of ADMIN.pin) {
		await page.getByRole('button', { name: digit, exact: true }).click();
	}
	await page.getByRole('button', { name: 'Submit PIN' }).click();
	await expect(page.getByRole('link', { name: 'Guide' })).toBeVisible();
}
