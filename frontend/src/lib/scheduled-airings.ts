import type { ScheduledAiring } from '#lib/api.ts';

export type ScheduledAiringIndex = Map<string, ScheduledAiring>;

function key(channelNumber: string, start: number): string {
	return `${channelNumber}:${Math.round(start)}`;
}

/** Looks up scheduled airings by channel and start, for guide cells. */
export function indexScheduledAirings(airings: ScheduledAiring[]): ScheduledAiringIndex {
	const index: ScheduledAiringIndex = new Map();
	for (const airing of airings) {
		const k = key(airing.channel_number, airing.start);
		// Skipped for one rule, but recording for another.
		if (index.has(k) && airing.status === 'cancelled') continue;
		index.set(k, airing);
	}
	return index;
}

export function findScheduledAiring(
	index: ScheduledAiringIndex,
	channelNumber: string,
	start: number | null | undefined,
): ScheduledAiring | null {
	return start == null ? null : (index.get(key(channelNumber, start)) ?? null);
}
