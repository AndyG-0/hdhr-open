<script lang="ts">
	import {
		api,
		type HDHomeRunChannel,
		type HDHomeRunGuideEntry,
		type HDHomeRunRecordingRule,
		type RecordingRuleOptions,
	} from '#lib/api.ts';
	import DiscoveryCard from '#lib/components/DiscoveryCard.svelte';
	import { canRecordSeries } from '#lib/recordable.ts';
	import HDHomeRunRecordingOptionsDialog from '#lib/components/details/HDHomeRunRecordingOptionsDialog.svelte';
	import {
		buildEpisodeRulePayload,
		buildSeriesRulePayload,
		buildUpdateRulePayload,
	} from '#lib/recording-rule-actions.ts';
	import { buildRecordingRuleIndex, findMatchingRecordingRuleIndexed } from '#lib/recording-rules.ts';
	import { onMount } from 'svelte';
	import { _ } from 'svelte-i18n';
	import { get } from 'svelte/store';

	type BucketFilter = 'all' | 'shows' | 'movies' | 'sports';

	let loading = $state(true);
	let hasProfile = $state(false);
	let items = $state<HDHomeRunGuideEntry[]>([]);
	let channels = $state<HDHomeRunChannel[]>([]);
	let officialDvrActive = $state(false);
	let error = $state<string | null>(null);
	let recordingLoading = $state<string | null>(null);
	let selectedAiring = $state<HDHomeRunGuideEntry | null>(null);
	let bucketFilter = $state<BucketFilter>('all');
	let recordingRules = $state<HDHomeRunRecordingRule[]>([]);

	// Same matching the guide uses, so a card scheduled here (or anywhere
	// else, on either DVR) shows as recording.
	const ruleIndex = $derived.by(() => buildRecordingRuleIndex(recordingRules));

	function ruleFor(airing: HDHomeRunGuideEntry): HDHomeRunRecordingRule | null {
		return findMatchingRecordingRuleIndexed(ruleIndex, airing.channel_number ?? undefined, airing);
	}

	// Local filter over the single fetch above - selecting a bucket never
	// triggers a second network call.
	const filteredItems = $derived(bucketFilter === 'all' ? items : items.filter((item) => item.bucket === bucketFilter));
	const showCount = $derived(items.filter((item) => item.bucket === 'shows').length);
	const movieCount = $derived(items.filter((item) => item.bucket === 'movies').length);
	const sportsCount = $derived(items.filter((item) => item.bucket === 'sports').length);

	// Filtering (rather than re-sorting) preserves each bucket's existing
	// relative order, which already reflects the backend's recommended order.
	const showItems = $derived(items.filter((item) => item.bucket === 'shows'));
	const movieItems = $derived(items.filter((item) => item.bucket === 'movies'));
	const sportsItems = $derived(items.filter((item) => item.bucket === 'sports'));

	const categorySections = $derived([
		{ id: 'shows', emoji: '📺', headingKey: 'discovery.heading_shows', items: showItems },
		{ id: 'movies', emoji: '🎬', headingKey: 'discovery.heading_movies', items: movieItems },
		{ id: 'sports', emoji: '🏆', headingKey: 'discovery.heading_sports', items: sportsItems },
	]);

	function channelFor(channelNumber?: string | null): HDHomeRunChannel | null {
		if (!channelNumber) return null;
		return channels.find((c) => c.channel_number === channelNumber) ?? null;
	}

	async function load() {
		loading = true;
		try {
			const result = await api.getDiscovery();
			hasProfile = result.has_profile;
			items = result.items;
		} catch {
			items = [];
		} finally {
			loading = false;
		}
	}

	async function loadChannels() {
		try {
			const result = await api.getHDHomeRunChannels();
			channels = result.channels;
		} catch {
			channels = [];
		}
	}

	async function loadRecordingRules() {
		try {
			recordingRules = await api.listRecordingRules();
		} catch {
			recordingRules = [];
		}
	}

	async function loadDvrInfo() {
		try {
			const info = await api.getDvrInfo();
			officialDvrActive = info.is_builtin === false;
		} catch {
			officialDvrActive = false;
		}
	}

	onMount(() => {
		load();
		loadChannels();
		loadDvrInfo();
		loadRecordingRules();
	});

	async function recordEpisode(options: RecordingRuleOptions) {
		if (!selectedAiring) return;
		const targetId = selectedAiring.series_id || selectedAiring.title;
		error = null;
		recordingLoading = targetId;
		try {
			const payload = buildEpisodeRulePayload(
				selectedAiring.series_id,
				selectedAiring.channel_number,
				selectedAiring.start,
				options,
			);
			await api.addHDHomeRunRecordingRule(payload);
			selectedAiring = null;
			await loadRecordingRules();
		} catch (err) {
			error = err instanceof Error && err.message ? err.message : get(_)('common.connection_save_error');
		} finally {
			recordingLoading = null;
		}
	}

	async function recordSeries(options: RecordingRuleOptions) {
		if (!selectedAiring) return;
		const targetId = selectedAiring.series_id || selectedAiring.title;
		error = null;
		recordingLoading = targetId;
		try {
			const payload = buildSeriesRulePayload(selectedAiring.series_id, selectedAiring.channel_number, options);
			await api.addHDHomeRunRecordingRule(payload);
			selectedAiring = null;
			await loadRecordingRules();
		} catch (err) {
			error = err instanceof Error && err.message ? err.message : get(_)('common.connection_save_error');
		} finally {
			recordingLoading = null;
		}
	}

	async function updateRule(ruleId: string, _mode: 'episode' | 'series', options: RecordingRuleOptions) {
		error = null;
		recordingLoading = ruleId;
		try {
			await api.updateHDHomeRunRecordingRule(ruleId, buildUpdateRulePayload(options));
			selectedAiring = null;
			await loadRecordingRules();
		} catch (err) {
			error = err instanceof Error && err.message ? err.message : get(_)('common.connection_save_error');
		} finally {
			recordingLoading = null;
		}
	}

	async function cancelRule(ruleId: string) {
		error = null;
		recordingLoading = ruleId;
		try {
			await api.deleteHDHomeRunRecordingRule(ruleId);
			selectedAiring = null;
			await loadRecordingRules();
		} catch (err) {
			error = err instanceof Error && err.message ? err.message : get(_)('common.connection_save_error');
		} finally {
			recordingLoading = null;
		}
	}
