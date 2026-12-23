import { fireEvent, render, screen } from '@testing-library/svelte';
import { createRawSnippet } from 'svelte';
import { describe, expect, it, vi } from 'vitest';
import ProgramArtwork from './ProgramArtwork.svelte';
import type { ProgramArtworkSource } from '#lib/api.ts';

vi.mock('$app/env/public', () => ({ PUBLIC_API_BASE_URL: 'http://backend.example' }));

const PURDUE = 'https://a.espncdn.com/i/teamlogos/ncaa/500/2509.png';
const IOWA = 'https://a.espncdn.com/i/teamlogos/ncaa/500/2294.png';
const POSTER = 'https://img.example.com/poster.jpg';
const LEAGUE = '/api/artwork/leagues/college-football.png';

const LEAGUE_ON_BACKEND = `http://backend.example${LEAGUE}`;

const game: ProgramArtworkSource = {
	episode_title: 'Purdue at Iowa',
	matchup_logos: [PURDUE, IOWA],
	image_url: POSTER,
	league_logo_url: LEAGUE,
};
const placeholder = createRawSnippet(() => ({ render: () => '<div>🏈</div>' }));

function show(program: ProgramArtworkSource, layout?: 'poster' | 'banner') {
	const { container } = render(ProgramArtwork, { program, layout, placeholder });
	return () => [...container.querySelectorAll('img')];
}

const sources = (images: HTMLImageElement[]) => images.map((image) => image.getAttribute('src'));

describe('ProgramArtwork', () => {
	it.each(['poster', 'banner'] as const)('shows both teams in order in a %s', (layout) => {
		const images = show(game, layout);

		expect(sources(images())).toEqual([PURDUE, IOWA]);
		expect(screen.getByText('vs.')).toBeInTheDocument();
		expect(screen.getByRole('img', { name: 'Team logos: Purdue at Iowa' })).toHaveClass(layout);
	});

	it.each([0, 1])('moves on one step at a time when a picture fails (team %i first)', async (index) => {
		const images = show(game);

		await fireEvent.error(images()[index]);
		expect(sources(images())).toEqual([POSTER]);
		expect(images()[0]).not.toHaveClass('logo');
		expect(screen.queryByText('vs.')).not.toBeInTheDocument();

		await fireEvent.error(images()[0]);
		expect(sources(images())).toEqual([LEAGUE_ON_BACKEND]);
		expect(images()[0]).toHaveClass('logo');

		await fireEvent.error(images()[0]);
		expect(images()).toEqual([]);
		expect(screen.getByText('🏈')).toBeInTheDocument();
	});

	it.each([
		[0, 1],
		[1, 0],
	])('does not skip the next picture when both teams fail (%i, then %i)', async (first, second) => {
		const images = show(game);
		const teams = images();

		await fireEvent.error(teams[first]);
		await fireEvent.error(teams[second]);

		expect(sources(images())).toEqual([POSTER]);
	});

	it('tries the pictures of another program', async () => {
		const { container, rerender } = render(ProgramArtwork, { program: game });
		await fireEvent.error(container.querySelector('img')!);
		await rerender({
			program: { ...game, matchup_logos: [IOWA, 'https://a.espncdn.com/i/teamlogos/ncaa/500/84.png'] },
		});
		expect(container.querySelectorAll('img')).toHaveLength(2);
	});

	it('shows the picture of a program that is not a game of two known teams', () => {
		const images = show({ ...game, matchup_logos: null });
		expect(sources(images())).toEqual([POSTER]);
	});

	it('shows the league when there is no picture', () => {
		const images = show({ league_logo_url: LEAGUE });
		expect(sources(images())).toEqual([LEAGUE_ON_BACKEND]);
	});

	it('shows the placeholder when there is nothing else', () => {
		show({});
		expect(screen.getByText('🏈')).toBeInTheDocument();
	});
});
