import { describe, expect, it } from 'vitest';
import { formatAirDate, isMovieProgram, airDateYear } from './air-date.ts';

describe('formatAirDate', () => {
	it('reads HDHomeRun epoch values as UTC midnight, not the day before', () => {
		// 2001-03-04T00:00:00Z
		expect(formatAirDate(983664000, false, 'en-US')).toBe('Mar 4, 2001');
		expect(formatAirDate('983664000', false, 'en-US')).toBe('Mar 4, 2001');
	});

	it('shows only the year for movies', () => {
		// 2015-01-01T00:00:00Z
		expect(formatAirDate(1420070400, true, 'en-US')).toBe('2015');
		expect(formatAirDate('1991', true, 'en-US')).toBe('1991');
	});

	it('keeps calendar dates as written', () => {
		expect(formatAirDate('2001-03-04', false, 'en-US')).toBe('Mar 4, 2001');
		expect(formatAirDate('1991', false, 'en-US')).toBe('1991');
	});

	it('returns null for missing or unreadable values', () => {
		expect(formatAirDate(null, false)).toBeNull();
		expect(formatAirDate('', false)).toBeNull();
		expect(formatAirDate('not a date', false)).toBeNull();
	});
});

describe('airDateYear', () => {
	it('reads the year from each format', () => {
		expect(airDateYear(1420070400)).toBe(2015);
		expect(airDateYear('2001-03-04')).toBe(2001);
		expect(airDateYear('1991')).toBe(1991);
		expect(airDateYear(null)).toBeNull();
	});
});

describe('isMovieProgram', () => {
	it('spots movies by category or MV id', () => {
		expect(isMovieProgram({ category: 'Movies, Drama' })).toBe(true);
		expect(isMovieProgram({ series_id: 'MV001234' })).toBe(true);
		expect(isMovieProgram({ category: 'Sitcom', series_id: 'EP1' })).toBe(false);
		expect(isMovieProgram({ category_type: 'movies' })).toBe(true);
		expect(isMovieProgram({ is_movie: true })).toBe(true);
	});
});
