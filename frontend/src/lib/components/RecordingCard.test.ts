import { render, screen } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';
import RecordingCard from './RecordingCard.svelte';
import type { HDHomeRunRecording } from '#lib/api.ts';

vi.mock('$app/env/public', () => ({ PUBLIC_API_BASE_URL: 'http://api.test' }));

function makeRecording(overrides: Partial<HDHomeRunRecording> = {}): HDHomeRunRecording {
	return {
		recording_id: 'rec-1',
		title: 'The Addams Family',
		episode_title: null,
		start: 1_700_000_000,
		record_end: 1_700_003_600,
		provider: 'builtin',
		...overrides,
	} as HDHomeRunRecording;
}

describe('RecordingCard', () => {
	it('shows a movie recording by its release year', () => {
		render(RecordingCard, {
			recording: makeRecording({ category_type: 'movies', original_air_date: '662688000' }),
			variant: 'completed',
		});

		expect(screen.getByText('Released 1991')).toBeInTheDocument();
	});

	it('shows when an episode first aired', () => {
		render(RecordingCard, {
			recording: makeRecording({ title: 'Cheers', category_type: 'shows', original_air_date: '2001-03-04' }),
			variant: 'completed',
		});

		expect(screen.getByText('Original air date: Mar 4, 2001')).toBeInTheDocument();
	});

	it('shows nothing when there is no air date', () => {
		render(RecordingCard, { recording: makeRecording(), variant: 'completed' });

		expect(screen.queryByText(/Released|Original air date/)).not.toBeInTheDocument();
	});

	it('names the team a game was recorded for', () => {
		render(RecordingCard, {
			recording: makeRecording({ rule_title: 'Arizona Cardinals', rule_source: 'sports_team' }),
			variant: 'completed',
		});

		expect(screen.getByText('Recorded for Arizona Cardinals')).toBeInTheDocument();
	});

	it('names the series or keyword rule that recorded it', () => {
		const { unmount } = render(RecordingCard, {
			recording: makeRecording({ rule_title: 'Jeopardy!', rule_source: 'series' }),
			variant: 'completed',
		});
		expect(screen.getByText('Series rule: Jeopardy!')).toBeInTheDocument();
		unmount();

		render(RecordingCard, {
			recording: makeRecording({ rule_title: 'barbecue', rule_source: 'keyword' }),
			variant: 'completed',
		});
		expect(screen.getByText('Keyword rule: barbecue')).toBeInTheDocument();
	});

	it('says nothing about a rule for a manual recording', () => {
		render(RecordingCard, { recording: makeRecording(), variant: 'completed' });

		expect(screen.queryByText(/Recorded for|rule:/)).not.toBeInTheDocument();
	});
});
