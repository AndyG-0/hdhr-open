import { describe, expect, it } from 'vitest';
import type { HDHomeRunRecordingRule } from '#lib/api.ts';
import {
	buildRecordingRuleIndex,
	findMatchingRecordingRule,
	findMatchingRecordingRuleIndexed,
} from './recording-rules';

function rule(overrides: Partial<HDHomeRunRecordingRule>): HDHomeRunRecordingRule {
	return {
		RecordingRuleID: 'rule-1',
		SeriesID: 'series-1',
		Title: 'Test Show',
		...overrides,
	};
}

describe('findMatchingRecordingRule', () => {
	it('returns null when there are no rules', () => {
		expect(findMatchingRecordingRule(undefined, '5.1', { series_id: 'series-1' })).toBeNull();
		expect(findMatchingRecordingRule([], '5.1', { series_id: 'series-1' })).toBeNull();
	});

	it('matches a ChannelOnly rule by channel number (still requires a SeriesID/DateTimeOnly match)', () => {
		const r = rule({ ChannelOnly: '5.1|5.2', SeriesID: 'series-1' });
		expect(findMatchingRecordingRule([r], '5.1', { series_id: 'series-1' })).toBe(r);
		expect(findMatchingRecordingRule([r], '9.1', { series_id: 'series-1' })).toBeNull();
		expect(findMatchingRecordingRule([r], '5.1', { series_id: 'unrelated' })).toBeNull();
	});

	it('matches a DateTimeOnly rule within a 60s window', () => {
		const r = rule({ DateTimeOnly: 1000 });
		expect(findMatchingRecordingRule([r], undefined, { start: 1030 })).toBe(r);
		expect(findMatchingRecordingRule([r], undefined, { start: 1090 })).toBeNull();
	});

	it('does not fall back to SeriesID matching when DateTimeOnly is set but the airing has no start', () => {
		const r = rule({ DateTimeOnly: 1000, SeriesID: 'series-1' });
		expect(findMatchingRecordingRule([r], undefined, { series_id: 'series-1', start: null })).toBeNull();
	});

	it('falls back to matching by SeriesID', () => {
		const r = rule({ SeriesID: 'series-1' });
		expect(findMatchingRecordingRule([r], undefined, { series_id: 'series-1' })).toBe(r);
		expect(findMatchingRecordingRule([r], undefined, { series_id: 'other' })).toBeNull();
	});

	it('matches an exact-title keyword rule only when the synopsis contains the keyword', () => {
		const r = rule({
			Title: 'College Football',
			SeriesID: 'college football',
			TitleMatchMode: 'exact',
			KeywordQuery: 'Ohio State',
		});
		expect(
			findMatchingRecordingRule([r], undefined, { title: 'College Football', synopsis: 'Ohio State at Michigan' }),
		).toBe(r);
		expect(
			findMatchingRecordingRule([r], undefined, { title: 'College Football', episode_title: 'Ohio State at Michigan' }),
		).toBe(r);
		expect(
			findMatchingRecordingRule([r], undefined, { title: 'College Football', category: 'Ohio State Football' }),
		).toBe(r);
		expect(
			findMatchingRecordingRule([r], undefined, { title: 'College Football', synopsis: 'Purdue at Indiana' }),
		).toBeNull();
		expect(
			findMatchingRecordingRule([r], undefined, { title: 'NFL Football', synopsis: 'Ohio State at Michigan' }),
		).toBeNull();
	});

	it('matches a keyword rule using SeriesID when airing has matching series_id and keyword', () => {
		const r = rule({
			Title: 'College Football',
			SeriesID: 'SH012345',
			KeywordQuery: 'Buckeyes',
		});
		expect(findMatchingRecordingRule([r], undefined, { series_id: 'SH012345', synopsis: 'Go Buckeyes!' })).toBe(r);
		expect(
			findMatchingRecordingRule([r], undefined, { series_id: 'SH012345', synopsis: 'Wolverines vs Spartans' }),
		).toBeNull();
	});

	it('matches a contains-mode title rule via substring', () => {
		const r = rule({ Title: 'College Football', SeriesID: undefined, TitleMatchMode: 'contains' });
		expect(findMatchingRecordingRule([r], undefined, { title: 'College Football: Ohio State at Michigan' })).toBe(r);
		expect(findMatchingRecordingRule([r], undefined, { title: 'NFL Football' })).toBeNull();
	});

	it('never matches a hdhomerun_series_watch rule, even though it carries a bare SeriesID', () => {
		const watch = rule({ SeriesID: 'series-1', provider: 'hdhomerun_series_watch' });
		expect(findMatchingRecordingRule([watch], undefined, { series_id: 'series-1' })).toBeNull();

		// A real single-airing rule the watch spawned (Provider "hdhomerun") still matches normally.
		const spawned = rule({ RecordingRuleID: 'rule-2', DateTimeOnly: 1000, SeriesID: undefined, Provider: 'hdhomerun' });
		expect(findMatchingRecordingRule([watch, spawned], undefined, { start: 1000 })).toBe(spawned);
	});
});

