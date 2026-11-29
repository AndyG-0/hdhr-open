import type { HDHomeRunFullGuideChannel, HDHomeRunGuideEntry } from '#lib/api.ts';

export const PX_PER_SEC = 4 / 60; // 4px per minute — a 30-minute slot is 120px wide.
export const MIN_CELL_WIDTH = 90;
export const HOUR_SECONDS = 3600;
export const DAY_SECONDS = 86400;

export interface TimeRange {
	start: number;
	end: number;
}

// The span of time the guide covers, from the loaded airings.
export function computeWindowBounds(fullGuide: HDHomeRunFullGuideChannel[] | null, nowSeconds: number): TimeRange {
	let minStart = nowSeconds - 2 * HOUR_SECONDS;
	let maxEnd = nowSeconds + 4 * HOUR_SECONDS;
	const earliestAllowed = nowSeconds - 6 * HOUR_SECONDS;
	for (const entry of fullGuide ?? []) {
		for (const airing of entry.airings) {
			if (airing.start != null) minStart = Math.min(minStart, airing.start);
			if (airing.end != null) maxEnd = Math.max(maxEnd, airing.end);
		}
	}
	minStart = Math.max(minStart, earliestAllowed);
	// Align to the half hour for a cleaner ruler.
	const start = Math.floor(minStart / 1800) * 1800;
	return { start, end: maxEnd };
}

export function computeHourMarks({ start, end }: TimeRange): { seconds: number; label: string }[] {
	const marks: { seconds: number; label: string }[] = [];
	let t = Math.ceil(start / HOUR_SECONDS) * HOUR_SECONDS;
	for (; t < end; t += HOUR_SECONDS) {
		marks.push({ seconds: t, label: new Date(t * 1000).toLocaleTimeString([], { hour: 'numeric' }) });
	}
	return marks;
}

export interface DayLabels {
	today: string;
	tomorrow: string;
}

export function dayLabel(seconds: number, labels: DayLabels): string {
	const date = new Date(seconds * 1000);
	const startOfToday = new Date();
	startOfToday.setHours(0, 0, 0, 0);
	const diffDays = Math.floor((date.getTime() - startOfToday.getTime()) / (DAY_SECONDS * 1000));
	if (diffDays === 0) return labels.today;
	if (diffDays === 1) return labels.tomorrow;
	return date.toLocaleDateString([], { weekday: 'short', month: 'short', day: 'numeric' });
}

export interface DayMark {
	seconds: number;
	left: number;
	width: number;
	label: string;
}

// Segments the ruler into local-midnight-to-midnight spans so each day
// gets its own labeled header bar above the hour marks.
export function computeDayMarks({ start, end }: TimeRange, labels: DayLabels): DayMark[] {
	const marks: DayMark[] = [];
	const firstDayStart = new Date(start * 1000);
	firstDayStart.setHours(0, 0, 0, 0);
	let t = Math.floor(firstDayStart.getTime() / 1000);
	while (t < end) {
		const nextDayStart = new Date(t * 1000);
		nextDayStart.setDate(nextDayStart.getDate() + 1);
		const nextT = Math.floor(nextDayStart.getTime() / 1000);
		const segStart = Math.max(t, start);
		const segEnd = Math.min(nextT, end);
		if (segEnd > segStart) {
			marks.push({
				seconds: segStart,
				left: (segStart - start) * PX_PER_SEC,
				width: (segEnd - segStart) * PX_PER_SEC,
				label: dayLabel(t, labels),
			});
		}
		t = nextT;
	}
	return marks;
}

export function airingOverlapsRange(airing: HDHomeRunGuideEntry, start: number, end: number): boolean {
	return airing.start != null && airing.end != null && airing.start < end && airing.end > start;
}

export interface CellLayout {
	airing: HDHomeRunGuideEntry;
	left: number;
	width: number;
}

export function computeCellLayout(airings: HDHomeRunGuideEntry[], windowStart: number, windowEnd: number): CellLayout[] {
	const layouts: CellLayout[] = [];
	for (const airing of airings) {
		if (airing.start == null || airing.end == null) continue;
		const start = Math.max(airing.start, windowStart);
		const end = Math.min(airing.end, windowEnd);
		if (end <= start) continue;
		layouts.push({
			airing,
			left: (start - windowStart) * PX_PER_SEC,
			width: Math.max((end - start) * PX_PER_SEC, MIN_CELL_WIDTH),
		});
	}
	return layouts;
}

