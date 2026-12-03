/** Keeps what the user is looking at in place across a DOM change inside a
 * scrolling container - a manual stand-in for CSS scroll anchoring, which
 * iOS Safari doesn't do. Without it, content inserted above the viewport
 * (e.g. the next page of recordings landing while the user has scrolled on
 * to Scheduled Recordings) pushes everything they were looking at down.
 *
 * Call before the change; call the returned function once the DOM has
 * updated. The anchor is the first element matching `selector` that the
 * user can mostly see: one that starts inside the scroller's visible area,
 * or at least half of which is showing. A thin sliver of a card's bottom
 * edge doesn't count - cards added right after it would still push the rest
 * of the view down - unless nothing else qualifies.
 */
export const DEFAULT_SCROLL_ANCHOR_SELECTOR = 'h2, h3, .recording, .rule-card';

export function captureScrollAnchor(
	scroller: HTMLElement,
	selector: string = DEFAULT_SCROLL_ANCHOR_SELECTOR,
): () => void {
	const { top: visibleTop, bottom: visibleBottom } = scroller.getBoundingClientRect();
	const visibleHeight = visibleBottom - visibleTop;
	let anchor: Element | null = null;
	let sliver: Element | null = null;
	for (const el of scroller.querySelectorAll(selector)) {
		const rect = el.getBoundingClientRect();
		if (rect.top >= visibleBottom) break;
		if (rect.bottom <= visibleTop) continue;
		const shown = Math.min(rect.bottom, visibleBottom) - Math.max(rect.top, visibleTop);
		if (rect.top >= visibleTop || shown >= Math.min(rect.height, visibleHeight) / 2) {
			anchor = el;
			break;
		}
		sliver ??= el;
	}
	const anchorEl = anchor ?? sliver;
	if (!anchorEl) return () => {};
	const topBefore = anchorEl.getBoundingClientRect().top;
	return () => {
		if (!anchorEl.isConnected) return;
		const shift = anchorEl.getBoundingClientRect().top - topBefore;
		if (Math.abs(shift) > 0.5) scroller.scrollTop += shift;
	};
}