describe('findMatchingRecordingRuleIndexed', () => {
	function find(
		rules: HDHomeRunRecordingRule[],
		channelNumber: string | undefined,
		airing: Parameters<typeof findMatchingRecordingRule>[2],
	) {
		return findMatchingRecordingRuleIndexed(buildRecordingRuleIndex(rules), channelNumber, airing);
	}

	it('returns null when there are no rules', () => {
		expect(find([], '5.1', { series_id: 'series-1' })).toBeNull();
		expect(
			findMatchingRecordingRuleIndexed(buildRecordingRuleIndex(undefined), '5.1', { series_id: 'series-1' }),
		).toBeNull();
	});

	it('matches a ChannelOnly pipe-list rule by channel number (still requires a SeriesID/DateTimeOnly match)', () => {
		const r = rule({ ChannelOnly: '5.1|5.2', SeriesID: 'series-1' });
		expect(find([r], '5.1', { series_id: 'series-1' })).toBe(r);
		expect(find([r], '5.2', { series_id: 'series-1' })).toBe(r);
		expect(find([r], '9.1', { series_id: 'series-1' })).toBeNull();
		expect(find([r], '5.1', { series_id: 'unrelated' })).toBeNull();
	});

	it('matches a DateTimeOnly rule within a 60s window, straddling minute-bucket boundaries', () => {
		const r = rule({ DateTimeOnly: 1000, SeriesID: undefined });
		expect(find([r], undefined, { start: 1000 + 59 })).toBe(r);
		expect(find([r], undefined, { start: 1000 - 59 })).toBe(r);
		expect(find([r], undefined, { start: 1000 + 60 })).toBeNull();
		expect(find([r], undefined, { start: 1000 + 61 })).toBeNull();
	});

	it('does not fall back to SeriesID matching when DateTimeOnly is set but the airing has no start', () => {
		const r = rule({ DateTimeOnly: 1000, SeriesID: 'series-1' });
		expect(find([r], undefined, { series_id: 'series-1', start: null })).toBeNull();
	});

	it('falls back to matching by SeriesID', () => {
		const r = rule({ SeriesID: 'series-1' });
		expect(find([r], undefined, { series_id: 'series-1' })).toBe(r);
		expect(find([r], undefined, { series_id: 'other' })).toBeNull();
	});

	it('first-wins ordering: an earlier rule beats a later one sharing the same channel+minute key', () => {
		const first = rule({ RecordingRuleID: 'rule-first', DateTimeOnly: 1000, SeriesID: undefined, ChannelOnly: '5.1' });
		const second = rule({
			RecordingRuleID: 'rule-second',
			DateTimeOnly: 1000,
			SeriesID: undefined,
			ChannelOnly: '5.1',
		});
		expect(find([first, second], '5.1', { start: 1000 })).toBe(first);
		expect(find([second, first], '5.1', { start: 1000 })).toBe(second);
	});

	it('first-wins ordering across rule types: a later SeriesID rule loses to an earlier DateTimeOnly rule matching the same airing', () => {
		const timeRule = rule({ RecordingRuleID: 'time-rule', DateTimeOnly: 1000, SeriesID: undefined });
		const seriesRule = rule({ RecordingRuleID: 'series-rule', SeriesID: 'series-1' });
		const airing = { start: 1000, series_id: 'series-1' };

		expect(find([timeRule, seriesRule], undefined, airing)).toBe(timeRule);
		expect(find([seriesRule, timeRule], undefined, airing)).toBe(seriesRule);
	});

	it('matches the original findMatchingRecordingRule behavior across a mixed rule set', () => {
		const rules = [
			rule({ RecordingRuleID: 'r1', ChannelOnly: '5.1', DateTimeOnly: 2000, SeriesID: undefined }),
			rule({ RecordingRuleID: 'r2', SeriesID: 'series-2' }),
			rule({ RecordingRuleID: 'r3', ChannelOnly: '9.1|9.2', SeriesID: 'series-3' }),
		];
		const cases: [string | undefined, Parameters<typeof findMatchingRecordingRule>[2]][] = [
			['5.1', { start: 2000 }],
			['5.1', { start: 2100 }],
			[undefined, { series_id: 'series-2' }],
			['9.2', { series_id: 'series-3' }],
			['9.9', { series_id: 'series-3' }],
		];
		for (const [channel, airing] of cases) {
			expect(find(rules, channel, airing)).toBe(findMatchingRecordingRule(rules, channel, airing));
		}
	});

	it('matches an exact-title keyword rule only when the synopsis contains the keyword', () => {
		const r = rule({
			Title: 'College Football',
			SeriesID: 'college football',
			TitleMatchMode: 'exact',
			KeywordQuery: 'Ohio State',
		});
		expect(find([r], undefined, { title: 'College Football', synopsis: 'Ohio State at Michigan' })).toBe(r);
		expect(find([r], undefined, { title: 'College Football', synopsis: 'Purdue at Indiana' })).toBeNull();
	});

	it('matches a contains-mode title rule via substring, via the linear keyword-rule fallback', () => {
		const r = rule({ Title: 'College Football', SeriesID: undefined, TitleMatchMode: 'contains' });
		expect(find([r], undefined, { title: 'College Football: Ohio State at Michigan' })).toBe(r);
		expect(find([r], undefined, { title: 'NFL Football' })).toBeNull();
	});

	it('matches a standard series rule by title when airing has no series_id (e.g. XMLTV)', () => {
		const r = rule({
			RecordingRuleID: 'r_xmltv',
			Title: 'Evening News',
			SeriesID: 'Evening News',
			TitleMatchMode: 'exact',
		});
		expect(find([r], undefined, { title: 'Evening News', series_id: null })).toBe(r);
		expect(findMatchingRecordingRule([r], undefined, { title: 'Evening News', series_id: null })).toBe(r);
		expect(find([r], undefined, { title: 'Morning News', series_id: null })).toBeNull();
	});

	it('matches a channel-restricted series rule by title without keywords', () => {
		const r = rule({
			RecordingRuleID: 'r_ch_title',
			Title: 'Doctor Who',
			SeriesID: 'auto',
			ChannelOnly: '4.1',
		});
		expect(find([r], '4.1', { title: 'Doctor Who' })).toBe(r);
		expect(findMatchingRecordingRule([r], '4.1', { title: 'Doctor Who' })).toBe(r);
		expect(find([r], '5.1', { title: 'Doctor Who' })).toBeNull();
	});

	it('does not match a RecentOnly rule against a known rerun airing (is_new: false), but still matches the original', () => {
		// A guide can list the same new episode twice in one night around a
		// local news break; only the is_new:true one is the real recording a
		// "new episodes only" rule will actually capture.
		const r = rule({ SeriesID: 'series-1', RecentOnly: 1 });
		expect(find([r], undefined, { series_id: 'series-1', is_new: true })).toBe(r);
		expect(find([r], undefined, { series_id: 'series-1', is_new: false })).toBeNull();
		expect(findMatchingRecordingRule([r], undefined, { series_id: 'series-1', is_new: true })).toBe(r);
		expect(findMatchingRecordingRule([r], undefined, { series_id: 'series-1', is_new: false })).toBeNull();
		// Freshness unknown (no guide source reported is_new) still matches —
		// only an explicit rerun (is_new === false) should suppress it.
		expect(find([r], undefined, { series_id: 'series-1' })).toBe(r);
	});

	it('never matches a hdhomerun_series_watch rule, even though it carries a bare SeriesID', () => {
		const watch = rule({ SeriesID: 'series-1', Provider: 'hdhomerun_series_watch' });
		expect(find([watch], undefined, { series_id: 'series-1' })).toBeNull();
		expect(findMatchingRecordingRule([watch], undefined, { series_id: 'series-1' })).toBeNull();
	});
});
