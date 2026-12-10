import { api, type RecordingRuleDefaults } from '#lib/api.ts';

let cached: Promise<RecordingRuleDefaults | null> | null = null;

/**
 * The household's default padding for new rules, fetched once per page
 * load. Resolves null if it can't be read — the server still applies the
 * default when a rule leaves padding unset, so callers only lose the hint.
 */
export function loadRecordingPaddingDefaults(): Promise<RecordingRuleDefaults | null> {
	cached ??= Promise.resolve()
		.then(() => api.recordingRuleDefaults())
		.catch(() => {
			cached = null;
			return null;
		});
	return cached;
}

/** Forget the cached defaults, e.g. after an admin changes them. */
export function resetRecordingPaddingDefaults(): void {
	cached = null;
}

/** Compact duration for a padding hint: "0s", "45s", "2 min", "1 min 30s". */
export function formatPaddingSeconds(seconds: number): string {
	const total = Math.max(0, Math.round(seconds));
	const minutes = Math.floor(total / 60);
	const rest = total % 60;
	if (minutes === 0) return `${rest}s`;
	return rest === 0 ? `${minutes} min` : `${minutes} min ${rest}s`;
}

/** Minutes typed in a rule dialog as seconds for the API; blank means "use the default". */
export function paddingMinutesToSeconds(minutes: number | null | undefined): number | undefined {
	if (minutes == null || Number.isNaN(minutes)) return undefined;
	return Math.max(0, Math.round(minutes * 60));
}
