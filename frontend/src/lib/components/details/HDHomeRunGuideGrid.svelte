<script lang="ts">
	import { _ } from 'svelte-i18n';
	import type {
		HDHomeRunChannel,
		HDHomeRunFullGuideChannel,
		HDHomeRunGuideEntry,
		HDHomeRunRecording,
		HDHomeRunRecordingRule,
		ScheduledAiring,
		RecordingRuleOptions,
	} from '#lib/api.ts';
	import { findScheduledAiring, indexScheduledAirings } from '#lib/scheduled-airings.ts';
	import { buildRecordingRuleIndex, findMatchingRecordingRuleIndexed } from '#lib/recording-rules.ts';
	import { fallbackTooltipKey } from '#lib/recording-rule-actions.ts';
	import {
		computeDayMarks,
		computeHourMarks,
		computeWindowBounds,
		formatCellTime,
		PX_PER_SEC,
		RowLayoutCache,
		type CellLayout,
	} from '#lib/guide-grid-layout.ts';
	import { isAiringMatch, type SearchResultItem } from '#lib/guide-search.ts';
	import GuideSearchResults from './GuideSearchResults.svelte';
	import { canRecordSeries } from '#lib/recordable.ts';
	import HDHomeRunGuideCellMenu from './HDHomeRunGuideCellMenu.svelte';
	import HDHomeRunRecordingOptionsDialog from './HDHomeRunRecordingOptionsDialog.svelte';
	import HDHomeRunCancelRuleModal from './HDHomeRunCancelRuleModal.svelte';
	import HDHomeRunFallbackConfirmModal from './HDHomeRunFallbackConfirmModal.svelte';
	import { isFallbackConfirmSuppressed, setFallbackConfirmSuppressed } from '#lib/fallback-confirm.ts';

	interface Props {
		channels: HDHomeRunChannel[];
		fullGuide: HDHomeRunFullGuideChannel[] | null;
		recordingRules: HDHomeRunRecordingRule[];
		activeRecordings?: HDHomeRunRecording[];
		scheduledAirings?: ScheduledAiring[];
		onSetAiringSkipped?: (airing: ScheduledAiring, skipped: boolean) => void;
		pendingRuleIds: Set<string>;
		favoriteChannels: Set<string>;
		savingFavorite: boolean;
		recordingLoading: string | null;
		officialDvrActive: boolean;
		onWatch: (channel: HDHomeRunChannel) => void;
		onAddToMultiView?: (channel: HDHomeRunChannel) => void;
		onPopout?: (channel: HDHomeRunChannel) => void;
		onRecordEpisode: (
			seriesId: string | null | undefined,
			channelNumber: string | null,
			start: number | null,
			options?: RecordingRuleOptions,
		) => void;
		onRecordSeries: (seriesId: string, channelNumber: string | null, options?: RecordingRuleOptions) => void;
		onUpdateRule?: (ruleId: string, mode: 'episode' | 'series', options: RecordingRuleOptions) => void;
		onCancelRule: (ruleId: string) => void;
		onToggleFavorite: (channelNumber: string) => void;
	}

	let {
		channels,
		fullGuide,
		recordingRules,
		activeRecordings = [],
		scheduledAirings = [],
		onSetAiringSkipped,
		pendingRuleIds,
		favoriteChannels,
		savingFavorite,
		recordingLoading,
		officialDvrActive,
		onWatch,
		onAddToMultiView,
		onPopout,
		onRecordEpisode,
		onRecordSeries,
		onUpdateRule,
		onCancelRule,
		onToggleFavorite,
	}: Props = $props();

	let scrollEl = $state<HTMLDivElement | null>(null);
	let shellEl = $state<HTMLDivElement | null>(null);
	let nowSeconds = $state(Math.floor(Date.now() / 1000));
	let hasAutoScrolled = false;

	// Vertical virtualization: only render channel rows within the scrolled
	// viewport (+ overscan). rowHeightPx (below, after isNarrowChannelCol is
	// defined) is a fixed estimate — acceptable since .channel-name never
	// wraps (nowrap + ellipsis), so rows are effectively uniform height. It
	// must track the actual CSS min-height of both .channel-col and
	// .channel-track (kept in sync with each other, including in narrow
	// mode) — using a single mismatched constant for both panes previously
	// caused them to drift apart while scrolling.
	const OVERSCAN = 5;
	let scrollTop = $state(0);
	let viewportHeight = $state(0);

	// Horizontal virtualization: only render airing cells within the
	// scrolled viewport (+ overscan) for each visible row. Without this,
	// every row would render a DOM node per airing across the whole fetched
	// guide window (up to ~14 days), which is thousands of nodes and the
	// cause of severe scroll jank/lockups on mobile.
	let scrollLeft = $state(0);
	let viewportWidth = $state(0);
	// Floor so overscan stays generous even when viewportWidth hasn't been
	// measured yet (e.g. jsdom in tests, where ResizeObserver is a no-op).
	const MIN_HORIZONTAL_OVERSCAN_PX = 600;

	// Channel column shrinks on narrow phones so more width goes to the guide
	// itself. Driven from JS (not a CSS media query) because the header/body
	// panes' total pixel width below must stay in exact sync with the column
	// width, or the 1fr track column ends up mis-sized. NARROW_VIEWPORT_PX
	// matches the 28.75rem breakpoint used elsewhere for mobile fixes.
	//
	// Measured off shellEl (the whole 4-quadrant component), not scrollEl —
	// scrollEl (the body pane) only spans the track/time area now that the
	// channel column and headers live in their own panes, so it no longer
	// reflects total device width the way the old single-scroller's
	// clientWidth did.
	const NARROW_VIEWPORT_PX = 460;
	// Call signs never run past ~7 chars (e.g. "KPNX-HD"), so 160px left a
	// visible gap wide enough for a second name - tightened to just fit the
	// name/number/badge column with a modest buffer.
	const CHANNEL_COL_WIDTH_PX = 112;
	const CHANNEL_COL_WIDTH_NARROW_PX = 80;
	let containerWidth = $state(0);
	const channelColWidthPx = $derived(
		containerWidth > 0 && containerWidth <= NARROW_VIEWPORT_PX ? CHANNEL_COL_WIDTH_NARROW_PX : CHANNEL_COL_WIDTH_PX,
	);
	const isNarrowChannelCol = $derived(channelColWidthPx === CHANNEL_COL_WIDTH_NARROW_PX);
	// Matches .channel-col / .channel-track min-height (4rem, or 3.25rem in
	// narrow mode) at a 16px root font size.
	const rowHeightPx = $derived(isNarrowChannelCol ? 52 : 64);

	// Batches scroll position updates to once per animation frame instead of
	// once per native `scroll` event (which can fire far more often than the
	// display refresh rate on some mobile browsers/trackpads). Without this,
	// every scroll tick synchronously re-runs the full derived chain below
	// (visibleRange, visibleTimeRange, and per-row cell layout), which is the
	// root cause of the guide becoming janky/unresponsive during a long
	// scroll session.
	let scrollRafId: number | null = null;
	let pendingScrollTop = 0;
	let pendingScrollLeft = 0;

	function onGuideGridScroll(e: Event) {
		cancelPress();
		const el = e.currentTarget as HTMLElement;
		pendingScrollTop = el.scrollTop;
		pendingScrollLeft = el.scrollLeft;
		if (scrollRafId === null) {
			scrollRafId = requestAnimationFrame(() => {
				scrollTop = pendingScrollTop;
				scrollLeft = pendingScrollLeft;
				scrollRafId = null;
			});
		}
	}

	$effect(() => {
		return () => {
			if (scrollRafId !== null) cancelAnimationFrame(scrollRafId);
		};
	});

	$effect(() => {
		if (!scrollEl) return;
		const el = scrollEl;
		const ro = new ResizeObserver(() => {
			viewportHeight = el.clientHeight;
			viewportWidth = el.clientWidth;
		});
		ro.observe(el);
		return () => ro.disconnect();
	});

	$effect(() => {
		if (!shellEl) return;
		const el = shellEl;
		const ro = new ResizeObserver(() => {
			containerWidth = el.clientWidth;
		});
		ro.observe(el);
		return () => ro.disconnect();
	});

	$effect(() => {
		const interval = setInterval(() => {
			nowSeconds = Math.floor(Date.now() / 1000);
		}, 30_000);
		return () => clearInterval(interval);
	});

	const guideByChannel = $derived.by(() => {
		const map = new Map<string, HDHomeRunFullGuideChannel>();
		for (const entry of fullGuide ?? []) map.set(entry.channel_number, entry);
		return map;
	});

	// Favorited channels first (their original relative order preserved),
	// then everything else — surfaces favorites without a duplicate section.
	const orderedChannels = $derived.by(() => {
		const favorites = channels.filter((c) => favoriteChannels.has(c.channel_number));
		const rest = channels.filter((c) => !favoriteChannels.has(c.channel_number));
		return [...favorites, ...rest];
	});

	let cachedWindowBounds = { start: 0, end: 0 };
	// Returns the same object reference when the computed bounds haven't
	// changed, so downstream $derived reads (hourMarks, dayMarks, per-row
	// cell layout) don't re-run on every 30s nowSeconds tick.
	const windowBounds = $derived.by(() => {
		const bounds = computeWindowBounds(fullGuide, nowSeconds);
		if (bounds.start !== cachedWindowBounds.start || bounds.end !== cachedWindowBounds.end) {
			cachedWindowBounds = bounds;
		}
		return cachedWindowBounds;
	});

	const hourMarks = $derived(computeHourMarks(windowBounds));
	const dayLabels = $derived({
		today: $_('hdhomerun.detail.guide_today'),
		tomorrow: $_('hdhomerun.detail.guide_tomorrow'),
	});
	const dayMarks = $derived(computeDayMarks(windowBounds, dayLabels));

	const totalWidth = $derived((windowBounds.end - windowBounds.start) * PX_PER_SEC);
	const nowLeft = $derived((nowSeconds - windowBounds.start) * PX_PER_SEC);

	// Simulates position:sticky for the day label as the user scrolls
	// horizontally, so "Today"/"Tomorrow"/etc. stays visible instead of only
	// showing at the very start of that day's segment. Real `position:
	// sticky` can't be used here because .pane-header-inner (the day/time
	// rulers' container) is repositioned via a CSS transform, not native
	// scrolling — sticky only responds to an actual scrolling ancestor. This
	// is cheap to compute (dayMarks is at most ~14 entries, one per day in
	// the fetched guide window) unlike the per-row/per-cell sticky this
	// component dropped for performance.
	const DAY_LABEL_RESERVE_PX = 100;
	function dayLabelLeft(mark: { left: number; width: number }): number {
		const scrolledIntoSegment = scrollLeft - mark.left;
		const maxOffset = Math.max(mark.width - DAY_LABEL_RESERVE_PX, 0);
		return Math.min(Math.max(scrolledIntoSegment, 0), maxOffset);
	}

	// The visible horizontal time-window (+ overscan), used to filter which
	// airings become DOM cells. Cell coordinates are still computed against
	// the full windowBounds (see computeCellLayout below), so this only
	// changes which airings are rendered, never where a rendered cell sits.
	const horizontalOverscanPx = $derived(Math.max(viewportWidth, MIN_HORIZONTAL_OVERSCAN_PX));
	const visibleTimeRange = $derived.by(() => {
		const { start, end } = windowBounds;
		const rangeStart = start + Math.max(scrollLeft - horizontalOverscanPx, 0) / PX_PER_SEC;
		const rangeEnd = start + (scrollLeft + viewportWidth + horizontalOverscanPx) / PX_PER_SEC;
		return { start: Math.max(rangeStart, start), end: Math.min(rangeEnd, end) };
	});

	const rowLayoutCache = new RowLayoutCache();

	function getRowCells(
		channelNumber: string,
		guideEntry: HDHomeRunFullGuideChannel | undefined,
		nowAiring: HDHomeRunGuideEntry | null | undefined,
		nextAiring: HDHomeRunGuideEntry | null | undefined,
	): CellLayout[] {
		return rowLayoutCache.cells(
			channelNumber,
			guideEntry?.airings,
			nowAiring,
			nextAiring,
			windowBounds,
			visibleTimeRange,
		);
	}

	function isLive(airing: HDHomeRunGuideEntry): boolean {
		return airing.start != null && airing.end != null && airing.start <= nowSeconds && nowSeconds < airing.end;
	}

	const ruleIndex = $derived.by(() => buildRecordingRuleIndex(recordingRules));

	function findExistingRule(airing: HDHomeRunGuideEntry, channel: HDHomeRunChannel): HDHomeRunRecordingRule | null {
		return findMatchingRecordingRuleIndexed(ruleIndex, channel.channel_number, airing);
	}

	const scheduledIndex = $derived(indexScheduledAirings(scheduledAirings));

	function scheduledFor(airing: HDHomeRunGuideEntry, channel: HDHomeRunChannel): ScheduledAiring | null {
		return findScheduledAiring(scheduledIndex, channel.channel_number, airing.start);
	}

	function isSkipped(airing: HDHomeRunGuideEntry, channel: HDHomeRunChannel): boolean {
		return scheduledFor(airing, channel)?.status === 'cancelled';
	}

	// A capture in progress isn't necessarily tied to a recording rule — a
	// user can promote a live-watch session straight to a standalone
	// recording without ever creating one. Index actively-recording captures
	// by channel so the grid can still flag those as recording even though
	// findExistingRule (rule-title/time matching only) has nothing to match.
	//
	// Indexed by the capture's *start* timestamp only, not its full
	// [start, record_end) range: a live sports capture's record_end gets
	// pushed forward well past the original airing by the backend's
	// sports-overrun extension (to avoid cutting off a close/overtime game),
	// which can reach into the guide's next several slots on that channel.
	// Matching the full range would then wrongly flag those later, unrelated
	// airings as "recording" too — matching only where the capture began
	// pins the badge to the one airing actually being captured.
	const activeRecordingsByChannel = $derived.by(() => {
		const map = new Map<string, number[]>();
		for (const rec of activeRecordings) {
			if (rec.status !== 'recording' || !rec.channel_number || rec.start == null) continue;
			const starts = map.get(rec.channel_number) ?? [];
			starts.push(rec.start);
			map.set(rec.channel_number, starts);
		}
		return map;
	});

	function hasActiveRecording(airing: HDHomeRunGuideEntry, channel: HDHomeRunChannel): boolean {
		if (airing.start == null || airing.end == null) return false;
		const starts = activeRecordingsByChannel.get(channel.channel_number);
		if (!starts) return false;
		return starts.some((s) => s >= airing.start! && s < airing.end!);
	}

	function isLoadingFor(
		airing: HDHomeRunGuideEntry,
		channel: HDHomeRunChannel,
		existingRule: HDHomeRunRecordingRule | null,
	) {
		if (existingRule) return recordingLoading === existingRule.RecordingRuleID;
		const targetId = airing.series_id || channel.channel_number;
		return recordingLoading === targetId;
	}

	let searchQuery = $state('');
	let debouncedSearchQuery = $state('');
	let highlightedCellKey = $state<string | null>(null);

	$effect(() => {
		const q = searchQuery;
		if (!q.trim()) {
			debouncedSearchQuery = '';
			return;
		}
		const timer = setTimeout(() => {
			debouncedSearchQuery = q;
		}, 150);
		return () => clearTimeout(timer);
	});

	const searchResults = $derived.by(() => {
		const q = debouncedSearchQuery.trim().toLowerCase();
		if (!q) return [];
		const results: SearchResultItem[] = [];
		const seenKeys = new Set<string>();

		for (const channel of channels) {
			const guideEntry = guideByChannel.get(channel.channel_number);
			const airings =
				guideEntry?.airings ?? (channel.now ? [channel.now, ...(channel.next ? [channel.next] : [])] : []);
			for (const airing of airings) {
				if (!isAiringMatch(airing, channel, q)) continue;
				const key = `${channel.channel_number}:${airing.start ?? airing.title}`;
				if (seenKeys.has(key)) continue;
				seenKeys.add(key);

				const rule = findExistingRule(airing, channel);
				results.push({
					channel,
					airing,
					isLive: isLive(airing),
					isRecording: (rule !== null && !isSkipped(airing, channel)) || hasActiveRecording(airing, channel),
					isPending: rule !== null && pendingRuleIds.has(rule.RecordingRuleID),
				});
			}
		}

		return results.sort((a, b) => {
			if (a.isLive && !b.isLive) return -1;
			if (!a.isLive && b.isLive) return 1;
			const aStart = a.airing.start ?? Number.MAX_SAFE_INTEGER;
			const bStart = b.airing.start ?? Number.MAX_SAFE_INTEGER;
			return aStart - bStart;
		});
	});

	const matchingChannelNumbers = $derived.by(() => {
		const q = debouncedSearchQuery.trim();
		if (!q) return null;
		return new Set(searchResults.map((r) => r.channel.channel_number));
	});

	const visibleChannels = $derived.by(() => {
		if (matchingChannelNumbers === null) return orderedChannels;
		return orderedChannels.filter((c) => matchingChannelNumbers.has(c.channel_number));
	});

	const visibleRange = $derived.by(() => {
		const total = visibleChannels.length;
		const start = Math.max(0, Math.floor(scrollTop / rowHeightPx) - OVERSCAN);
		const end = Math.min(total, Math.ceil((scrollTop + viewportHeight) / rowHeightPx) + OVERSCAN);
		return { start, end };
	});
	const windowedChannels = $derived(visibleChannels.slice(visibleRange.start, visibleRange.end));
	const topSpacerHeight = $derived(visibleRange.start * rowHeightPx);
	const bottomSpacerHeight = $derived((visibleChannels.length - visibleRange.end) * rowHeightPx);

	$effect(() => {
		rowLayoutCache.keepOnly(new Set(windowedChannels.map((c) => c.channel_number)));
	});

	function scrollToAiring(airing: HDHomeRunGuideEntry, channel: HDHomeRunChannel) {
		if (!scrollEl || airing.start == null) return;
		const leftPx = (airing.start - windowBounds.start) * PX_PER_SEC;
		scrollEl.scrollTo({ left: Math.max(leftPx - 140, 0), behavior: 'smooth' });
		const key = `${channel.channel_number}:${airing.start ?? airing.title}`;
		highlightedCellKey = key;
		setTimeout(() => {
			if (highlightedCellKey === key) highlightedCellKey = null;
		}, 2500);
	}

	// Jumps the guide so the given guide-window pixel offset starts a little
	// after the left edge. Used for the initial "now" auto-scroll, and by the
	// jump-to control (§4) for "now"/day selections. Sets `scrollLeft`
	// synchronously too — the native scroll event that would otherwise update
	// it fires asynchronously, which would briefly render cells near the
	// previous scroll position instead of the target on first paint.
	function scrollToLeftPx(targetLeft: number) {
		if (!scrollEl) return;
		const left = Math.max(targetLeft - 60, 0);
		scrollEl.scrollLeft = left;
		scrollLeft = left;
	}

	function scrollToNow() {
		scrollToLeftPx(nowLeft);
	}

	function scrollToDay(mark: { seconds: number; left: number }) {
		const isToday = mark.seconds === dayMarks[0]?.seconds;
		if (isToday) {
			scrollToNow();
		} else {
			scrollToLeftPx(mark.left);
		}
	}

	// Auto-scroll the timeline so "now" starts a little after the left edge,
	// once, as soon as there are rows to show. It doesn't wait for the full
	// guide: until then the grid would sit hours in the past, looking as if
	// the current shows were missing.
	$effect(() => {
		if (hasAutoScrolled || !scrollEl || channels.length === 0) return;
		hasAutoScrolled = true;
		scrollToNow();
	});

	// When the window's start moves (it follows the clock), shift the scroll
	// position with it so the time on screen stays put.
	let shownWindowStart: number | null = null;
	$effect(() => {
		const start = windowBounds.start;
		if (scrollEl && shownWindowStart !== null && shownWindowStart !== start) {
			const left = Math.max(scrollEl.scrollLeft + (shownWindowStart - start) * PX_PER_SEC, 0);
			scrollEl.scrollLeft = left;
			scrollLeft = left;
		}
		shownWindowStart = start;
	});

	let menuState = $state<{ airing: HDHomeRunGuideEntry; channel: HDHomeRunChannel; x: number; y: number } | null>(null);
	let optionsDialogState = $state<{ airing: HDHomeRunGuideEntry; channel: HDHomeRunChannel; team?: string } | null>(null);
	let fallbackConfirmTarget = $state<{
		mode: 'episode' | 'series';
		airing: HDHomeRunGuideEntry;
		channel: HDHomeRunChannel;
	} | null>(null);
	let ruleToCancelTarget = $state<{ ruleId: string; title: string } | null>(null);

	function openContextMenu(airing: HDHomeRunGuideEntry, channel: HDHomeRunChannel, x: number, y: number) {
		menuState = { airing, channel, x, y };
	}

	function closeContextMenu() {
		menuState = null;
	}

	let pressTimer: ReturnType<typeof setTimeout> | null = null;
	let longPressFired = false;
	let pointerStart: { x: number; y: number } | null = null;
	const LONG_PRESS_MS = 500;
	const MOVE_CANCEL_PX = 10;

	function cancelPress() {
		if (pressTimer) clearTimeout(pressTimer);
		pressTimer = null;
		pointerStart = null;
	}

	function onCellPointerDown(e: PointerEvent, airing: HDHomeRunGuideEntry, channel: HDHomeRunChannel) {
		if (e.button !== undefined && e.button !== 0) return;
		pointerStart = { x: e.clientX, y: e.clientY };
		longPressFired = false;
		pressTimer = setTimeout(() => {
			longPressFired = true;
			openContextMenu(airing, channel, e.clientX, e.clientY);
		}, LONG_PRESS_MS);
	}

	function onCellPointerMove(e: PointerEvent) {
		if (!pointerStart || !pressTimer) return;
		if (
			Math.abs(e.clientX - pointerStart.x) > MOVE_CANCEL_PX ||
			Math.abs(e.clientY - pointerStart.y) > MOVE_CANCEL_PX
		) {
			cancelPress();
		}
	}

	function onCellClick(e: MouseEvent, airing: HDHomeRunGuideEntry, channel: HDHomeRunChannel) {
		if (longPressFired) {
			longPressFired = false;
			e.preventDefault();
			return;
		}
		if (isLive(airing)) {
			onWatch(channel);
		} else {
			optionsDialogState = { airing, channel };
		}
	}

	function onCellKeydown(e: KeyboardEvent, airing: HDHomeRunGuideEntry, channel: HDHomeRunChannel) {
		if (e.key !== 'Enter' && e.key !== ' ') return;
		e.preventDefault();
		if (isLive(airing)) {
			onWatch(channel);
		} else {
			optionsDialogState = { airing, channel };
		}
	}
