import { describe, expect, it, vi, afterEach } from 'vitest';
import type { HDHomeRunGuideEntry } from '#lib/api.ts';
import {
	computeCellLayout,
	computeDayMarks,
	computeWindowBounds,
	mergeAiringsWithNowNext,
	MIN_CELL_WIDTH,
	PX_PER_SEC,
	RowLayoutCache,
} from './guide-grid-layout';
import { isAiringMatch } from './guide-search';

const HOUR = 3600;
// Half-hour aligned.
const NOW = 1_799_996_400;

function airing(start: number, end: number, title = 'Show'): HDHomeRunGuideEntry {
	return { title, episode_title: null, start, end } as HDHomeRunGuideEntry;
}

afterEach(() => vi.useRealTimers());

describe('computeWindowBounds', () => {
	it('starts six hours back while the guide loads, where it will start once loaded', () => {
		expect(computeWindowBounds(null, NOW)).toEqual({ start: NOW - 6 * HOUR, end: NOW + 4 * HOUR });
		const shortGuide = [{ channel_number: '4.1', airings: [airing(NOW - HOUR, NOW + HOUR)] }];
		expect(computeWindowBounds(shortGuide as never, NOW).start).toBe(NOW - 6 * HOUR);
	});

	it('goes back at most six hours, and as far ahead as the guide does', () => {
		const guide = [{ channel_number: '4.1', airings: [airing(NOW - 20 * HOUR, NOW + 30 * HOUR)] }];
		expect(computeWindowBounds(guide as never, NOW)).toEqual({ start: NOW - 6 * HOUR, end: NOW + 30 * HOUR });
	});
});

describe('computeDayMarks', () => {
	it('splits the window at local midnight and names the first two days', () => {
		vi.useFakeTimers();
		vi.setSystemTime(new Date(2027, 0, 15, 20, 0));
		const midnight = new Date(2027, 0, 16).getTime() / 1000;
		const marks = computeDayMarks(
			{ start: midnight - 4 * HOUR, end: midnight + 2 * HOUR },
			{ today: 'Today', tomorrow: 'Tomorrow' },
		);

		expect(marks.map((m) => m.label)).toEqual(['Today', 'Tomorrow']);
		expect(marks[1].left).toBeCloseTo(4 * HOUR * PX_PER_SEC);
		expect(marks[1].width).toBeCloseTo(2 * HOUR * PX_PER_SEC);
	});
});

describe('computeCellLayout', () => {
	it('clips to the window, drops what is outside, and keeps short cells readable', () => {
		const cells = computeCellLayout(
			[airing(NOW - HOUR, NOW + HOUR), airing(NOW + HOUR, NOW + HOUR + 60), airing(NOW - 3 * HOUR, NOW - HOUR)],
			NOW,
			NOW + 4 * HOUR,
		);

		expect(cells).toHaveLength(2);
		expect(cells[0].left).toBe(0);
		expect(cells[0].width).toBeCloseTo(HOUR * PX_PER_SEC);
		expect(cells[1].width).toBe(MIN_CELL_WIDTH);
	});
});

describe('mergeAiringsWithNowNext', () => {
	it('adds now and next only where the guide has a gap', () => {
		const listed = airing(NOW, NOW + HOUR, 'Listed');
		const next = airing(NOW + HOUR, NOW + 2 * HOUR, 'Next');
		const merged = mergeAiringsWithNowNext([listed], airing(NOW, NOW + HOUR, 'Now'), next);

		expect(merged.map((a) => a.title)).toEqual(['Listed', 'Next']);
	});
});

describe('RowLayoutCache', () => {
	const bounds = { start: NOW, end: NOW + 4 * HOUR };
	const airings = [airing(NOW, NOW + HOUR)];

	it('returns the same cells until the inputs change', () => {
		const cache = new RowLayoutCache();
		const first = cache.cells('4.1', airings, null, null, bounds, bounds);

		const nudged = { start: NOW + 10, end: NOW + 4 * HOUR + 10 };
		expect(cache.cells('4.1', airings, null, null, bounds, nudged)).toBe(first);
		expect(cache.cells('4.1', [...airings], null, null, bounds, bounds)).not.toBe(first);
	});

	it('forgets rows that are no longer shown', () => {
		const cache = new RowLayoutCache();
		const first = cache.cells('4.1', airings, null, null, bounds, bounds);
		cache.keepOnly(new Set(['5.1']));

		expect(cache.cells('4.1', airings, null, null, bounds, bounds)).not.toBe(first);
	});
});

describe('isAiringMatch', () => {
	it('matches the airing or its channel, and never an empty query', () => {
		const channel = { channel_number: '4.1', name: 'KABC' } as never;
		expect(isAiringMatch(airing(NOW, NOW, 'Evening News'), channel, 'news')).toBe(true);
		expect(isAiringMatch(airing(NOW, NOW), channel, 'kabc')).toBe(true);
		expect(isAiringMatch(airing(NOW, NOW), channel, 'nope')).toBe(false);
		expect(isAiringMatch(airing(NOW, NOW), channel, '')).toBe(false);
	});
});
