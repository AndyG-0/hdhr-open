import { afterEach, describe, expect, it } from 'vitest';
import { captureScrollAnchor } from './scroll-anchor.ts';

/** jsdom does no layout: give each element a settable top/height. */
function setRect(el: Element, top: number, height = 100) {
	el.getBoundingClientRect = () =>
		({
			top,
			bottom: top + height,
			left: 0,
			right: 0,
			width: 0,
			height,
			x: 0,
			y: top,
			toJSON() {
				return this;
			},
		}) as DOMRect;
}

function makeScroller() {
	const scroller = document.createElement('div');
	scroller.innerHTML = `
		<h2 id="recorded">Recorded</h2>
		<div class="recording" id="card"></div>
		<h2 id="scheduled">Scheduled Recordings</h2>
		<div class="rule-card" id="rule"></div>`;
	document.body.appendChild(scroller);
	setRect(scroller, 100, 700);
	return {
		scroller,
		el: (id: string) => scroller.querySelector(`#${id}`)!,
	};
}

describe('captureScrollAnchor', () => {
	afterEach(() => {
		document.body.innerHTML = '';
	});

	it('scrolls by however far the anchor was pushed down', () => {
		const { scroller, el } = makeScroller();
		// Flung past the grid: the Scheduled heading is in view.
		setRect(el('recorded'), -5000);
		setRect(el('card'), -900);
		setRect(el('scheduled'), 173, 40);
		setRect(el('rule'), 220);
		scroller.scrollTop = 6000;

		const restore = captureScrollAnchor(scroller);
		// A page of cards lands above it.
		setRect(el('scheduled'), 21_673, 40);
		setRect(el('rule'), 21_720);
		restore();

		expect(scroller.scrollTop).toBe(6000 + 21_500);
	});

	it('leaves the scroll position alone when the anchor did not move', () => {
		const { scroller, el } = makeScroller();
		// Looking at the last card; new cards append below it.
		setRect(el('recorded'), -5000);
		setRect(el('card'), 150, 700);
		setRect(el('scheduled'), 850);
		setRect(el('rule'), 900);
		scroller.scrollTop = 6000;

		const restore = captureScrollAnchor(scroller);
		setRect(el('scheduled'), 20_050);
		setRect(el('rule'), 20_100);
		restore();

		expect(scroller.scrollTop).toBe(6000);
	});

	it('prefers an element that starts in view over a sliver of one above it', () => {
		const { scroller, el } = makeScroller();
		setRect(el('recorded'), -5000);
		// Only the card's bottom 30px shows at the top of the scroller (top 100).
		setRect(el('card'), 30, 100);
		setRect(el('scheduled'), 173, 40);
		setRect(el('rule'), 220);
		scroller.scrollTop = 1000;

		const restore = captureScrollAnchor(scroller);
		// New cards go in after that card, pushing the heading down.
		setRect(el('scheduled'), 4_890, 40);
		restore();

		expect(scroller.scrollTop).toBe(1000 + 4_717);
	});

	it('keeps a mostly visible card in place, so new cards append below it', () => {
		const { scroller, el } = makeScroller();
		setRect(el('recorded'), -5000);
		// Most of the last card shows; the Scheduled heading is just below it.
		setRect(el('card'), 18, 760);
		setRect(el('scheduled'), 790, 40);
		scroller.scrollTop = 3000;

		const restore = captureScrollAnchor(scroller);
		setRect(el('scheduled'), 23_290, 40);
		restore();

		expect(scroller.scrollTop).toBe(3000);
	});

	it('anchors on an element that fills the whole view', () => {
		const { scroller, el } = makeScroller();
		setRect(el('recorded'), -5000);
		setRect(el('card'), -200, 1200); // fills the whole view
		setRect(el('scheduled'), 1000, 40);
		setRect(el('rule'), 1050);
		scroller.scrollTop = 3000;

		const restore = captureScrollAnchor(scroller);
		setRect(el('card'), 300, 1200);
		restore();

		expect(scroller.scrollTop).toBe(3500);
	});

	it('does nothing if the anchor was removed', () => {
		const { scroller, el } = makeScroller();
		setRect(el('recorded'), 110, 40);
		scroller.scrollTop = 500;

		const restore = captureScrollAnchor(scroller);
		el('recorded').remove();
		expect(() => restore()).not.toThrow();
		expect(scroller.scrollTop).toBe(500);
	});
});