</script>

<div class="guide-toolbar">
	<div class="guide-search-wrapper">
		<span class="search-icon" aria-hidden="true">🔍</span>
		<input
			type="search"
			class="guide-search-input"
			placeholder={$_('hdhomerun.detail.search_placeholder')}
			bind:value={searchQuery}
			onkeydown={(e) => e.key === 'Escape' && (searchQuery = '')}
		/>
		{#if searchQuery}
			<button
				type="button"
				class="search-clear-btn"
				onclick={() => (searchQuery = '')}
				aria-label={$_('hdhomerun.detail.search_clear')}
			>
				✕
			</button>
		{/if}
	</div>
	{#if dayMarks.length > 0}
		<select
			class="guide-jump-select"
			aria-label={$_('hdhomerun.detail.jump_to_label')}
			onchange={(e) => {
				const target = dayMarks.find((mark) => String(mark.seconds) === e.currentTarget.value);
				if (target) scrollToDay(target);
				e.currentTarget.value = '';
			}}
		>
			<option value="" disabled selected>{$_('hdhomerun.detail.jump_to_label')}</option>
			{#each dayMarks as mark (mark.seconds)}
				<option value={mark.seconds}>{mark.label}</option>
			{/each}
		</select>
	{/if}
</div>

{#if debouncedSearchQuery.trim()}
	<GuideSearchResults
		results={searchResults}
		query={debouncedSearchQuery}
		onClear={() => (searchQuery = '')}
		{onWatch}
		onShowInGrid={scrollToAiring}
		onOpenOptions={(airing, channel) => (optionsDialogState = { airing, channel })}
	/>
{/if}

<div
	class="quadrant-shell"
	class:narrow-channel-col={isNarrowChannelCol}
	bind:this={shellEl}
	style={`--channel-col-width: ${channelColWidthPx}px;`}
>
	<div class="pane-corner">
		<div class="day-corner"></div>
		<div class="corner-cell"></div>
	</div>

	<div class="pane-header">
		<div class="pane-header-inner" style={`width: ${totalWidth}px; transform: translateX(${-scrollLeft}px);`}>
			<div class="day-ruler" style={`width: ${totalWidth}px;`}>
				{#each dayMarks as mark (mark.seconds)}
					<div class="day-segment" style={`left: ${mark.left}px; width: ${mark.width}px;`}>
						<span class="day-label" style={`left: ${dayLabelLeft(mark)}px;`}>{mark.label}</span>
					</div>
				{/each}
			</div>
			<div class="time-ruler" style={`width: ${totalWidth}px;`}>
				{#each hourMarks as mark (mark.seconds)}
					<span class="hour-mark" style={`left: ${(mark.seconds - windowBounds.start) * PX_PER_SEC}px;`}>
						{mark.label}
					</span>
				{/each}
				<div class="now-line" style={`left: ${nowLeft}px;`}></div>
			</div>
		</div>
	</div>

	<div class="pane-channels">
		<div class="pane-channels-inner" style={`transform: translateY(${-scrollTop}px);`}>
			{#if topSpacerHeight > 0}
				<div class="row-spacer" style={`height: ${topSpacerHeight}px;`}></div>
			{/if}
			{#each windowedChannels as channel (channel.channel_number)}
				<div
					class="channel-col clickable"
					role="button"
					tabindex="0"
					onclick={() => onWatch(channel)}
					onkeydown={(e) => {
						if (e.key === 'Enter' || e.key === ' ') {
							e.preventDefault();
							onWatch(channel);
						}
					}}
				>
					<button
						type="button"
						class="favorite-toggle"
						class:active={favoriteChannels.has(channel.channel_number)}
						disabled={savingFavorite}
						onclick={(e) => {
							e.stopPropagation();
							onToggleFavorite(channel.channel_number);
						}}
						onkeydown={(e) => e.stopPropagation()}
						aria-label={favoriteChannels.has(channel.channel_number)
							? $_('hdhomerun.detail.remove_favorite')
							: $_('hdhomerun.detail.add_favorite')}
					>
						{favoriteChannels.has(channel.channel_number) ? '★' : '☆'}
					</button>
					<span class="channel-number">{channel.channel_number}</span>
					{#if channel.is_hd}<span class="badge">HD</span>{/if}
					<span class="channel-name">{channel.name}</span>
				</div>
			{/each}
			{#if bottomSpacerHeight > 0}
				<div class="row-spacer" style={`height: ${bottomSpacerHeight}px;`}></div>
			{/if}
		</div>
	</div>

	<div class="pane-body" bind:this={scrollEl} onscroll={onGuideGridScroll}>
		<div class="pane-body-inner" style={`width: ${totalWidth}px;`}>
			{#if topSpacerHeight > 0}
				<div class="row-spacer" style={`height: ${topSpacerHeight}px;`}></div>
			{/if}
			{#each windowedChannels as channel (channel.channel_number)}
				{@const guideEntry = guideByChannel.get(channel.channel_number)}
				{@const cells = getRowCells(channel.channel_number, guideEntry, channel.now, channel.next)}
				<div class="channel-track" style={`width: ${totalWidth}px;`}>
					<div class="now-line" style={`left: ${nowLeft}px;`}></div>
					{#each cells as cell (cell.airing.start ?? cell.airing.title)}
						{@const existingRule = findExistingRule(cell.airing, channel)}
						{@const isMatch = debouncedSearchQuery.trim()
							? isAiringMatch(cell.airing, channel, debouncedSearchQuery.trim().toLowerCase())
							: false}
						{@const cellKey = `${channel.channel_number}:${cell.airing.start ?? cell.airing.title}`}
						<div
							class="airing-cell"
							class:live={isLive(cell.airing)}
							class:search-match={isMatch}
							class:search-dimmed={debouncedSearchQuery.trim() && !isMatch}
							class:cell-flash={highlightedCellKey === cellKey}
							style={`left: ${cell.left}px; width: ${cell.width}px;`}
							role="button"
							tabindex="0"
							onpointerdown={(e) => onCellPointerDown(e, cell.airing, channel)}
							onpointermove={onCellPointerMove}
							onpointerup={cancelPress}
							onpointercancel={cancelPress}
							onpointerleave={cancelPress}
							onclick={(e) => onCellClick(e, cell.airing, channel)}
							onkeydown={(e) => onCellKeydown(e, cell.airing, channel)}
							oncontextmenu={(e) => e.preventDefault()}
						>
							<span class="cell-time">{formatCellTime(cell.airing.start)}</span>
							<span class="cell-title">{cell.airing.title}</span>
							{#if existingRule && pendingRuleIds.has(existingRule.RecordingRuleID)}
								<span class="cell-live-badge cell-pending-badge">{$_('hdhomerun.detail.pending_recording_badge')}</span>
							{:else if existingRule && isSkipped(cell.airing, channel)}
								<span class="cell-live-badge cell-pending-badge">{$_('hdhomerun.detail.skipped_badge')}</span>
							{:else if existingRule}
								<span class="cell-live-badge">{$_('hdhomerun.tile.recording_badge')}</span>
								{#if existingRule.fallback_reason || existingRule.FallbackReason}
									<span
										class="cell-live-badge cell-fallback-badge"
										title={$_(fallbackTooltipKey(existingRule))}
									>
										{$_('hdhomerun.detail.fallback_badge')}
									</span>
								{/if}
							{:else if hasActiveRecording(cell.airing, channel)}
								<span class="cell-live-badge">{$_('hdhomerun.tile.recording_badge')}</span>
							{/if}
						</div>
					{/each}
				</div>
			{/each}
			{#if bottomSpacerHeight > 0}
				<div class="row-spacer" style={`height: ${bottomSpacerHeight}px;`}></div>
			{/if}
		</div>
	</div>
</div>

{#if menuState}
	<HDHomeRunGuideCellMenu
		airing={menuState.airing}
		channelName={menuState.channel.name}
		channelNumber={menuState.channel.channel_number}
		isHd={menuState.channel.is_hd}
		x={menuState.x}
		y={menuState.y}
		existingRule={findExistingRule(menuState.airing, menuState.channel)}
		loading={isLoadingFor(menuState.airing, menuState.channel, findExistingRule(menuState.airing, menuState.channel))}
		pending={pendingRuleIds.has(findExistingRule(menuState.airing, menuState.channel)?.RecordingRuleID ?? '')}
		onWatch={() => onWatch(menuState!.channel)}
		onAddToMultiView={onAddToMultiView ? () => onAddToMultiView?.(menuState!.channel) : undefined}
		onPopout={onPopout ? () => onPopout?.(menuState!.channel) : undefined}
		onRecordEpisode={() => {
			if (!menuState) return;
			const { airing, channel } = menuState;
			closeContextMenu();
			if (officialDvrActive && !airing.series_id && !isFallbackConfirmSuppressed()) {
				fallbackConfirmTarget = { mode: 'episode', airing, channel };
				return;
			}
			onRecordEpisode(airing.series_id, channel.channel_number, airing.start);
		}}
		onRecordSeries={() => {
			if (!menuState) return;
			const { airing, channel } = menuState;
			closeContextMenu();
			if (officialDvrActive && !airing.series_id && !isFallbackConfirmSuppressed()) {
				fallbackConfirmTarget = { mode: 'series', airing, channel };
				return;
			}
			onRecordSeries(airing.series_id || 'auto', channel.channel_number, {
				title: airing.title,
			});
		}}
		onRecordTeam={(team) => {
			if (!menuState) return;
			optionsDialogState = { airing: menuState.airing, channel: menuState.channel, team };
			closeContextMenu();
		}}
		onOpenOptions={() => {
			if (!menuState) return;
			optionsDialogState = { airing: menuState.airing, channel: menuState.channel };
			closeContextMenu();
		}}
		onCancelRule={(ruleId) => {
			if (!menuState) return;
			const title = menuState.airing.title;
			closeContextMenu();
			ruleToCancelTarget = { ruleId, title };
		}}
		scheduledAiring={scheduledFor(menuState.airing, menuState.channel)}
		onSetSkipped={onSetAiringSkipped
			? (airing, skipped) => {
					closeContextMenu();
					onSetAiringSkipped(airing, skipped);
				}
			: undefined}
		onClose={closeContextMenu}
	/>
{/if}

{#if fallbackConfirmTarget}
	<HDHomeRunFallbackConfirmModal
		title={fallbackConfirmTarget.airing.title}
		onConfirm={(dontAskAgain) => {
			if (dontAskAgain) setFallbackConfirmSuppressed(true);
			const target = fallbackConfirmTarget;
			fallbackConfirmTarget = null;
			if (!target) return;
			if (target.mode === 'episode') {
				onRecordEpisode(target.airing.series_id, target.channel.channel_number, target.airing.start);
			} else {
				onRecordSeries(target.airing.series_id || 'auto', target.channel.channel_number, {
					title: target.airing.title,
				});
			}
		}}
		onClose={() => (fallbackConfirmTarget = null)}
	/>
{/if}

{#if ruleToCancelTarget}
	<HDHomeRunCancelRuleModal
		title={ruleToCancelTarget.title}
		onConfirm={() => {
			const target = ruleToCancelTarget;
			ruleToCancelTarget = null;
			if (target) onCancelRule(target.ruleId);
		}}
		onClose={() => (ruleToCancelTarget = null)}
	/>
{/if}

{#if optionsDialogState}
	<HDHomeRunRecordingOptionsDialog
		airing={optionsDialogState.airing}
		channelName={optionsDialogState.channel.name}
		channelNumber={optionsDialogState.channel.channel_number}
		{channels}
		isHd={optionsDialogState.channel.is_hd}
		canRecordSeries={canRecordSeries(optionsDialogState.airing)}
		team={optionsDialogState.team}
		{officialDvrActive}
		existingRule={findExistingRule(optionsDialogState.airing, optionsDialogState.channel)}
		loading={isLoadingFor(
			optionsDialogState.airing,
			optionsDialogState.channel,
			findExistingRule(optionsDialogState.airing, optionsDialogState.channel),
		)}
		onWatch={() => onWatch(optionsDialogState!.channel)}
		onCancelRule={(ruleId) => {
			onCancelRule(ruleId);
			optionsDialogState = null;
		}}
		onConfirm={(mode, options) => {
			if (!optionsDialogState) return;
			const targetChannel = options?.channel !== undefined ? options.channel : optionsDialogState.channel.channel_number;
			if (mode === 'episode') {
				onRecordEpisode(
					optionsDialogState.airing.series_id,
					targetChannel,
					optionsDialogState.airing.start,
					options,
				);
			} else {
				onRecordSeries(
					optionsDialogState.airing.series_id || 'auto',
					targetChannel,
					options,
				);
			}
			optionsDialogState = null;
		}}
		onUpdateRule={(ruleId, mode, options) => {
			if (!optionsDialogState) return;
			if (onUpdateRule) {
				onUpdateRule(ruleId, mode, options);
			} else {
				const targetChannel = options?.channel !== undefined ? options.channel : optionsDialogState.channel.channel_number;
				if (mode === 'episode') {
					onRecordEpisode(
						optionsDialogState.airing.series_id,
						targetChannel,
						optionsDialogState.airing.start,
						options,
					);
				} else {
					onRecordSeries(
						optionsDialogState.airing.series_id || 'auto',
						targetChannel,
						options,
					);
				}
			}
			optionsDialogState = null;
		}}
		onClose={() => (optionsDialogState = null)}
	/>
{/if}

<style>
	.guide-toolbar {
		display: flex;
		align-items: center;
		gap: 0.5rem;
		margin: 0.75rem 0 0.5rem;
	}

	.guide-search-wrapper {
		position: relative;
		display: flex;
		align-items: center;
		max-width: 22rem;
		flex: 1;
	}

	.guide-jump-select {
		flex-shrink: 0;
		max-width: 8.5rem;
		padding: 0.45rem 0.5rem;
		border: 1px solid var(--color-border);
		border-radius: 0.5rem;
		background: var(--color-surface);
		color: var(--color-text);
		font: inherit;
		font-size: 0.85rem;
	}

	.guide-jump-select:focus {
		outline: none;
		border-color: var(--color-accent);
	}

	.search-icon {
		position: absolute;
		left: 0.75rem;
		font-size: 0.85rem;
		color: var(--color-text-muted);
		pointer-events: none;
	}

	.guide-search-input {
		width: 100%;
		padding: 0.45rem 2rem 0.45rem 2.2rem;
		border: 1px solid var(--color-border);
		border-radius: 0.5rem;
		background: var(--color-surface);
		color: var(--color-text);
		font: inherit;
		font-size: 0.88rem;
		transition: border-color 0.15s ease;
	}

	.guide-search-input:focus {
		outline: none;
		border-color: var(--color-accent);
	}

	.search-clear-btn {
		position: absolute;
		right: 0.5rem;
		background: none;
		border: none;
		color: var(--color-text-muted);
		padding: 0.2rem 0.4rem;
		font-size: 0.8rem;
		cursor: pointer;
		border-radius: 0.25rem;
	}

	.search-clear-btn:hover {
		color: var(--color-text);
	}

	/* 4-quadrant frozen-pane layout: pane-corner/pane-header/pane-channels stay
	   visually fixed while only pane-body natively scrolls (both axes). The
	   header and channel-column panes are re-positioned via CSS transforms
	   driven by the same scrollTop/scrollLeft state already tracked for
	   pane-body's onscroll handler, instead of relying on position:sticky —
	   sticky's per-element recalculation cost (previously one sticky node per
	   visible row, plus two per visible airing cell) is what caused mobile
	   scroll jank that virtualization and rAF batching alone didn't fix. */
	.quadrant-shell {
		display: grid;
		grid-template-columns: var(--channel-col-width, 10rem) 1fr;
		grid-template-rows: 3.5rem 1fr;
		border: 1px solid var(--color-border);
		border-radius: 0.75rem;
		margin: 0.5rem 0;
		flex: 1;
		min-height: 0;
		overflow: hidden;
	}

	.pane-corner {
		position: relative;
		z-index: 3;
		background: var(--color-surface);
		border-right: 1px solid var(--color-border);
		border-bottom: 1px solid var(--color-border);
	}

	.pane-header {
		position: relative;
		overflow: hidden;
		z-index: 2;
		background: var(--color-surface);
		border-bottom: 1px solid var(--color-border);
	}

	.pane-header-inner {
		position: relative;
		will-change: transform;
	}

	.pane-channels {
		position: relative;
		overflow: hidden;
		z-index: 1;
		background: var(--color-surface);
		border-right: 1px solid var(--color-border);
	}

	.pane-channels-inner {
		will-change: transform;
	}

	.pane-body {
		overflow: auto;
		overscroll-behavior: contain;
		position: relative;
	}

	.pane-body-inner {
		position: relative;
	}

	.day-corner {
		height: 1.5rem;
		background: var(--color-surface);
		border-bottom: 1px solid var(--color-border);
	}

	.corner-cell {
		height: 2rem;
		background: var(--color-surface);
	}

	.day-ruler {
		position: relative;
		height: 1.5rem;
		background: var(--color-surface);
		border-bottom: 1px solid var(--color-border);
	}

	.day-segment {
		position: absolute;
		top: 0;
		bottom: 0;
		border-left: 1px solid var(--color-border);
	}

	.day-label {
		position: absolute;
		top: 0;
		display: inline-flex;
		align-items: center;
		height: 1.5rem;
		max-width: calc(100% - 0.5rem);
		font-size: 0.75rem;
		font-weight: 600;
		color: var(--color-text);
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
		padding-left: 0.5rem;
	}

	.time-ruler {
		position: relative;
		height: 2rem;
		background: var(--color-surface);
	}

	.hour-mark {
		position: absolute;
		top: 0.4rem;
		font-size: 0.75rem;
		color: var(--color-text-muted);
		white-space: nowrap;
		padding-left: 0.25rem;
		border-left: 1px solid var(--color-border);
	}

	.channel-col {
		background: var(--color-surface);
		border-bottom: 1px solid var(--color-border);
		display: flex;
		align-items: center;
		flex-wrap: wrap;
		gap: 0.35rem;
		padding: 0.5rem;
		min-height: 4rem;
	}

	.channel-col.clickable {
		cursor: pointer;
		user-select: none;
		transition:
			background 0.15s ease,
			border-color 0.15s ease;
	}

	.channel-col.clickable:hover {
		background: var(--color-surface-hover, rgba(255, 255, 255, 0.05));
	}

	.channel-col.clickable:focus-visible {
		outline: 2px solid var(--color-accent);
		outline-offset: -2px;
	}

	.favorite-toggle {
		background: none;
		border: none;
		padding: 0;
		font-size: 1rem;
		line-height: 1;
		color: var(--color-text-muted);
		cursor: pointer;
	}

	.favorite-toggle.active {
		color: var(--color-accent);
	}

	.favorite-toggle:disabled {
		opacity: 0.6;
		cursor: default;
	}

	.channel-number {
		color: var(--color-text-muted);
		font-size: 0.85rem;
	}

	.channel-name {
		font-weight: 600;
		font-size: 0.9rem;
		width: 100%;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}

	.badge {
		font-size: 0.7rem;
		border: 1px solid var(--color-accent);
		color: var(--color-accent);
		border-radius: 0.3rem;
		padding: 0.05rem 0.3rem;
	}

	/* On narrow phones the channel column shrinks (see channelColWidthPx in
	   script); there's no room left for the channel name or HD badge, so hide
	   them and keep only the number + favorite star legible. */
	.quadrant-shell.narrow-channel-col .channel-name,
	.quadrant-shell.narrow-channel-col .badge {
		display: none;
	}

	.quadrant-shell.narrow-channel-col .channel-col {
		padding: 0.35rem;
		gap: 0.2rem;
		min-height: 3.25rem;
	}

	.channel-track {
		position: relative;
		min-height: 4rem;
		border-bottom: 1px solid var(--color-border);
	}

	/* Must match .channel-col's narrow min-height above (and rowHeightPx in
	   the script) — otherwise the channel column and program grid rows fall
	   out of sync while scrolling. */
	.quadrant-shell.narrow-channel-col .channel-track {
		min-height: 3.25rem;
	}

	.now-line {
		position: absolute;
		top: 0;
		bottom: 0;
		width: 2px;
		background: var(--color-accent);
		z-index: 1;
		pointer-events: none;
	}

	.time-ruler .now-line {
		top: 0;
		bottom: -0.5rem;
	}

	.airing-cell {
		position: absolute;
		top: 0.35rem;
		bottom: 0.35rem;
		left: 0;
		display: flex;
		flex-direction: column;
		justify-content: center;
		gap: 0.1rem;
		background: var(--color-surface);
		border: 1px solid var(--color-border);
		border-radius: 0.4rem;
		padding: 0.25rem 0.5rem;
		cursor: pointer;
		user-select: none;
		touch-action: pan-x pan-y;
		transition:
			opacity 0.15s ease,
			box-shadow 0.15s ease;
	}

	.airing-cell.live {
		border-color: var(--color-accent);
		background: color-mix(in srgb, var(--color-accent) 12%, var(--color-surface));
	}

	.airing-cell.search-match {
		border-color: var(--color-accent);
		box-shadow: 0 0 0 1px var(--color-accent);
		z-index: 2;
	}

	.airing-cell.search-dimmed {
		opacity: 0.35;
	}

	.airing-cell.cell-flash {
		animation: cellFlashPulse 1.2s ease infinite;
		z-index: 3;
	}

	@keyframes cellFlashPulse {
		0%,
		100% {
			transform: scale(1);
			box-shadow: 0 0 0 2px var(--color-accent);
		}
		50% {
			transform: scale(1.04);
			box-shadow: 0 0 12px var(--color-accent);
		}
	}

	.cell-time {
		font-size: 0.7rem;
		color: var(--color-text-muted);
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}

	.cell-title {
		font-size: 0.8rem;
		font-weight: 600;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}

	.cell-live-badge {
		font-size: 0.65rem;
		color: var(--color-error, #e05a5a);
		font-weight: 600;
	}

	.cell-pending-badge {
		color: var(--color-warning, #d9a441);
	}

	.cell-fallback-badge {
		margin-left: 0.25rem;
		color: var(--color-warning, #d9a441);
		border-bottom: 1px dotted var(--color-warning, #d9a441);
	}
</style>
