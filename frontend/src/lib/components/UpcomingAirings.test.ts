import { fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { listScheduledAirings, setAiringSkipped } = vi.hoisted(() => ({
	listScheduledAirings: vi.fn(),
	setAiringSkipped: vi.fn(),
}));
vi.mock('#lib/api.ts', () => ({ api: { listScheduledAirings, setAiringSkipped } }));

import UpcomingAirings from './UpcomingAirings.svelte';

const airing = {
	id: 'sched_1',
	rule_id: 'rule_1',
	title: 'Nightly Show',
	episode_title: 'Episode A',
	season_number: 1,
	episode_number: 1,
	channel_number: '7.1',
	start: 1_900_000_000,
	record_start: 1_900_000_000,
	record_end: 1_900_003_600,
	status: 'scheduled',
};
const onRulesChanged = vi.fn();

function renderList() {
	render(UpcomingAirings, { props: { rules: [], onRulesChanged } });
}

describe('UpcomingAirings.svelte', () => {
	beforeEach(() => {
		vi.clearAllMocks();
		listScheduledAirings.mockResolvedValue([airing]);
	});

	it('skips an airing and can bring it back', async () => {
		setAiringSkipped.mockResolvedValueOnce([{ ...airing, status: 'cancelled' }]).mockResolvedValueOnce([airing]);
		renderList();
		await fireEvent.click(await screen.findByRole('button', { name: 'Skip this airing', hidden: true }));
		expect(setAiringSkipped).toHaveBeenCalledWith('sched_1', true);
		await fireEvent.click(await screen.findByRole('button', { name: 'Record after all', hidden: true }));
		expect(setAiringSkipped).toHaveBeenLastCalledWith('sched_1', false);
		expect(onRulesChanged).not.toHaveBeenCalled();
	});

	it('reports when the rule went with the airing', async () => {
		setAiringSkipped.mockResolvedValue([]);
		renderList();
		await fireEvent.click(await screen.findByRole('button', { name: 'Skip this airing', hidden: true }));
		await waitFor(() => expect(onRulesChanged).toHaveBeenCalled());
	});

	it('cannot skip an airing that is already recording', async () => {
		listScheduledAirings.mockResolvedValue([{ ...airing, status: 'in_progress' }]);
		renderList();
		await screen.findByText('Nightly Show');
		expect(screen.queryByRole('button', { hidden: true })).toBeNull();
	});

	it('shows why skipping failed', async () => {
		setAiringSkipped.mockRejectedValue(new Error('Only an upcoming airing can be cancelled'));
		renderList();
		await fireEvent.click(await screen.findByRole('button', { name: 'Skip this airing', hidden: true }));
		expect(await screen.findByText('Only an upcoming airing can be cancelled')).toBeInTheDocument();
	});

	it('names the team a game is being recorded for', async () => {
		listScheduledAirings.mockResolvedValue([
			{ ...airing, title: 'NFL Football', rule_title: 'Arizona Cardinals', rule_source: 'sports_team' },
		]);
		renderList();
		expect(await screen.findByText('Recorded for Arizona Cardinals')).toBeInTheDocument();
	});
});
