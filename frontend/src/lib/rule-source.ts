/** Which recording rule a built-in DVR recording or upcoming airing came from. */
export type RuleSource = 'series' | 'keyword' | 'single' | 'sports_team' | 'sports_top25';

type Translate = (key: string, options?: { values?: Record<string, string> }) => string;

/**
 * A short line naming the rule, e.g. "Recorded for Arizona Cardinals".
 * A one-time rule says nothing the title doesn't, so it gets no line.
 */
export function ruleSourceLabel(
	t: Translate,
	source: RuleSource | null | undefined,
	title: string | null | undefined,
): string | null {
	if (!source || !title) return null;
	switch (source) {
		case 'sports_team':
		case 'sports_top25':
			return t('hdhomerun.detail.recorded_for', { values: { name: title } });
		case 'series':
			return t('hdhomerun.detail.recorded_by_series', { values: { title } });
		case 'keyword':
			return t('hdhomerun.detail.recorded_by_keyword', { values: { query: title } });
		default:
			return null;
	}
}
