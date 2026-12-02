import { render, screen, fireEvent } from '@testing-library/svelte';
import { describe, it, expect, vi } from 'vitest';
import HDHomeRunPlayerRecordMenu from './HDHomeRunPlayerRecordMenu.svelte';
import type { HDHomeRunGuideEntry } from '#lib/api.ts';

vi.mock('$app/env/public', () => ({ PUBLIC_API_BASE_URL: 'http://api.test' }));

const airing = { title: 'Cheers', series_id: 'C1' } as HDHomeRunGuideEntry;

function renderMenu(overrides: Partial<HDHomeRunGuideEntry> = {}) {
	render(HDHomeRunPlayerRecordMenu, {
		props: {
			currentRule: null,
			isPending: false,
			isActionLoading: false,
			channelName: 'KPIX',
			channelNumber: '5.1',
			effectiveAiring: { ...airing, ...overrides },
			officialDvrActive: false,
			showRecordMenu: true,
			showOptionsDialog: false,
			onRecordEpisode: vi.fn(),
			onRecordSeries: vi.fn(),
			onCancelRecording: vi.fn(),
			onConfirmOptions: vi.fn(),
		},
	});
}

describe('HDHomeRunPlayerRecordMenu', () => {
	it('offers the episode and the series of a show', () => {
		renderMenu();

		expect(screen.getByRole('button', { name: /Record Episode/ })).toBeInTheDocument();
		expect(screen.getByRole('button', { name: /Record Series/ })).toBeInTheDocument();
	});

	it('offers a movie only as a single recording', () => {
		renderMenu({ title: 'Heat', is_movie: true });

		expect(screen.getByRole('button', { name: /Record Movie/ })).toBeInTheDocument();
		expect(screen.queryByRole('button', { name: /Record Series/ })).not.toBeInTheDocument();
	});

	it('opens the options for a team of a game', async () => {
		renderMenu({ title: 'NFL Football', matchup_teams: ['Chicago Bears', 'Detroit Lions'] });

		expect(screen.getByRole('button', { name: /Record Game/ })).toBeInTheDocument();
		expect(screen.getByRole('button', { name: /Record All NFL Football/ })).toBeInTheDocument();
		await fireEvent.click(screen.getByRole('button', { name: /Record Chicago Bears…/ }));
		expect(screen.getByRole('button', { name: 'Record Matching Games' })).toBeInTheDocument();
	});
});
