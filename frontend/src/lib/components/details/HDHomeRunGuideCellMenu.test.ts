import { render, screen, fireEvent } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';
import HDHomeRunGuideCellMenu from './HDHomeRunGuideCellMenu.svelte';
import type { HDHomeRunGuideEntry, ScheduledAiring } from '#lib/api.ts';

describe('HDHomeRunGuideCellMenu.svelte', () => {
	const mockAiring: HDHomeRunGuideEntry = {
		title: 'Evening Show',
		episode_title: 'Special Report',
		season_number: 2,
		episode_number: '5',
		synopsis: 'Tonight in-depth report',
		start: Math.floor(Date.now() / 1000) - 300,
		end: Math.floor(Date.now() / 1000) + 1500,
		is_new: true,
		is_hd: true,
	};

	const defaultProps = {
		airing: mockAiring,
		channelName: 'KDFW',
		channelNumber: '4.1',
		x: 100,
		y: 150,
		existingRule: null,
		loading: false,
		pending: false,
		onRecordEpisode: vi.fn(),
		onRecordSeries: vi.fn(),
		onOpenOptions: vi.fn(),
		onCancelRule: vi.fn(),
		onClose: vi.fn(),
	};

	it('renders airing title, episode header, and channel badge', () => {
		render(HDHomeRunGuideCellMenu, { props: defaultProps });

		expect(screen.getByText('Evening Show')).toBeInTheDocument();
		expect(screen.getByText(/S2E5 • Special Report/i)).toBeInTheDocument();
		expect(screen.getByText('4.1')).toBeInTheDocument();
		expect(screen.getByText('KDFW')).toBeInTheDocument();
	});

	it('renders Record Episode and Record Series buttons when no rule exists and triggers callbacks', async () => {
		const onRecordEpisode = vi.fn();
		const onRecordSeries = vi.fn();
		render(HDHomeRunGuideCellMenu, {
			props: {
				...defaultProps,
				onRecordEpisode,
				onRecordSeries,
			},
		});

		const recordEpBtn = screen.getByRole('menuitem', { name: /Record Episode/i });
		await fireEvent.click(recordEpBtn);
		expect(onRecordEpisode).toHaveBeenCalled();

		const recordSeriesBtn = screen.getByRole('menuitem', { name: /Record Series/i });
		await fireEvent.click(recordSeriesBtn);
		expect(onRecordSeries).toHaveBeenCalled();
	});

	it('renders Cancel Recording button when rule exists and calls onCancelRule with ruleId', async () => {
		const onCancelRule = vi.fn();
		render(HDHomeRunGuideCellMenu, {
			props: {
				...defaultProps,
				existingRule: {
					RecordingRuleID: 'rule-xyz',
					SeriesID: 'series-1',
					Title: 'Evening Show',
				},
				onCancelRule,
			},
		});

		const cancelBtn = screen.getByRole('menuitem', { name: /Cancel Recording/i });
		await fireEvent.click(cancelBtn);

		expect(onCancelRule).toHaveBeenCalledWith('rule-xyz');
	});

	it('renders Watch button for live airing and triggers onWatch', async () => {
		const onWatch = vi.fn();
		render(HDHomeRunGuideCellMenu, {
			props: {
				...defaultProps,
				onWatch,
			},
		});

		const watchBtn = screen.getByRole('menuitem', { name: /Watch/i });
		await fireEvent.click(watchBtn);

		expect(onWatch).toHaveBeenCalled();
	});

	it('calls onClose when Escape key is pressed', async () => {
		const onClose = vi.fn();
		render(HDHomeRunGuideCellMenu, {
			props: {
				...defaultProps,
				onClose,
			},
		});

		await fireEvent.keyDown(window, { key: 'Escape' });
		expect(onClose).toHaveBeenCalled();
	});

	describe('skipping one airing', () => {
		const scheduledAiring: ScheduledAiring = {
			id: 'sched_1',
			rule_id: 'rule_1',
			title: 'Evening Show',
			episode_title: null,
			season_number: null,
			episode_number: null,
			channel_number: '4.1',
			start: mockAiring.start!,
			record_start: mockAiring.start!,
			record_end: mockAiring.end!,
			status: 'scheduled',
		};
		const seriesRule = { RecordingRuleID: 'rule_1', SeriesID: 'EP1', Title: 'Evening Show' };

		it('is offered for an airing of a series rule, and can be undone', async () => {
			const onSetSkipped = vi.fn();
			const props = { ...defaultProps, existingRule: seriesRule, scheduledAiring, onSetSkipped };
			const { rerender } = render(HDHomeRunGuideCellMenu, { props });
			await fireEvent.click(screen.getByText('Skip this airing'));
			expect(onSetSkipped).toHaveBeenLastCalledWith(scheduledAiring, true);

			const skipped: ScheduledAiring = { ...scheduledAiring, status: 'cancelled' };
			await rerender({ ...props, scheduledAiring: skipped });
			await fireEvent.click(screen.getByText('Record after all'));
			expect(onSetSkipped).toHaveBeenLastCalledWith(skipped, false);
		});

		it('is not offered once it is recording or for a single airing rule', async () => {
			const props = { ...defaultProps, existingRule: seriesRule, scheduledAiring, onSetSkipped: vi.fn() };
			const { rerender } = render(HDHomeRunGuideCellMenu, {
				props: { ...props, scheduledAiring: { ...scheduledAiring, status: 'in_progress' as const } },
			});
			expect(screen.queryByText('Skip this airing')).toBeNull();
			await rerender({ ...props, existingRule: { ...seriesRule, DateTimeOnly: mockAiring.start! } });
			expect(screen.queryByText('Skip this airing')).toBeNull();
		});
	});

	it('offers a movie only as a single recording', () => {
		render(HDHomeRunGuideCellMenu, { props: { ...defaultProps, airing: { ...mockAiring, is_movie: true } } });

		expect(screen.getByRole('menuitem', { name: /Record Movie/ })).toBeInTheDocument();
		expect(screen.queryByRole('menuitem', { name: /Record Series/ })).not.toBeInTheDocument();
	});

	it('offers a game, its league, and each team', async () => {
		const onRecordTeam = vi.fn();
		const airing: HDHomeRunGuideEntry = {
			...mockAiring,
			title: 'NFL Football',
			matchup_teams: ['Chicago Bears', 'Detroit Lions'],
		};
		render(HDHomeRunGuideCellMenu, { props: { ...defaultProps, airing, onRecordTeam } });

		expect(screen.getByRole('menuitem', { name: /Record Game/ })).toBeInTheDocument();
		expect(screen.getByRole('menuitem', { name: 'Record All NFL Football' })).toBeInTheDocument();
		await fireEvent.click(screen.getByRole('menuitem', { name: 'Record Detroit Lions…' }));
		expect(onRecordTeam).toHaveBeenCalledWith('Detroit Lions');
	});

	it('keeps the series button of a sports show that is not a game', () => {
		const airing: HDHomeRunGuideEntry = { ...mockAiring, title: 'Golf Life', category: 'Sports', matchup_teams: null };
		render(HDHomeRunGuideCellMenu, { props: { ...defaultProps, airing } });

		expect(screen.getByRole('menuitem', { name: /Record Series/ })).toBeInTheDocument();
	});
});
