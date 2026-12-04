import { render, screen, fireEvent, within } from '@testing-library/svelte';
import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest';
import HDHomeRunGuideGrid from './HDHomeRunGuideGrid.svelte';
import type { HDHomeRunChannel, HDHomeRunFullGuideChannel } from '#lib/api.ts';

vi.mock('$app/env/public', () => ({ PUBLIC_API_BASE_URL: 'http://api.test' }));

describe('HDHomeRunGuideGrid.svelte', () => {
	const mockChannel: HDHomeRunChannel = {
		channel_number: '4.1',
		name: 'KDFW',
		is_hd: true,
		is_drm: false,
		stream_url: 'http://tuner.local/stream/4.1',
		playback_url: '/api/hdhomerun/watch/4.1',
		now: {
			title: 'Morning News',
			episode_title: 'Early Edition',
			start: Math.floor(Date.now() / 1000) - 300,
			end: Math.floor(Date.now() / 1000) + 1500,
		},
		next: null,
	};

	const mockFullGuide: HDHomeRunFullGuideChannel[] = [
		{
			channel_number: '4.1',
			channel_name: 'KDFW',
			airings: [
				{
					title: 'Morning News',
					episode_title: 'Early Edition',
					synopsis: 'Local breaking news and traffic',
					start: Math.floor(Date.now() / 1000) - 300,
					end: Math.floor(Date.now() / 1000) + 1500,
				},
				{
					title: 'Daytime Talk',
					episode_title: null,
					synopsis: 'Celebrity guests and gossip',
					start: Math.floor(Date.now() / 1000) + 1500,
					end: Math.floor(Date.now() / 1000) + 3300,
				},
			],
		},
	];

	beforeEach(() => {
		vi.useFakeTimers();
	});

	afterEach(() => {
		vi.useRealTimers();
	});

	it('renders channel list and airings', () => {
		render(HDHomeRunGuideGrid, {
			props: {
				channels: [mockChannel],
				fullGuide: mockFullGuide,
				recordingRules: [],
				pendingRuleIds: new Set<string>(),
				favoriteChannels: new Set<string>(),
				savingFavorite: false,
				recordingLoading: null,
				officialDvrActive: false,
				onWatch: vi.fn(),
				onRecordEpisode: vi.fn(),
				onRecordSeries: vi.fn(),
				onCancelRule: vi.fn(),
				onToggleFavorite: vi.fn(),
			},
		});

		expect(screen.getByText('4.1')).toBeInTheDocument();
		expect(screen.getByText('KDFW')).toBeInTheDocument();
		expect(screen.getByText('Morning News')).toBeInTheDocument();
	});

	it('toggles channel favorite on star click', async () => {
		const onToggleFavorite = vi.fn();
		render(HDHomeRunGuideGrid, {
			props: {
				channels: [mockChannel],
				fullGuide: mockFullGuide,
				recordingRules: [],
				pendingRuleIds: new Set<string>(),
				favoriteChannels: new Set<string>(),
				savingFavorite: false,
				recordingLoading: null,
				officialDvrActive: false,
				onWatch: vi.fn(),
				onRecordEpisode: vi.fn(),
				onRecordSeries: vi.fn(),
				onCancelRule: vi.fn(),
				onToggleFavorite,
			},
		});

		const favBtn = screen.getByRole('button', { name: /Add to favorites/i });
		await fireEvent.click(favBtn);

		expect(onToggleFavorite).toHaveBeenCalledWith('4.1');
	});

	it('debounces search by 150ms before showing search results panel', async () => {
		render(HDHomeRunGuideGrid, {
			props: {
				channels: [mockChannel],
				fullGuide: mockFullGuide,
				recordingRules: [],
				pendingRuleIds: new Set<string>(),
				favoriteChannels: new Set<string>(),
				savingFavorite: false,
				recordingLoading: null,
				officialDvrActive: false,
				onWatch: vi.fn(),
				onRecordEpisode: vi.fn(),
				onRecordSeries: vi.fn(),
				onCancelRule: vi.fn(),
				onToggleFavorite: vi.fn(),
			},
		});

		const searchInput = screen.getByPlaceholderText(/Search programs/i);
		await fireEvent.input(searchInput, { target: { value: 'Talk' } });

		// Immediately before debounce timer expires, search panel should not have appeared
		expect(screen.queryByText(/Celebrity guests/i)).not.toBeInTheDocument();

		// Advance timer past 150ms
		await vi.advanceTimersByTimeAsync(200);

		// Now the debounced query has updated and search panel shows the matching result synopsis
		expect(screen.getByText(/Celebrity guests and gossip/i)).toBeInTheDocument();
	});

	it('clearing the search immediately clears results', async () => {
		render(HDHomeRunGuideGrid, {
			props: {
				channels: [mockChannel],
				fullGuide: mockFullGuide,
				recordingRules: [],
				pendingRuleIds: new Set<string>(),
				favoriteChannels: new Set<string>(),
				savingFavorite: false,
				recordingLoading: null,
				officialDvrActive: false,
				onWatch: vi.fn(),
				onRecordEpisode: vi.fn(),
				onRecordSeries: vi.fn(),
				onCancelRule: vi.fn(),
				onToggleFavorite: vi.fn(),
			},
		});

		const searchInput = screen.getByPlaceholderText(/Search programs/i);
		await fireEvent.input(searchInput, { target: { value: 'Talk' } });
		await vi.advanceTimersByTimeAsync(200);
		expect(screen.getByText(/Celebrity guests and gossip/i)).toBeInTheDocument();

		// Clear search
		const clearBtn = screen.getAllByRole('button', { name: /Clear search/i })[0];
		await fireEvent.click(clearBtn);

		expect(screen.queryByText(/Celebrity guests and gossip/i)).not.toBeInTheDocument();
	});

	function gridProps(fullGuide: HDHomeRunFullGuideChannel[] | null) {
		return {
			channels: [mockChannel],
			fullGuide,
			recordingRules: [],
			pendingRuleIds: new Set<string>(),
			favoriteChannels: new Set<string>(),
			savingFavorite: false,
			recordingLoading: null,
			officialDvrActive: false,
			onWatch: vi.fn(),
			onRecordEpisode: vi.fn(),
			onRecordSeries: vi.fn(),
			onCancelRule: vi.fn(),
			onToggleFavorite: vi.fn(),
		};
	}

	function nowLinePx(container: HTMLElement): number {
		const style = container.querySelector('.channel-track .now-line')?.getAttribute('style') ?? '';
		return Number(/left:\s*([\d.]+)px/.exec(style)?.[1]);
	}

	it('opens on now while the guide is still loading', () => {
		const { container } = render(HDHomeRunGuideGrid, { props: gridProps(null) });

		const body = container.querySelector('.pane-body') as HTMLElement;
		expect(body.scrollLeft).toBeGreaterThan(0);
		expect(body.scrollLeft).toBeCloseTo(nowLinePx(container) - 60, 0);
	});

	it('stays on now when the guide arrives', async () => {
		const { container, rerender } = render(HDHomeRunGuideGrid, { props: gridProps(null) });
		const body = container.querySelector('.pane-body') as HTMLElement;
		const before = nowLinePx(container) - body.scrollLeft;

		await rerender(gridProps(mockFullGuide));

		expect(nowLinePx(container) - body.scrollLeft).toBeCloseTo(before, 0);
	});

	it('positions the now-line inside every channel row, not just the header', () => {
		const { container } = render(HDHomeRunGuideGrid, {
			props: {
				channels: [mockChannel],
				fullGuide: mockFullGuide,
				recordingRules: [],
				pendingRuleIds: new Set<string>(),
				favoriteChannels: new Set<string>(),
				savingFavorite: false,
				recordingLoading: null,
				officialDvrActive: false,
				onWatch: vi.fn(),
				onRecordEpisode: vi.fn(),
				onRecordSeries: vi.fn(),
				onCancelRule: vi.fn(),
				onToggleFavorite: vi.fn(),
			},
		});

		const rowNowLine = container.querySelector('.channel-track .now-line');
		expect(rowNowLine).not.toBeNull();
		expect(rowNowLine?.getAttribute('style')).toMatch(/left:\s*[\d.]+px/);
	});

	it('jump-to control lets the user pick a loaded day', async () => {
		// The guide window looks back 2 hours from "now", which rolls into the
		// previous calendar day whenever the real clock is within 2 hours after
		// midnight — splitting the ruler into two day segments and making
		// options[1] "yesterday" instead of "Today". Pin to noon so this test
		// doesn't depend on what time of day it happens to run.
		const noon = new Date();
		noon.setHours(12, 0, 0, 0);
		vi.setSystemTime(noon);

		render(HDHomeRunGuideGrid, {
			props: {
				channels: [mockChannel],
				fullGuide: mockFullGuide,
				recordingRules: [],
				pendingRuleIds: new Set<string>(),
				favoriteChannels: new Set<string>(),
				savingFavorite: false,
				recordingLoading: null,
				officialDvrActive: false,
				onWatch: vi.fn(),
				onRecordEpisode: vi.fn(),
				onRecordSeries: vi.fn(),
				onCancelRule: vi.fn(),
				onToggleFavorite: vi.fn(),
			},
		});

		const jumpSelect = screen.getByLabelText('Jump to') as HTMLSelectElement;
		expect(jumpSelect.options[1]?.textContent).toBe('Today');

		await fireEvent.change(jumpSelect, { target: { value: jumpSelect.options[1].value } });

		// Selecting a day is a one-shot action — the control resets to its
		// placeholder so it can fire again on the same option.
		expect(jumpSelect.value).toBe('');
	});

	it('cancelling a recording from the options dialog calls onCancelRule after a real pointerdown+click sequence', async () => {
		const onCancelRule = vi.fn();
		render(HDHomeRunGuideGrid, {
			props: {
				channels: [mockChannel],
				fullGuide: mockFullGuide,
				recordingRules: [{ RecordingRuleID: 'rule_1', Title: 'Daytime Talk', ChannelOnly: '4.1' } as never],
				pendingRuleIds: new Set<string>(),
				favoriteChannels: new Set<string>(),
				savingFavorite: false,
				recordingLoading: null,
				officialDvrActive: false,
				onWatch: vi.fn(),
				onRecordEpisode: vi.fn(),
				onRecordSeries: vi.fn(),
				onCancelRule,
				onToggleFavorite: vi.fn(),
			},
		});

		// "Daytime Talk" isn't live, so clicking the cell opens the recording
		// options dialog (rather than watching).
		await fireEvent.click(screen.getByText('Daytime Talk'));

		const cancelBtn = await screen.findByRole('button', { name: 'Cancel Recording' });
		await fireEvent.click(cancelBtn);

		const cancelModal = await screen.findByRole('alertdialog');
		const modalConfirmBtn = within(cancelModal).getByRole('button', { name: 'Cancel Recording' });

		// A real browser fires pointerdown before click for a single interaction.
		// The confirm button lives outside the options dialog's own root element,
		// so a naive "click outside closes the dialog" listener on window
		// pointerdown would unmount the dialog (and this button) before the click
		// ever reaches onCancelRule.
		await fireEvent.pointerDown(modalConfirmBtn);
		await fireEvent.click(modalConfirmBtn);

		expect(onCancelRule).toHaveBeenCalledWith('rule_1');
	});

	it('shows a fallback badge on a cell whose rule fell back from the official DVR to builtin', () => {
		render(HDHomeRunGuideGrid, {
			props: {
				channels: [mockChannel],
				fullGuide: mockFullGuide,
				recordingRules: [
					{
						RecordingRuleID: 'rule_1',
						Title: 'Daytime Talk',
						ChannelOnly: '4.1',
						provider: 'builtin',
						fallback_reason: 'guide_series_id_missing',
					} as never,
				],
				pendingRuleIds: new Set<string>(),
				favoriteChannels: new Set<string>(),
				savingFavorite: false,
				recordingLoading: null,
				officialDvrActive: false,
				onWatch: vi.fn(),
				onRecordEpisode: vi.fn(),
				onRecordSeries: vi.fn(),
				onCancelRule: vi.fn(),
				onToggleFavorite: vi.fn(),
			},
		});

		expect(screen.getByText('Built-in (Fallback)')).toBeInTheDocument();
	});

	it('does not show a fallback badge for a rule with no fallback_reason', () => {
		render(HDHomeRunGuideGrid, {
			props: {
				channels: [mockChannel],
				fullGuide: mockFullGuide,
				recordingRules: [
					{
						RecordingRuleID: 'rule_1',
						Title: 'Daytime Talk',
						ChannelOnly: '4.1',
						provider: 'hdhomerun',
					} as never,
				],
				pendingRuleIds: new Set<string>(),
				favoriteChannels: new Set<string>(),
				savingFavorite: false,
				recordingLoading: null,
				officialDvrActive: false,
				onWatch: vi.fn(),
				onRecordEpisode: vi.fn(),
				onRecordSeries: vi.fn(),
				onCancelRule: vi.fn(),
				onToggleFavorite: vi.fn(),
			},
		});

		expect(screen.queryByText('Built-in (Fallback)')).not.toBeInTheDocument();
	});

	it('shows a recording badge for an active capture with no backing rule', () => {
		render(HDHomeRunGuideGrid, {
			props: {
				channels: [mockChannel],
				fullGuide: mockFullGuide,
				recordingRules: [],
				activeRecordings: [
					{
						title: 'Morning News',
						channel_number: '4.1',
						channel_name: 'KDFW',
						start: mockChannel.now!.start,
						record_end: mockChannel.now!.end,
						status: 'recording',
					} as never,
				],
				pendingRuleIds: new Set<string>(),
				favoriteChannels: new Set<string>(),
				savingFavorite: false,
				recordingLoading: null,
				officialDvrActive: false,
				onWatch: vi.fn(),
				onRecordEpisode: vi.fn(),
				onRecordSeries: vi.fn(),
				onCancelRule: vi.fn(),
				onToggleFavorite: vi.fn(),
			},
		});

		expect(screen.getByText('● Recording')).toBeInTheDocument();
	});

	it('flags only the airing the capture started during, even when record_end is padded into the next slot', () => {
		// A live sports capture's record_end gets pushed forward by the
		// backend's overrun-extension logic (to avoid cutting off a close
		// game), well past the airing's own guide end time. The badge should
		// still only land on "Morning News" (where the capture began), not
		// bleed into "Daytime Talk" just because the padded record_end now
		// reaches into its guide slot too.
		render(HDHomeRunGuideGrid, {
			props: {
				channels: [mockChannel],
				fullGuide: mockFullGuide,
				recordingRules: [],
				activeRecordings: [
					{
						title: 'Morning News',
						channel_number: '4.1',
						channel_name: 'KDFW',
						start: mockChannel.now!.start,
						record_end: Math.floor(Date.now() / 1000) + 3300,
						status: 'recording',
					} as never,
				],
				pendingRuleIds: new Set<string>(),
				favoriteChannels: new Set<string>(),
				savingFavorite: false,
				recordingLoading: null,
				officialDvrActive: false,
				onWatch: vi.fn(),
				onRecordEpisode: vi.fn(),
				onRecordSeries: vi.fn(),
				onCancelRule: vi.fn(),
				onToggleFavorite: vi.fn(),
			},
		});

		expect(screen.getAllByText('● Recording')).toHaveLength(1);
	});

	it("records a team's games from the cell menu", async () => {
		const start = Math.floor(Date.now() / 1000) + 1500;
		const onRecordSeries = vi.fn();
		render(HDHomeRunGuideGrid, {
			props: {
				channels: [mockChannel],
				fullGuide: [
					{
						channel_number: '4.1',
						channel_name: 'KDFW',
						airings: [
							{
								title: 'NFL Football',
								episode_title: 'Chicago Bears at Detroit Lions',
								matchup_teams: ['Chicago Bears', 'Detroit Lions'],
								start,
								end: start + 10800,
							},
						],
					},
				],
				recordingRules: [],
				pendingRuleIds: new Set<string>(),
				favoriteChannels: new Set<string>(),
				savingFavorite: false,
				recordingLoading: null,
				officialDvrActive: false,
				onWatch: vi.fn(),
				onRecordEpisode: vi.fn(),
				onRecordSeries,
				onCancelRule: vi.fn(),
				onToggleFavorite: vi.fn(),
			},
		});

		await fireEvent.pointerDown(screen.getByText('NFL Football'), { button: 0 });
		await vi.advanceTimersByTimeAsync(600);
		await fireEvent.click(screen.getByRole('menuitem', { name: 'Record Detroit Lions…' }));
		await fireEvent.click(screen.getByRole('button', { name: 'Record Matching Games' }));

		expect(onRecordSeries).toHaveBeenCalledOnce();
		expect(onRecordSeries.mock.calls[0]).toContainEqual(
			expect.objectContaining({ keywordQuery: 'Detroit Lions', channel: null }),
		);
	});
});
