import type { HDHomeRunGuideEntry } from '#lib/api.ts';

/** A movie has no series: a rule for one would record its every showing. */
export function canRecordSeries(airing: HDHomeRunGuideEntry | null | undefined): boolean {
	return Boolean(airing && !airing.is_movie && (airing.series_id || airing.title));
}

interface Label {
	id: string;
	values?: Record<string, string>;
}

export function recordOneLabel(airing: HDHomeRunGuideEntry | null | undefined): Label {
	if (airing?.is_movie) return { id: 'hdhomerun.detail.record_movie' };
	if (airing?.matchup_teams) return { id: 'hdhomerun.detail.record_game' };
	return { id: 'hdhomerun.detail.record_episode' };
}

/** A game's series is its whole league. */
export function recordSeriesLabel(airing: HDHomeRunGuideEntry | null | undefined): Label {
	if (airing?.matchup_teams) return { id: 'hdhomerun.detail.record_all_games', values: { title: airing.title } };
	return { id: 'hdhomerun.detail.record_series' };
}
