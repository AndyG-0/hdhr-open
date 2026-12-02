import { render, screen } from '@testing-library/svelte';
import { tick } from 'svelte';
import { describe, expect, it, vi, afterEach } from 'vitest';
import VirtualizedRecordingGrid from './VirtualizedRecordingGrid.svelte';
import type { HDHomeRunRecording } from '#lib/api.ts';

vi.mock('$app/env/public', () => ({ PUBLIC_API_BASE_URL: 'http://api.test' }));

function makeRecording(i: number): HDHomeRunRecording {
	return {
		recording_id: `rec-${i}`,
		title: `Recording ${i}`,
		channel_name: 'Test Channel',
		start: 1000 + i,
		record_end: 2000 + i,
	};
}

/** Stubs every element's clientWidth/getBoundingClientRect().top, and
 * window.innerHeight, so the grid's column/row math and scroll-position
 * read are deterministic - jsdom does no real layout. */
function stubLayout({
	clientWidthPx,
	gridTopPx,
	innerHeightPx,
}: {
	clientWidthPx: number;
	gridTopPx: number;
	innerHeightPx: number;
}) {
	Object.defineProperty(HTMLElement.prototype, 'clientWidth', {
		configurable: true,
		value: clientWidthPx,
	});
	vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({
		top: gridTopPx,
		bottom: gridTopPx,
		left: 0,
		right: 0,
		width: clientWidthPx,
		height: 0,
		x: 0,
		y: gridTopPx,
		toJSON() {
			return this;
		},
	} as DOMRect);
	Object.defineProperty(window, 'innerHeight', { configurable: true, value: innerHeightPx });
}

const noop = vi.fn();

