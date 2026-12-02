<script lang="ts">
	import type { HDHomeRunRecording } from '#lib/api.ts';
	import RecordingCard from '#lib/components/RecordingCard.svelte';
	import {
		computeColumnsPerRow,
		computeColumnWidth,
		computeRowHeight,
		computeVisibleRowRange,
		GRID_GAP_PX,
		VIRTUALIZATION_THRESHOLD,
	} from '#lib/recording-grid-virtualization.ts';

	interface Props {
		items: HDHomeRunRecording[];
		deletingRecordingId: string | null;
		onPlay: (recording: HDHomeRunRecording) => void;
		onPopout: (recording: HDHomeRunRecording) => void;
		onToggleProtected: (recording: HDHomeRunRecording) => void;
		onDelete: (recording: HDHomeRunRecording) => void;
	}

	let { items, deletingRecordingId, onPlay, onPopout, onToggleProtected, onDelete }: Props = $props();

	let gridEl: HTMLDivElement | null = $state(null);
	let containerWidthPx = $state(0);
	let viewportHeightPx = $state(0);
	let scrollTopWithinGridPx = $state(0);
	// Height of a rendered row (card + gap), once there is one to measure. The
	// estimate from computeRowHeight is only a fallback: real cards are taller
	// whenever their badges wrap, and spacers sized from a low estimate shift
	// the cards around while scrolling.
	let measuredRowHeightPx = $state(0);

	const shouldVirtualize = $derived(items.length > VIRTUALIZATION_THRESHOLD);
	const columns = $derived(computeColumnsPerRow(containerWidthPx));
	const columnWidthPx = $derived(computeColumnWidth(containerWidthPx, columns));
	const rowHeightPx = $derived(measuredRowHeightPx > 0 ? measuredRowHeightPx : computeRowHeight(columnWidthPx));
	const totalRows = $derived(Math.ceil(items.length / columns));

	const visibleRange = $derived(
		shouldVirtualize
			? computeVisibleRowRange({ scrollTopWithinGridPx, viewportHeightPx, rowHeightPx, totalRows })
			: { startRow: 0, endRow: totalRows },
	);

	const windowedItems = $derived(
		shouldVirtualize ? items.slice(visibleRange.startRow * columns, visibleRange.endRow * columns) : items,
	);
	const topSpacerPx = $derived(shouldVirtualize ? Math.max(0, visibleRange.startRow * rowHeightPx) : 0);
	const bottomSpacerPx = $derived(shouldVirtualize ? Math.max(0, (totalRows - visibleRange.endRow) * rowHeightPx) : 0);

	// Measured from the grid's own position in the viewport (rather than tracking
	// document scroll position separately) so it stays correct even when content
	// above the grid changes height for reasons that aren't a scroll/resize event.
	function updateScrollMetrics() {
		if (!gridEl) return;
		scrollTopWithinGridPx = Math.max(0, -gridEl.getBoundingClientRect().top);
		viewportHeightPx = window.innerHeight;
		// Grid items stretch to their row's height, so any rendered card gives it.
		const card = gridEl.querySelector<HTMLElement>(':scope > :not(.grid-spacer)');
		if (card && card.offsetHeight > 0) measuredRowHeightPx = card.offsetHeight + GRID_GAP_PX;
	}

	let scrollRafId: number | null = null;

	function onScroll() {
		if (scrollRafId !== null) return;
		scrollRafId = requestAnimationFrame(() => {
			updateScrollMetrics();
			scrollRafId = null;
		});
	}

	$effect(() => {
		if (!shouldVirtualize) return;
		updateScrollMetrics();
		// Scroll events don't bubble, and the page usually scrolls inside a
		// container (.recordings-page) rather than the window, so listen in the
		// capture phase on the document to hear scrolling of any ancestor.
		document.addEventListener('scroll', onScroll, { capture: true, passive: true });
		window.addEventListener('resize', onScroll);
		return () => {
			document.removeEventListener('scroll', onScroll, { capture: true });
			window.removeEventListener('resize', onScroll);
			if (scrollRafId !== null) cancelAnimationFrame(scrollRafId);
			scrollRafId = null;
		};
	});

	$effect(() => {
		if (!gridEl) return;
		const el = gridEl;
		containerWidthPx = el.clientWidth;
		const observer = new ResizeObserver(() => {
			containerWidthPx = el.clientWidth;
		});
		observer.observe(el);
		return () => observer.disconnect();
	});
</script>

<div class="recordings" bind:this={gridEl}>
	{#if shouldVirtualize}
		<div class="grid-spacer" style={`height: ${topSpacerPx}px;`}></div>
	{/if}
	{#each windowedItems as recording, i (recording.recording_id ?? `${visibleRange.startRow * columns + i}`)}
		<RecordingCard
			{recording}
			variant="completed"
			onPlay={() => onPlay(recording)}
			onPopout={() => onPopout(recording)}
			onToggleProtected={recording.recording_id && recording.provider === 'builtin'
				? () => onToggleProtected(recording)
				: undefined}
			onDelete={() => onDelete(recording)}
			deleting={deletingRecordingId === recording.recording_id}
		/>
	{/each}
	{#if shouldVirtualize}
		<div class="grid-spacer" style={`height: ${bottomSpacerPx}px;`}></div>
	{/if}
</div>

<style>
	.recordings {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(11rem, 1fr));
		gap: 1rem;
		margin: 0.5rem 0 1.5rem;
	}

	.grid-spacer {
		grid-column: 1 / -1;
	}
</style>
