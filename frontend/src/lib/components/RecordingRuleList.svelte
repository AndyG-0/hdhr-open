<script lang="ts">
	import type { HDHomeRunRecordingRule } from '#lib/api.ts';
	import { fallbackTooltipKey } from '#lib/recording-rule-actions.ts';
	import { _ } from 'svelte-i18n';

	interface Props {
		rules: HDHomeRunRecordingRule[];
		loadingRuleId: string | null;
		onEdit: (rule: HDHomeRunRecordingRule) => void;
		onCancel: (rule: HDHomeRunRecordingRule) => void;
	}

	let { rules, loadingRuleId, onEdit, onCancel }: Props = $props();

	function formatDate(seconds: number | null): string {
		if (seconds === null) return '';
		const date = new Date(seconds * 1000);
		return date.toLocaleString([], {
			year: date.getFullYear() === new Date().getFullYear() ? undefined : 'numeric',
			month: 'short',
			day: 'numeric',
			hour: 'numeric',
			minute: '2-digit',
		});
	}
</script>

{#if rules.length > 0}
	<div class="recording-rules">
		{#each rules as rule (rule.RecordingRuleID)}
			<div class="rule-card">
				<div class="rule-title">{rule.DisplayTitle || rule.Title}</div>
				<div class="rule-details">
					<span
						class="rule-server-badge {rule.provider ?? rule.Provider ?? 'builtin'}"
						title={(rule.provider ?? rule.Provider) === 'hdhomerun_series_watch'
							? $_('hdhomerun.detail.server_badge_series_watch_tooltip')
							: undefined}
					>
						{(rule.provider ?? rule.Provider) === 'hdhomerun'
							? $_('hdhomerun.detail.server_badge_hdhomerun')
							: (rule.provider ?? rule.Provider) === 'hdhomerun_series_watch'
								? $_('hdhomerun.detail.server_badge_series_watch')
								: $_('hdhomerun.detail.server_badge_builtin')}
					</span>
					{#if rule.paused || rule.Paused}
						<span class="rule-badge paused" title={$_('hdhomerun.detail.series_watch_paused_tooltip')}>
							{$_('hdhomerun.detail.series_watch_paused_badge')}
						</span>
					{/if}
					{#if rule.SportsGuideState}
						<span
							class="rule-badge"
							class:fallback={rule.SportsGuideState === 'not_on_channel'}
							title={$_(`hdhomerun.detail.sports_${rule.SportsGuideState}_tooltip`)}
						>
							{$_(`hdhomerun.detail.sports_${rule.SportsGuideState}_badge`)}
						</span>
					{/if}
					{#if rule.fallback_reason || rule.FallbackReason}
						<span
							class="rule-badge fallback"
							title={$_(fallbackTooltipKey(rule))}
						>
							{$_('hdhomerun.detail.fallback_badge')}
						</span>
					{/if}
					<span class="rule-badge">
						{#if rule.SportsTeam}
							{$_('hdhomerun.detail.sports_game_rule', { values: { team: rule.SportsTeam } })}
						{:else}
							{rule.DateTimeOnly ? $_('hdhomerun.detail.single_airing_rule') : $_('hdhomerun.detail.series_rule')}
						{/if}
					</span>
					<span class="rule-channel">Ch: {rule.ChannelOnly || $_('hdhomerun.detail.channel_mode_any')}</span>
					{#if rule.DateTimeOnly}<span class="rule-time">{formatDate(rule.DateTimeOnly)}</span>{/if}
					{#if rule.StartPadding || rule.EndPadding}
						<span class="rule-padding">
							{$_('hdhomerun.detail.padding_summary', {
								values: {
									start: Math.round((rule.StartPadding ?? 0) / 60),
									end: Math.round((rule.EndPadding ?? 0) / 60),
								},
							})}
						</span>
					{/if}
					{#if rule.MaxEpisodesToKeep}
						<span class="rule-retention">
							{$_('hdhomerun.detail.retention_summary', { values: { count: rule.MaxEpisodesToKeep } })}
						</span>
					{/if}
					{#if rule.TitleMatchMode === 'contains'}
						<span class="rule-badge">{$_('hdhomerun.detail.keyword_rule_match_contains')}</span>
					{/if}
					{#if rule.KeywordQuery}
						<span class="rule-badge">
							{$_('hdhomerun.detail.keyword_rule_badge', { values: { keywords: rule.KeywordQuery } })}
						</span>
					{/if}
				</div>
				<div class="rule-card-actions">
					<button
						class="edit-rule-btn"
						disabled={loadingRuleId === rule.RecordingRuleID}
						onclick={() => onEdit(rule)}
					>
						⚙️ {$_('hdhomerun.detail.recording_options')}
					</button>
					<button
						class="cancel-rule-btn"
						disabled={loadingRuleId === rule.RecordingRuleID}
						onclick={() => onCancel(rule)}
					>
						{$_('hdhomerun.detail.cancel_recording')}
					</button>
				</div>
			</div>
		{/each}
	</div>
{:else}
	<p class="hint">{$_('hdhomerun.detail.no_scheduled_recordings')}</p>
{/if}

<style>
	.hint {
		color: var(--color-text-muted);
	}

	.recording-rules {
		display: flex;
		flex-direction: column;
		gap: 0.5rem;
		margin: 0.5rem 0 1.5rem;
	}

	.rule-card {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 1rem;
		background: var(--color-surface);
		border: 1px solid var(--color-border);
		border-radius: 0.5rem;
		padding: 0.6rem 0.85rem;
	}

	.rule-title {
		flex: 0 0 20rem;
		width: 20rem;
		min-width: 0;
		font-weight: 600;
		white-space: normal;
		overflow-wrap: break-word;
	}

	@media (max-width: 30rem) {
		.rule-title {
			flex: 1 1 100%;
			width: 100%;
		}
	}

	.rule-details {
		display: flex;
		flex: 1 1 auto;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.5rem;
		font-size: 0.85rem;
		color: var(--color-text-muted);
	}

	.rule-badge {
		border: 1px solid var(--color-border);
		border-radius: 0.3rem;
		padding: 0.1rem 0.35rem;
		font-size: 0.75rem;
	}

	.rule-badge.fallback {
		background: rgba(224, 160, 90, 0.15);
		color: var(--color-warning, #e0a05a);
		border-color: rgba(224, 160, 90, 0.4);
		font-weight: 600;
	}

	.rule-badge.paused {
		color: var(--color-text-muted);
		border-style: dashed;
		font-weight: 600;
	}

	.rule-card-actions {
		display: flex;
		align-items: center;
		gap: 0.4rem;
		flex-shrink: 0;
	}

	.edit-rule-btn {
		flex-shrink: 0;
		background: none;
		border: 1px solid var(--color-border);
		color: var(--color-text);
		border-radius: 0.4rem;
		padding: 0.25rem 0.6rem;
		font-size: 0.8rem;
		cursor: pointer;
	}

	.cancel-rule-btn {
		flex-shrink: 0;
		background: none;
		border: 1px solid var(--color-border);
		color: var(--color-error, #e05a5a);
		border-radius: 0.4rem;
		padding: 0.25rem 0.6rem;
		font-size: 0.8rem;
		cursor: pointer;
	}

	.rule-server-badge {
		font-size: 0.72rem;
		padding: 0.1rem 0.4rem;
		border-radius: 0.3rem;
		font-weight: 500;
		text-transform: uppercase;
		letter-spacing: 0.03em;
		background: var(--color-surface);
		border: 1px solid var(--color-border);
		color: var(--color-text-muted);
	}

	.rule-server-badge.hdhomerun {
		border-color: var(--color-accent);
		color: var(--color-accent);
	}

	.rule-server-badge.hdhomerun_series_watch {
		border-color: var(--color-warning, #d9a441);
		color: var(--color-warning, #d9a441);
	}
</style>
