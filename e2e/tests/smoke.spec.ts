// What a reviewer checks first on a demo preview. The preview keeps its data across commits and these run after every
// deploy, so they only read the seeded fixtures (backend/app/preview/seed.py, fake_hdhomerun.py) and never rely on
// counts or on a fresh database.
import { expect, test } from '@playwright/test';
import { apiURL, logIn, watchPageErrors } from './helpers.ts';

const CHANNELS = ['KDMO-HD', 'KFAK', 'KSPT'];
const SAMPLES = [
	{ id: 'preview-sample-1', title: 'Harbor Lights' },
	{ id: 'preview-sample-2', title: 'Wild Coast' },
	{ id: 'preview-sample-3', title: 'Classic Theatre' },
];

test('log in with the seeded admin and see the stand-in channels in the guide', async ({ page }) => {
	const errors = watchPageErrors(page);
	await logIn(page);
	for (const name of CHANNELS) {
		await expect(page.getByText(name).first()).toBeVisible();
	}
	expect(errors).toEqual([]);
});

test('the sample recordings are listed', async ({ page }) => {
	const errors = watchPageErrors(page);
	await logIn(page);
	await page.getByRole('link', { name: 'Recordings' }).click();
	await expect(page).toHaveURL(/\/recordings/);
	// A reviewer may have deleted some in this preview (the seed doesn't bring them back): one is enough.
	await expect(page.getByText(new RegExp(SAMPLES.map((s) => s.title).join('|'))).first()).toBeVisible();
	expect(errors).toEqual([]);
});

test('a sample recording streams', async ({ page }) => {
	await logIn(page);
	// Chromium as Playwright ships it can't decode H.264, so check the stream itself rather than the <video>.
	const listed = await page.request.get(`${apiURL()}/api/dvr/recordings`);
	expect(listed.ok()).toBeTruthy();
	const ids = new Set(JSON.stringify(await listed.json()).match(/preview-sample-\d/g) ?? []);
	const sample = SAMPLES.find((s) => ids.has(s.id));
	test.skip(!sample, 'every sample recording was deleted in this preview');
	// Read only the start: the stream is paced like playback, so the whole clip takes as long as it lasts.
	const cookie = (await page.context().cookies(apiURL())).map((c) => `${c.name}=${c.value}`).join('; ');
	const url =
		`${apiURL()}/api/dvr/recording-stream?url=${encodeURIComponent(`/recorded/${sample!.id}`)}` +
		`&recording_id=${sample!.id}`;
	const abort = new AbortController();
	const res = await fetch(url, { headers: { cookie }, signal: abort.signal });
	expect(res.status).toBe(200);
	expect(res.headers.get('content-type')).toContain('video/mp2t');
	const reader = res.body!.getReader();
	let head = new Uint8Array(0);
	while (head.length < 188 * 10) {
		const { value, done } = await reader.read();
		if (done) break;
		head = new Uint8Array([...head, ...value]);
	}
	abort.abort();
	expect(head.length).toBeGreaterThanOrEqual(188 * 10);
	expect(head[0]).toBe(0x47); // MPEG-TS sync byte
});

test('Discovery is on and recommends upcoming airings', async ({ page }) => {
	const errors = watchPageErrors(page);
	await logIn(page);
	await page.getByRole('link', { name: 'Discovery' }).click();
	await expect(page).toHaveURL(/\/discovery/);
	await expect(page.locator('.discovery-card').first()).toBeVisible();
	expect(errors).toEqual([]);
});
