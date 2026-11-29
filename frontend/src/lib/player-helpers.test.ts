import { describe, expect, it } from 'vitest';
import { captionLinesAt, commercialSegmentAt, formatAgo, formatTime } from './player-helpers';

describe('formatTime', () => {
	it.each([
		[0, '0:00'],
		[65, '1:05'],
		[3661, '1:01:01'],
		[-1, '0:00'],
		[NaN, '0:00'],
	])('%s seconds is %s', (seconds, expected) => {
		expect(formatTime(seconds)).toBe(expected);
	});
});

describe('formatAgo', () => {
	it.each([
		[-5, '0s'],
		[12.4, '12s'],
		[60, '1m'],
		[150, '3m'],
	])('%s seconds is %s', (seconds, expected) => {
		expect(formatAgo(seconds)).toBe(expected);
	});
});

describe('commercialSegmentAt', () => {
	const segments = [
		{ start_seconds: 10, end_seconds: 20 },
		{ start_seconds: 30, end_seconds: 40 },
	];

	it('includes the start and excludes the end', () => {
		expect(commercialSegmentAt(segments, 10)).toBe(segments[0]);
		expect(commercialSegmentAt(segments, 20)).toBeNull();
		expect(commercialSegmentAt(segments, 39.9)).toBe(segments[1]);
	});
});

describe('captionLinesAt', () => {
	it('prefers display times and drops empty lines', () => {
		const cues = [
			{ start: 0, end: 5, text: 'one\n\ntwo' },
			{ start: 0, end: 1, displayEnd: 6, text: 'stretched' },
			{ start: 20, end: 25, text: 'later' },
		];
		expect(captionLinesAt(cues, 3)).toEqual(['one', 'two', 'stretched']);
		expect(captionLinesAt(cues, 5.5)).toEqual(['stretched']);
		expect(captionLinesAt(cues, 10)).toEqual([]);
	});
});
