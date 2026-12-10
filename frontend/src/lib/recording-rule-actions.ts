import type { HDHomeRunRecordingRule, RecordingRuleOptions } from '#lib/api.ts';

export interface EpisodeRulePayloadParams {
	seriesId?: string | null;
	channel?: string | null;
	startTime?: number | null;
	options?: RecordingRuleOptions;
}

export function buildEpisodeRulePayload(
	paramsOrSeriesId?: EpisodeRulePayloadParams | string | null,
	channelNumber?: string | null,
	startTime?: number | null,
	options?: RecordingRuleOptions,
) {
	if (paramsOrSeriesId && typeof paramsOrSeriesId === 'object') {
		const effectiveOptions = paramsOrSeriesId.options ?? {};
		const effectiveChannel =
			effectiveOptions.channel !== undefined ? effectiveOptions.channel : paramsOrSeriesId.channel;
		return {
			series_id: paramsOrSeriesId.seriesId || 'auto',
			channel: effectiveChannel,
			date_time: paramsOrSeriesId.startTime ?? undefined,
			title: effectiveOptions.title,
			start_padding: effectiveOptions.startPadding,
			end_padding: effectiveOptions.endPadding,
			recent_only: effectiveOptions.recentOnly,
			max_episodes_to_keep: effectiveOptions.maxEpisodesToKeep,
			server: effectiveOptions.server,
			comskip_override: effectiveOptions.comskipOverride,
			commercial_cut_override: effectiveOptions.commercialCutOverride,
		};
	}

	const effectiveOptions = options ?? {};
	const effectiveChannel = effectiveOptions.channel !== undefined ? effectiveOptions.channel : channelNumber;
	return {
		series_id: paramsOrSeriesId || 'auto',
		channel: effectiveChannel,
		date_time: startTime ?? undefined,
		title: effectiveOptions.title,
		start_padding: effectiveOptions.startPadding,
		end_padding: effectiveOptions.endPadding,
		recent_only: effectiveOptions.recentOnly,
		max_episodes_to_keep: effectiveOptions.maxEpisodesToKeep,
		server: effectiveOptions.server,
		comskip_override: effectiveOptions.comskipOverride,
		commercial_cut_override: effectiveOptions.commercialCutOverride,
	};
}

export interface SeriesRulePayloadParams {
	seriesId?: string | null;
	channel?: string | null;
	options?: RecordingRuleOptions;
}

export function buildSeriesRulePayload(
	paramsOrSeriesId?: SeriesRulePayloadParams | string | null,
	channelNumber?: string | null,
	options?: RecordingRuleOptions,
) {
	if (paramsOrSeriesId && typeof paramsOrSeriesId === 'object') {
		const effectiveOptions = paramsOrSeriesId.options ?? {};
		const effectiveChannel =
			effectiveOptions.channel !== undefined ? effectiveOptions.channel : paramsOrSeriesId.channel;
		return {
			series_id: paramsOrSeriesId.seriesId || 'auto',
			channel: effectiveChannel,
			title: effectiveOptions.title,
			title_match_mode: effectiveOptions.titleMatchMode,
			keyword_query: effectiveOptions.keywordQuery,
			start_padding: effectiveOptions.startPadding,
			end_padding: effectiveOptions.endPadding,
			recent_only: effectiveOptions.recentOnly,
			max_episodes_to_keep: effectiveOptions.maxEpisodesToKeep,
			server: effectiveOptions.server,
			comskip_override: effectiveOptions.comskipOverride,
			commercial_cut_override: effectiveOptions.commercialCutOverride,
		};
	}

	const effectiveOptions = options ?? {};
	const effectiveChannel = effectiveOptions.channel !== undefined ? effectiveOptions.channel : channelNumber;
	return {
		series_id: paramsOrSeriesId || 'auto',
		channel: effectiveChannel,
		title: effectiveOptions.title,
		title_match_mode: effectiveOptions.titleMatchMode,
		keyword_query: effectiveOptions.keywordQuery,
		start_padding: effectiveOptions.startPadding,
		end_padding: effectiveOptions.endPadding,
		recent_only: effectiveOptions.recentOnly,
		max_episodes_to_keep: effectiveOptions.maxEpisodesToKeep,
		server: effectiveOptions.server,
		comskip_override: effectiveOptions.comskipOverride,
		commercial_cut_override: effectiveOptions.commercialCutOverride,
	};
}

export function buildUpdateRulePayload(options: RecordingRuleOptions) {
	return {
		channel: options.channel,
		title: options.title,
		title_match_mode: options.titleMatchMode,
		keyword_query: options.keywordQuery,
		start_padding: options.startPadding,
		end_padding: options.endPadding,
		recent_only: options.recentOnly,
		max_episodes_to_keep: options.maxEpisodesToKeep,
		server: options.server,
		comskip_override: options.comskipOverride,
		commercial_cut_override: options.commercialCutOverride,
	};
}

export function findNewFallbackRule(
	previousRules: HDHomeRunRecordingRule[] | Set<string>,
	updatedRules: HDHomeRunRecordingRule[],
): HDHomeRunRecordingRule | null {
	const previousIds =
		previousRules instanceof Set ? previousRules : new Set(previousRules.map((r) => r.RecordingRuleID));
	const newlyCreated = updatedRules.filter((r) => !previousIds.has(r.RecordingRuleID));
	return newlyCreated.find((r) => r.fallback_reason || r.FallbackReason) ?? null;
}

// Mirrors backend app.integrations.hdhomerun_series_watch.FREE_TIER_SERIES_FALLBACK_REASON:
// a recurring rule skipped the HDHomeRun DVR because the account is free and
// the admin hasn't opted in to the series workaround.
export const FREE_TIER_SERIES_FALLBACK_REASON = 'hdhomerun_free_tier_series';

// Mirrors backend app.dvr.rule_engine.HDHOMERUN_REJECTED_FALLBACK_REASON.
export const REJECTED_FALLBACK_REASON = 'hdhomerun_rejected';

function fallbackKeySuffix(rule: HDHomeRunRecordingRule): string {
	switch (rule.fallback_reason || rule.FallbackReason) {
		case FREE_TIER_SERIES_FALLBACK_REASON:
			return '_free_tier_series';
		case REJECTED_FALLBACK_REASON:
			return '_rejected';
		default:
			return '';
	}
}

/** i18n key for the "scheduled on Built-in instead" notice, by fallback reason. */
export function fallbackNotificationKey(rule: HDHomeRunRecordingRule): string {
	return `hdhomerun.detail.fallback_notification${fallbackKeySuffix(rule)}`;
}

/** i18n key for the fallback badge tooltip, by fallback reason. */
export function fallbackTooltipKey(rule: HDHomeRunRecordingRule): string {
	return `hdhomerun.detail.fallback_tooltip${fallbackKeySuffix(rule)}`;
}
