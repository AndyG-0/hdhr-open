import { describe, expect, it } from 'vitest';
import { vi } from 'vitest';

vi.mock('#lib/api.ts', () => ({ api: {} }));

import { formatPaddingSeconds, paddingMinutesToSeconds } from './recording-padding.ts';

describe('formatPaddingSeconds', () => {
	it.each([
		[0, '0s'],
		[45, '45s'],
		[120, '2 min'],
		[90, '1 min 30s'],
	])('%i -> %s', (seconds, expected) => {
		expect(formatPaddingSeconds(seconds)).toBe(expected);
	});
});

describe('paddingMinutesToSeconds', () => {
	it('treats blank as "use the default"', () => {
		expect(paddingMinutesToSeconds(null)).toBeUndefined();
		expect(paddingMinutesToSeconds(undefined)).toBeUndefined();
		expect(paddingMinutesToSeconds(Number.NaN)).toBeUndefined();
	});

	it('keeps an explicit zero and converts minutes', () => {
		expect(paddingMinutesToSeconds(0)).toBe(0);
		expect(paddingMinutesToSeconds(5)).toBe(300);
	});
});
