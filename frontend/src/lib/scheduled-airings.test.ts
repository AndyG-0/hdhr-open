import { describe, expect, it } from 'vitest';
import type { ScheduledAiring } from '#lib/api.ts';
import { findScheduledAiring, indexScheduledAirings } from './scheduled-airings';

function airing(overrides: Partial<ScheduledAiring>): ScheduledAiring {
	return {
		id: 'a',
		rule_id: 'r',
		title: 'Show',
		episode_title: null,
		season_number: null,
		episode_number: null,
		channel_number: '7.1',
		start: 1000,
		record_start: 970,
		record_end: 4600,
		status: 'scheduled',
		...overrides,
	};
}

describe('findScheduledAiring', () => {
	it('matches channel and start', () => {
		const index = indexScheduledAirings([airing({})]);
		expect(findScheduledAiring(index, '7.1', 1000)?.id).toBe('a');
		expect(findScheduledAiring(index, '7.2', 1000)).toBeNull();
		expect(findScheduledAiring(index, '7.1', 2000)).toBeNull();
		expect(findScheduledAiring(index, '7.1', null)).toBeNull();
	});

	it('prefers one that will record over a skipped one', () => {
		const skipped = airing({ id: 'skipped', status: 'cancelled' });
		const recording = airing({ id: 'recording' });
		for (const order of [
			[skipped, recording],
			[recording, skipped],
		]) {
			expect(findScheduledAiring(indexScheduledAirings(order), '7.1', 1000)?.id).toBe('recording');
		}
	});
});
