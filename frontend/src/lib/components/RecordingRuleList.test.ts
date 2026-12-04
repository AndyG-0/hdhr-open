import { render, screen } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';
import RecordingRuleList from './RecordingRuleList.svelte';

const rule = { RecordingRuleID: 'rule_1', SeriesID: '', Title: 'Channel 10.2', ChannelOnly: '10.2' };

function renderList(extra: object) {
	render(RecordingRuleList, {
		props: { rules: [{ ...rule, ...extra }], loadingRuleId: null, onEdit: vi.fn(), onCancel: vi.fn() },
	});
}

describe('RecordingRuleList.svelte', () => {
	it('names the game a sports rule is for, and why it is not scheduled', () => {
		renderList({ DisplayTitle: 'Eagles at Cardinals', SportsGuideState: 'not_on_channel' });
		expect(screen.getByText('Eagles at Cardinals')).toBeTruthy();
		expect(screen.queryByText('Channel 10.2')).toBeNull();
		expect(screen.getByText('Not on this channel')).toBeTruthy();
	});

	it('shows the rule title and no state otherwise', () => {
		renderList({});
		expect(screen.getByText('Channel 10.2')).toBeTruthy();
		expect(screen.queryByText('Waiting for guide')).toBeNull();
	});

	it('shows the year only when it is not this one', () => {
		const year = new Date().getFullYear();
		const at = (y: number) => new Date(y, 5, 15, 12).getTime() / 1000;
		renderList({ DateTimeOnly: at(year) });
		expect(screen.queryByText(new RegExp(String(year)))).toBeNull();
		renderList({ DateTimeOnly: at(year + 1) });
		expect(screen.getByText(new RegExp(String(year + 1)))).toBeTruthy();
	});

	it('says which team a game rule is for', () => {
		renderList({ DateTimeOnly: 1_900_000_000, SportsTeam: 'Arizona Cardinals' });
		expect(screen.getByText('Game · Arizona Cardinals')).toBeTruthy();
		expect(screen.queryByText('Single Episode')).toBeNull();
	});
});