export function mergeAiringsWithNowNext(
	guideAirings: HDHomeRunGuideEntry[],
	nowAiring?: HDHomeRunGuideEntry | null,
	nextAiring?: HDHomeRunGuideEntry | null,
): HDHomeRunGuideEntry[] {
	const result = [...guideAirings];

	function overlaps(candidate: HDHomeRunGuideEntry): boolean {
		if (candidate.start == null || candidate.end == null) return false;
		return result.some(
			(a) => a.start != null && a.end != null && a.start < candidate.end! && a.end! > candidate.start!,
		);
	}

	if (nowAiring && nowAiring.start != null && nowAiring.end != null && !overlaps(nowAiring)) {
		result.push(nowAiring);
	}
	if (nextAiring && nextAiring.start != null && nextAiring.end != null && !overlaps(nextAiring)) {
		result.push(nextAiring);
	}

	return result.sort((a, b) => (a.start ?? 0) - (b.start ?? 0));
}

// Per-row layout cache: without this, mergeAiringsWithNowNext +
// computeCellLayout re-run for every windowed row on every scroll frame,
// even though a given row's inputs (its airings + the visible time
// window) usually haven't changed since the last frame. visibleTimeRange
// is rounded to a coarse grain so small scroll deltas that don't change
// which airings are relevant still hit the cache. The quantum is in
// guide-time seconds, and PX_PER_SEC (4px/min) means 900 guide-seconds
// is ~60 screen px — comfortably under the ≥600px horizontal overscan
// buffer, so the cache still refreshes well before an unrendered airing
// could become visible. (This used to be 30s, i.e. ~2 screen px — fine
// grained enough that almost any real scroll motion invalidated every
// visible row's cache on every animation frame, which was the actual
// cause of the multi-second freeze during horizontal scrolling.)
const ROW_CACHE_TIME_QUANTUM_SEC = 900;
interface RowLayoutCacheEntry {
	airingsRef: HDHomeRunGuideEntry[] | undefined;
	nowRef: HDHomeRunGuideEntry | null | undefined;
	nextRef: HDHomeRunGuideEntry | null | undefined;
	timeKey: string;
	cells: CellLayout[];
}

function quantize(value: number): number {
	return Math.floor(value / ROW_CACHE_TIME_QUANTUM_SEC) * ROW_CACHE_TIME_QUANTUM_SEC;
}

export class RowLayoutCache {
	#rows = new Map<string, RowLayoutCacheEntry>();

	cells(
		channelNumber: string,
		guideAirings: HDHomeRunGuideEntry[] | undefined,
		nowAiring: HDHomeRunGuideEntry | null | undefined,
		nextAiring: HDHomeRunGuideEntry | null | undefined,
		windowBounds: TimeRange,
		visibleTimeRange: TimeRange,
	): CellLayout[] {
		const timeKey = `${quantize(visibleTimeRange.start)}|${quantize(visibleTimeRange.end)}|${windowBounds.start}|${windowBounds.end}`;
		const cached = this.#rows.get(channelNumber);
		if (
			cached &&
			cached.airingsRef === guideAirings &&
			cached.nowRef === nowAiring &&
			cached.nextRef === nextAiring &&
			cached.timeKey === timeKey
		) {
			return cached.cells;
		}
		const airings = mergeAiringsWithNowNext(guideAirings ?? [], nowAiring, nextAiring);
		const visibleAirings = airings.filter((a) => airingOverlapsRange(a, visibleTimeRange.start, visibleTimeRange.end));
		const cells = computeCellLayout(visibleAirings, windowBounds.start, windowBounds.end);
		this.#rows.set(channelNumber, {
			airingsRef: guideAirings,
			nowRef: nowAiring,
			nextRef: nextAiring,
			timeKey,
			cells,
		});
		return cells;
	}

	// Drops rows that have scrolled out of the windowed range so the cache
	// doesn't grow unbounded over a long session.
	keepOnly(channelNumbers: Set<string>) {
		for (const key of this.#rows.keys()) {
			if (!channelNumbers.has(key)) this.#rows.delete(key);
		}
	}
}

export function formatCellTime(seconds: number | null): string {
	if (seconds === null) return '';
	return new Date(seconds * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
}
