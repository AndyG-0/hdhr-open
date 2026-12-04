/**
 * Original air dates arrive in three shapes:
 * - HDHomeRun cloud: epoch seconds at UTC midnight (a number, or a numeric string once stored).
 *   Movies use Jan 1 of the release year.
 * - Schedules Direct / XMLTV: `YYYY-MM-DD`.
 * - XMLTV movies: a bare `YYYY`.
 */
export type AirDateValue = number | string | null | undefined;

type Parsed = { year: number; month?: number; day?: number };

function parse(value: AirDateValue): Parsed | null {
	if (value === null || value === undefined || value === '') return null;
	const text = String(value).trim();
	if (/^\d{4}$/.test(text)) return { year: Number(text) };
	const ymd = /^(\d{4})-(\d{2})-(\d{2})/.exec(text);
	if (ymd) return { year: Number(ymd[1]), month: Number(ymd[2]), day: Number(ymd[3]) };
	if (/^-?\d+(\.\d+)?$/.test(text)) {
		const d = new Date(Number(text) * 1000);
		if (isNaN(d.getTime())) return null;
		return { year: d.getUTCFullYear(), month: d.getUTCMonth() + 1, day: d.getUTCDate() };
	}
	return null;
}

export function airDateYear(value: AirDateValue): number | null {
	return parse(value)?.year ?? null;
}

/** The air date as a short date, or just the year for a movie. Calendar dates never shift by time zone. */
export function formatAirDate(value: AirDateValue, isMovie: boolean, locale?: string | string[]): string | null {
	const parsed = parse(value);
	if (!parsed) return null;
	if (isMovie || parsed.month === undefined || parsed.day === undefined) return String(parsed.year);
	return new Date(Date.UTC(parsed.year, parsed.month - 1, parsed.day)).toLocaleDateString(locale ?? [], {
		year: 'numeric',
		month: 'short',
		day: 'numeric',
		timeZone: 'UTC',
	});
}

/** Epoch seconds of the air date's calendar day (UTC midnight), for comparing with an airing's start. */
export function airDateEpoch(value: AirDateValue): number | null {
	const parsed = parse(value);
	if (!parsed) return null;
	return Date.UTC(parsed.year, (parsed.month ?? 1) - 1, parsed.day ?? 1) / 1000;
}

export function isMovieProgram(program: {
	category?: string | null;
	series_id?: string | null;
	category_type?: string | null;
	is_movie?: boolean | null;
}): boolean {
	if (program.is_movie) return true;
	if (program.category_type === 'movies') return true;
	if (program.series_id?.startsWith('MV')) return true;
	return /\bmovies?\b/i.test(program.category ?? '');
}