describe('VirtualizedRecordingGrid.svelte', () => {
	afterEach(() => {
		vi.restoreAllMocks();
	});

	it('renders every item with no spacers below the virtualization threshold', () => {
		const items = Array.from({ length: 10 }, (_, i) => makeRecording(i));
		const { container } = render(VirtualizedRecordingGrid, {
			props: {
				items,
				deletingRecordingId: null,
				onPlay: noop,
				onPopout: noop,
				onToggleProtected: noop,
				onDelete: noop,
			},
		});

		for (const recording of items) {
			expect(screen.getByText(recording.title)).toBeInTheDocument();
		}
		expect(container.querySelectorAll('.grid-spacer')).toHaveLength(0);
	});

	it('windows to only the rows near the scroll position above the virtualization threshold', () => {
		// 752px container -> 4 columns of 176px; grid flush with the top of the
		// viewport, so only the first few rows should actually be rendered.
		stubLayout({ clientWidthPx: 752, gridTopPx: 0, innerHeightPx: 1000 });

		const items = Array.from({ length: 100 }, (_, i) => makeRecording(i));
		const { container } = render(VirtualizedRecordingGrid, {
			props: {
				items,
				deletingRecordingId: null,
				onPlay: noop,
				onPopout: noop,
				onToggleProtected: noop,
				onDelete: noop,
			},
		});

		// Row height for a 176px column: 176*1.5 (poster) + 112 (text block) + 22
		// (card padding) + 16 (gap) = 414px. viewport 1000px / 414 ~= 2.4 -> ceil
		// 3, plus the default overscan of 2 rows = 5 visible rows -> 20 cards.
		expect(screen.getByText('Recording 0')).toBeInTheDocument();
		expect(screen.getByText('Recording 19')).toBeInTheDocument();
		expect(screen.queryByText('Recording 20')).not.toBeInTheDocument();
		expect(screen.queryByText('Recording 99')).not.toBeInTheDocument();

		const spacers = container.querySelectorAll<HTMLDivElement>('.grid-spacer');
		expect(spacers).toHaveLength(2);
		expect(spacers[0].style.height).toBe('0px');
		// 25 total rows - 5 visible = 20 rows skipped below, at 414px each.
		expect(spacers[1].style.height).toBe('8280px');
	});

	it('shifts the window down, and grows the top spacer, once scrolled past the first rows', () => {
		// Same 752px/4-column layout, but the grid has scrolled 3000px past
		// the top of the viewport.
		stubLayout({ clientWidthPx: 752, gridTopPx: -3000, innerHeightPx: 500 });

		const items = Array.from({ length: 100 }, (_, i) => makeRecording(i));
		render(VirtualizedRecordingGrid, {
			props: {
				items,
				deletingRecordingId: null,
				onPlay: noop,
				onPopout: noop,
				onToggleProtected: noop,
				onDelete: noop,
			},
		});

		// 3000/414 ~= 7.2 -> floor 7, minus overscan 2 = row 5 is the first
		// rendered row = item index 20.
		expect(screen.queryByText('Recording 19')).not.toBeInTheDocument();
		expect(screen.getByText('Recording 20')).toBeInTheDocument();
	});

	it('keeps its real height, with no cards, once scrolled far past it', () => {
		// 752px / 4 columns -> 414px rows (see above); 100 items = 25 rows.
		stubLayout({ clientWidthPx: 752, gridTopPx: -50000, innerHeightPx: 500 });

		const items = Array.from({ length: 100 }, (_, i) => makeRecording(i));
		const { container } = render(VirtualizedRecordingGrid, {
			props: {
				items,
				deletingRecordingId: null,
				onPlay: noop,
				onPopout: noop,
				onToggleProtected: noop,
				onDelete: noop,
			},
		});

		expect(screen.queryByText(/^Recording \d+$/)).not.toBeInTheDocument();
		const spacers = container.querySelectorAll<HTMLDivElement>('.grid-spacer');
		const total = [...spacers].reduce((sum, el) => sum + parseFloat(el.style.height), 0);
		expect(total).toBe(25 * 414);
	});

	it('re-windows when a scrolling container (not the window) scrolls', async () => {
		// The Recordings page scrolls inside .recordings-page, not the window.
		stubLayout({ clientWidthPx: 752, gridTopPx: -3000, innerHeightPx: 500 });

		const scroller = document.createElement('div');
		document.body.appendChild(scroller);
		const items = Array.from({ length: 100 }, (_, i) => makeRecording(i));
		render(VirtualizedRecordingGrid, {
			target: scroller,
			props: {
				items,
				deletingRecordingId: null,
				onPlay: noop,
				onPopout: noop,
				onToggleProtected: noop,
				onDelete: noop,
			},
		});
		expect(screen.queryByText('Recording 0')).not.toBeInTheDocument();

		// Scroll the container back to the top of the grid.
		stubLayout({ clientWidthPx: 752, gridTopPx: 0, innerHeightPx: 500 });
		const raf = vi.spyOn(window, 'requestAnimationFrame').mockImplementation((cb) => {
			cb(0);
			return 1;
		});
		scroller.dispatchEvent(new Event('scroll'));
		await tick();

		expect(raf).toHaveBeenCalled();
		expect(screen.getByText('Recording 0')).toBeInTheDocument();
		scroller.remove();
	});

	it('sizes the spacers from the rendered cards once they have a height', async () => {
		stubLayout({ clientWidthPx: 752, gridTopPx: 0, innerHeightPx: 500 });
		// Rendered cards are 484px tall: rows are 484 + 16px gap = 500px.
		Object.defineProperty(HTMLElement.prototype, 'offsetHeight', { configurable: true, value: 484 });

		const items = Array.from({ length: 100 }, (_, i) => makeRecording(i));
		const { container } = render(VirtualizedRecordingGrid, {
			props: {
				items,
				deletingRecordingId: null,
				onPlay: noop,
				onPopout: noop,
				onToggleProtected: noop,
				onDelete: noop,
			},
		});
		await tick();

		// 500px viewport / 500px rows = 1 row + 2 overscan = 3 rows rendered;
		// the other 22 rows are below.
		const spacers = container.querySelectorAll<HTMLDivElement>('.grid-spacer');
		expect(spacers[1].style.height).toBe(`${22 * 500}px`);
		Object.defineProperty(HTMLElement.prototype, 'offsetHeight', { configurable: true, value: 0 });
	});

	it('keeps the tallest row height seen, so the spacers never shrink mid-scroll', async () => {
		// On a phone each card is its own row and card heights differ; re-sizing
		// the spacers from a shorter card made iOS jump the list back up.
		stubLayout({ clientWidthPx: 752, gridTopPx: 0, innerHeightPx: 500 });
		Object.defineProperty(HTMLElement.prototype, 'offsetHeight', { configurable: true, value: 600 });

		const scroller = document.createElement('div');
		document.body.appendChild(scroller);
		const items = Array.from({ length: 100 }, (_, i) => makeRecording(i));
		const { container } = render(VirtualizedRecordingGrid, {
			target: scroller,
			props: {
				items,
				deletingRecordingId: null,
				onPlay: noop,
				onPopout: noop,
				onToggleProtected: noop,
				onDelete: noop,
			},
		});
		await tick();

		// 616px rows: 1 visible row + 2 overscan rendered, 22 below.
		const bottomSpacer = () => container.querySelectorAll<HTMLDivElement>('.grid-spacer')[1];
		expect(bottomSpacer().style.height).toBe(`${22 * 616}px`);
		const grid = container.querySelector<HTMLDivElement>('.recordings')!;
		expect(grid.style.getPropertyValue('--row-min')).toBe('600px');

		// The cards now in view are shorter; the row height must not shrink.
		Object.defineProperty(HTMLElement.prototype, 'offsetHeight', { configurable: true, value: 480 });
		// Run the frame callback after rAF returns, as a real browser does, so
		// the grid's pending-frame guard clears and later scrolls are heard.
		vi.spyOn(window, 'requestAnimationFrame').mockImplementation((cb) => {
			queueMicrotask(() => cb(0));
			return 1;
		});
		scroller.dispatchEvent(new Event('scroll'));
		await Promise.resolve();
		await tick();

		expect(bottomSpacer().style.height).toBe(`${22 * 616}px`);
		expect(grid.style.getPropertyValue('--row-min')).toBe('600px');

		// A taller card does grow it.
		Object.defineProperty(HTMLElement.prototype, 'offsetHeight', { configurable: true, value: 684 });
		scroller.dispatchEvent(new Event('scroll'));
		await Promise.resolve();
		await tick();

		expect(grid.style.getPropertyValue('--row-min')).toBe('684px');
		Object.defineProperty(HTMLElement.prototype, 'offsetHeight', { configurable: true, value: 0 });
		scroller.remove();
	});

	it('sets no minimum card height below the virtualization threshold', () => {
		Object.defineProperty(HTMLElement.prototype, 'offsetHeight', { configurable: true, value: 600 });
		const items = Array.from({ length: 10 }, (_, i) => makeRecording(i));
		const { container } = render(VirtualizedRecordingGrid, {
			props: {
				items,
				deletingRecordingId: null,
				onPlay: noop,
				onPopout: noop,
				onToggleProtected: noop,
				onDelete: noop,
			},
		});
		const grid = container.querySelector<HTMLDivElement>('.recordings')!;
		expect(grid.classList.contains('virtualized')).toBe(false);
		expect(grid.style.getPropertyValue('--row-min')).toBe('');
		Object.defineProperty(HTMLElement.prototype, 'offsetHeight', { configurable: true, value: 0 });
	});
});