</script>

<div class="discovery-page">
	{#if loading}
		<p class="hint">{$_('common.loading')}</p>
	{:else}
		{#if error}
			<p class="hint error">{error}</p>
		{/if}
		{#if !hasProfile && items.length > 0}
			<div class="banner notice">{$_('discovery.fallback_banner')}</div>
		{/if}
		{#if items.length === 0}
			<p class="hint">{$_('discovery.empty')}</p>
		{:else}
			<div class="server-filter-bar" role="group" aria-label={$_('discovery.filter_all')}>
				<button
					type="button"
					class="filter-chip"
					class:active={bucketFilter === 'all'}
					onclick={() => (bucketFilter = 'all')}
				>
					{$_('discovery.filter_all')} ({items.length})
				</button>
				<button
					type="button"
					class="filter-chip"
					class:active={bucketFilter === 'shows'}
					onclick={() => (bucketFilter = 'shows')}
				>
					📺 {$_('hdhomerun.detail.filter_shows')} ({showCount})
				</button>
				<button
					type="button"
					class="filter-chip"
					class:active={bucketFilter === 'movies'}
					onclick={() => (bucketFilter = 'movies')}
				>
					🎬 {$_('hdhomerun.detail.filter_movies')} ({movieCount})
				</button>
				<button
					type="button"
					class="filter-chip"
					class:active={bucketFilter === 'sports'}
					onclick={() => (bucketFilter = 'sports')}
				>
					🏆 {$_('hdhomerun.detail.filter_sports')} ({sportsCount})
				</button>
			</div>
			{#if bucketFilter === 'all'}
				{#each categorySections as cat (cat.id)}
					{#if cat.items.length > 0}
						<h3 class="category-heading">{cat.emoji} {$_(cat.headingKey)} ({cat.items.length})</h3>
						<div class="discovery-grid">
							{#each cat.items as airing, i (`${airing.series_id ?? airing.title}-${airing.channel_number}-${airing.start}-${i}`)}
								<DiscoveryCard
									{airing}
									isRecording={ruleFor(airing) !== null}
									onSelect={() => (selectedAiring = airing)}
								/>
							{/each}
						</div>
					{/if}
				{/each}
			{:else}
				<div class="discovery-grid">
					{#each filteredItems as airing, i (`${airing.series_id ?? airing.title}-${airing.channel_number}-${airing.start}-${i}`)}
						<DiscoveryCard {airing} isRecording={ruleFor(airing) !== null} onSelect={() => (selectedAiring = airing)} />
					{/each}
				</div>
			{/if}
		{/if}
	{/if}
</div>

{#if selectedAiring}
	{@const channel = channelFor(selectedAiring.channel_number)}
	{@const existingRule = ruleFor(selectedAiring)}
	<HDHomeRunRecordingOptionsDialog
		airing={selectedAiring}
		channelName={channel?.name ?? ''}
		channelNumber={selectedAiring.channel_number ?? ''}
		{channels}
		isHd={channel?.is_hd ?? false}
		canRecordSeries={canRecordSeries(selectedAiring)}
		{officialDvrActive}
		{existingRule}
		loading={recordingLoading === (existingRule?.RecordingRuleID ?? (selectedAiring.series_id || selectedAiring.title))}
		onUpdateRule={updateRule}
		onCancelRule={cancelRule}
		onConfirm={(mode, options) => {
			if (mode === 'series') {
				recordSeries(options);
			} else {
				recordEpisode(options);
			}
		}}
		onClose={() => (selectedAiring = null)}
	/>
{/if}

<style>
	.discovery-page {
		display: flex;
		flex-direction: column;
		flex: 1;
		min-height: 0;
		gap: 0.75rem;
		padding: 1rem;
		overflow-y: auto;
	}

	.discovery-grid {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(11rem, 1fr));
		gap: 0.75rem;
	}

	.category-heading {
		font-size: 1.15rem;
		font-weight: 600;
		margin: 1.25rem 0 0.5rem;
		color: var(--color-text);
		display: flex;
		align-items: center;
		gap: 0.4rem;
	}

	.server-filter-bar {
		display: flex;
		gap: 0.5rem;
		flex-wrap: wrap;
	}

	.filter-chip {
		background: var(--color-surface);
		border: 1px solid var(--color-border);
		color: var(--color-text-muted);
		border-radius: 2rem;
		padding: 0.3rem 0.8rem;
		font-size: 0.82rem;
		cursor: pointer;
		transition: all 0.15s ease;
	}

	.filter-chip:hover {
		color: var(--color-text);
		border-color: var(--color-text-muted);
	}

	.filter-chip.active {
		background: var(--color-accent);
		color: var(--color-surface);
		border-color: var(--color-accent);
		font-weight: 500;
	}

	.banner.notice {
		background: var(--color-surface);
		border: 1px solid var(--color-border);
		border-radius: 0.5rem;
		padding: 0.6rem 0.85rem;
		font-size: 0.85rem;
		color: var(--color-text-muted);
	}

	.hint {
		color: var(--color-text-muted);
		margin: 0;
		font-size: 0.9rem;
	}

	.hint.error {
		color: var(--color-error);
	}
</style>
