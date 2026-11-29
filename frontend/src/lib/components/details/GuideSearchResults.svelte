<script lang="ts">
	import { _ } from 'svelte-i18n';
	import type { HDHomeRunChannel, HDHomeRunGuideEntry } from '#lib/api.ts';
	import { dayLabel, formatCellTime } from '#lib/guide-grid-layout.ts';
	import type { SearchResultItem } from '#lib/guide-search.ts';

	interface Props {
		results: SearchResultItem[];
		query: string;
		onClear: () => void;
		onWatch: (channel: HDHomeRunChannel) => void;
		onShowInGrid: (airing: HDHomeRunGuideEntry, channel: HDHomeRunChannel) => void;
		onOpenOptions: (airing: HDHomeRunGuideEntry, channel: HDHomeRunChannel) => void;
	}

	let { results, query, onClear, onWatch, onShowInGrid, onOpenOptions }: Props = $props();

	function formatSearchResultTime(start: number | null, end: number | null): string {
		if (start === null) return '';
		const timeSpan = formatCellTime(start) + (end !== null ? ` – ${formatCellTime(end)}` : '');
		const labels = { today: $_('hdhomerun.detail.guide_today'), tomorrow: $_('hdhomerun.detail.guide_tomorrow') };
		return `${dayLabel(start, labels)} · ${timeSpan}`;
	}
</script>

<div class="search-results-panel">
	<div class="search-results-header">
		<span class="search-results-title">
			{$_('hdhomerun.detail.search_results_count', { values: { count: results.length } })}
		</span>
		<button type="button" class="clear-search-link" onclick={onClear}>
			{$_('hdhomerun.detail.search_clear')}
		</button>
	</div>

	{#if results.length > 0}
		<div class="search-results-list">
			{#each results as item (item.channel.channel_number + ':' + (item.airing.start ?? item.airing.title))}
				<div class="search-result-card" class:live={item.isLive}>
					<div class="result-main">
						<div class="result-meta">
							{#if item.isLive}
								<span class="result-live-badge">{$_('hdhomerun.detail.search_live_badge')}</span>
							{/if}
							<span class="result-channel-badge">{item.channel.channel_number} {item.channel.name}</span>
							{#if item.airing.start != null}
								<span class="result-time">{formatSearchResultTime(item.airing.start, item.airing.end)}</span>
							{/if}
							{#if item.isPending}
								<span class="result-rec-badge result-rec-pending"
									>{$_('hdhomerun.detail.pending_recording_badge')}</span
								>
							{:else if item.isRecording}
								<span class="result-rec-badge">{$_('hdhomerun.tile.recording_badge')}</span>
							{/if}
						</div>
						<div class="result-title">{item.airing.title}</div>
						{#if item.airing.episode_title}
							<div class="result-subtitle">{item.airing.episode_title}</div>
						{/if}
						{#if item.airing.synopsis}
							<p class="result-synopsis">{item.airing.synopsis}</p>
						{/if}
					</div>
					<div class="result-actions">
						{#if item.isLive}
							<button type="button" class="result-btn watch-btn" onclick={() => onWatch(item.channel)}>
								{$_('hdhomerun.detail.watch_button')}
							</button>
						{/if}
						{#if item.airing.start != null}
							<button
								type="button"
								class="result-btn jump-btn"
								onclick={() => onShowInGrid(item.airing, item.channel)}
							>
								{$_('hdhomerun.detail.search_show_in_grid')}
							</button>
						{/if}
						<button
							type="button"
							class="result-btn more-btn"
							aria-label="Options"
							onclick={() => onOpenOptions(item.airing, item.channel)}
						>
							⋯
						</button>
					</div>
				</div>
			{/each}
		</div>
	{:else}
		<p class="search-empty">
			{$_('hdhomerun.detail.search_no_results', { values: { query } })}
		</p>
	{/if}
</div>

<style>
	.search-results-panel {
		background: var(--color-surface);
		border: 1px solid var(--color-border);
		border-radius: 0.5rem;
		padding: 0.75rem;
		margin-bottom: 0.75rem;
	}

	.search-results-header {
		display: flex;
		align-items: center;
		justify-content: space-between;
		margin-bottom: 0.5rem;
		padding-bottom: 0.4rem;
		border-bottom: 1px solid var(--color-border);
	}

	.search-results-title {
		font-size: 0.85rem;
		font-weight: 600;
		color: var(--color-text-muted);
	}

	.clear-search-link {
		background: none;
		border: none;
		font-size: 0.8rem;
		color: var(--color-accent);
		cursor: pointer;
		padding: 0;
	}

	.search-results-list {
		display: flex;
		flex-direction: column;
		gap: 0.5rem;
		max-height: 22rem;
		overflow-y: auto;
	}

	.search-result-card {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 0.75rem;
		padding: 0.6rem 0.75rem;
		background: var(--color-surface);
		border: 1px solid var(--color-border);
		border-radius: 0.45rem;
		transition:
			background 0.15s ease,
			border-color 0.15s ease;
	}

	.search-result-card:hover {
		border-color: var(--color-accent);
		background: var(--color-surface-hover, rgba(255, 255, 255, 0.04));
	}

	.search-result-card.live {
		border-color: var(--color-accent);
	}

	.result-main {
		display: flex;
		flex-direction: column;
		gap: 0.2rem;
		flex: 1;
		min-width: 0;
	}

	.result-meta {
		display: flex;
		align-items: center;
		gap: 0.4rem;
		flex-wrap: wrap;
		font-size: 0.78rem;
	}

	.result-live-badge {
		background: var(--color-error, #e05a5a);
		color: #fff;
		font-weight: 600;
		font-size: 0.68rem;
		padding: 0.1rem 0.35rem;
		border-radius: 0.25rem;
		text-transform: uppercase;
	}

	.result-channel-badge {
		font-weight: 600;
		color: var(--color-accent);
	}

	.result-time {
		color: var(--color-text-muted);
	}

	.result-rec-badge {
		color: var(--color-error, #e05a5a);
		font-weight: 600;
		font-size: 0.75rem;
	}

	.result-rec-pending {
		color: var(--color-warning, #d9a441);
	}

	.result-title {
		font-size: 0.92rem;
		font-weight: 600;
		color: var(--color-text);
	}

	.result-subtitle {
		font-size: 0.8rem;
		color: var(--color-text-muted);
	}

	.result-synopsis {
		font-size: 0.78rem;
		color: var(--color-text-muted);
		margin: 0.1rem 0 0;
		display: -webkit-box;
		-webkit-line-clamp: 2;
		line-clamp: 2;
		-webkit-box-orient: vertical;
		overflow: hidden;
	}

	.result-actions {
		display: flex;
		align-items: center;
		gap: 0.4rem;
		flex-shrink: 0;
	}

	.result-btn {
		background: none;
		border: 1px solid var(--color-border);
		border-radius: 0.35rem;
		padding: 0.3rem 0.6rem;
		font-size: 0.78rem;
		color: var(--color-text);
		cursor: pointer;
		transition:
			background 0.15s ease,
			border-color 0.15s ease;
	}

	.result-btn:hover {
		border-color: var(--color-accent);
	}

	.result-btn.watch-btn {
		background: var(--color-accent);
		color: var(--color-surface);
		border-color: var(--color-accent);
		font-weight: 600;
	}

	.search-empty {
		color: var(--color-text-muted);
		font-size: 0.85rem;
		margin: 0.5rem 0;
		text-align: center;
	}
</style>
