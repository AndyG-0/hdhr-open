import { render, screen } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';
import DiscoveryCard from './DiscoveryCard.svelte';
import type { HDHomeRunGuideEntry } from '#lib/api.ts';

vi.mock('$app/env/public', () => ({ PUBLIC_API_BASE_URL: 'http://api.test' }));

function makeAiring(overrides: Partial<HDHomeRunGuideEntry> = {}): HDHomeRunGuideEntry {
	return {
		title: 'Morning Show',
		episode_title: null,
		start: null,
		end: null,
		channel_number: '4.1',
		...overrides,
	};
}

describe('DiscoveryCard', () => {
	it('shows a source badge for a non-personalized item', () => {
		render(DiscoveryCard, { airing: makeAiring({ source: 'network_pick' }), onSelect: vi.fn() });

		expect(screen.getByText('Network pick')).toBeInTheDocument();
	});

	it.each([
		['top_pick', 'Top pick'],
		['coming_up', 'Coming up'],
	])('labels a %s item', (source, label) => {
		render(DiscoveryCard, { airing: makeAiring({ source }), onSelect: vi.fn() });

		expect(screen.getByText(label)).toBeInTheDocument();
	});

	it('hides the source badge for a personalized item', () => {
		render(DiscoveryCard, { airing: makeAiring({ source: 'personalized' }), onSelect: vi.fn() });

		expect(screen.queryByText('Network pick')).not.toBeInTheDocument();
		expect(screen.queryByText('Active rule')).not.toBeInTheDocument();
	});

	it('hides the source badge when source is absent', () => {
		render(DiscoveryCard, { airing: makeAiring(), onSelect: vi.fn() });

		expect(screen.queryByText('Favorite team')).not.toBeInTheDocument();
	});

	it('renders repeated categories once instead of crashing on duplicate keys', () => {
		render(DiscoveryCard, { airing: makeAiring({ category: 'Sports, Football, Sports' }), onSelect: vi.fn() });

		expect(screen.getAllByText('Sports')).toHaveLength(1);
		expect(screen.getByText('Football')).toBeInTheDocument();
	});

	it('shows a movie by its release year', () => {
		render(DiscoveryCard, {
			airing: makeAiring({ title: 'Heist', bucket: 'movies', original_airdate: 1420070400, start: 1_700_000_000 }),
			onSelect: vi.fn(),
		});

		expect(screen.getByText('2015')).toBeInTheDocument();
	});

	it('shows when a rerun first aired, but not for a new episode airing the same day', () => {
		const { unmount } = render(DiscoveryCard, {
			airing: makeAiring({ original_airdate: 983664000, start: 1_700_000_000 }),
			onSelect: vi.fn(),
		});
		expect(screen.getByText('Aired Mar 4, 2001')).toBeInTheDocument();
		unmount();

		// 2023-11-14 UTC midnight, airing that evening
		render(DiscoveryCard, {
			airing: makeAiring({ original_airdate: 1699920000, start: 1_699_999_200 }),
			onSelect: vi.fn(),
		});
		expect(screen.queryByText(/^Aired /)).not.toBeInTheDocument();
	});

	it('shows the recording badge only when a rule covers the airing', () => {
		const { unmount } = render(DiscoveryCard, { airing: makeAiring(), onSelect: vi.fn() });
		expect(screen.queryByText('● Recording')).not.toBeInTheDocument();
		unmount();

		render(DiscoveryCard, { airing: makeAiring(), onSelect: vi.fn(), isRecording: true });
		expect(screen.getByText('● Recording')).toBeInTheDocument();
	});
});
