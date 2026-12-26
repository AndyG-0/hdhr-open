import { render, screen, fireEvent } from '@testing-library/svelte';
import { describe, expect, it, vi, beforeEach } from 'vitest';

// mpegts.js drives an MSE pipeline that jsdom has no implementation for, so
// the player itself is stubbed down to the one thing this component's error
// handling depends on: the ERROR event and its type argument.
// Shared across every player instance createPlayer() produces (not a fresh
// object per call) so auto-quality tests can mutate `.speed` from the test
// and have it show up via mpegts-player.ts's getStatisticsInfo() regardless
// of which instance is currently attached (teardownPlayer()/createPlayerAt()
// swaps the instance on every tier reload).
const { createPlayer, listeners, statisticsInfo } = vi.hoisted(() => {
	const listeners = new Map<string, (...args: unknown[]) => void>();
	const statisticsInfo: { speed?: number } = {};
	return {
		listeners,
		statisticsInfo,
		createPlayer: vi.fn(() => ({
			on: (event: string, handler: (...args: unknown[]) => void) => listeners.set(event, handler),
			attachMediaElement: vi.fn(),
			load: vi.fn(),
			play: vi.fn(),
			pause: vi.fn(),
			unload: vi.fn(),
			detachMediaElement: vi.fn(),
			destroy: vi.fn(),
			statisticsInfo,
		})),
	};
});
vi.mock('mpegts.js', () => ({
	default: {
		createPlayer,
		Events: { ERROR: 'error' },
		ErrorTypes: { NETWORK_ERROR: 'NetworkError', MEDIA_ERROR: 'MediaError' },
	},
}));

const {
	hdhomerunRecordingStreamUrl,
	hdhomerunRecordingDetail,
	hdhomerunRecordingCaptionsUrl,
	hdhomerunRecordingThumbnailVttUrl,
	hdhomerunRecordingThumbnailSpriteUrl,
	addHDHomeRunRecordingRule,
	deleteHDHomeRunRecordingRule,
	createChannelHlsSessionForCast,
	createRecordingHlsSessionForCast,
	stopHlsSession,
	getRecordingTrim,
	restoreRecordingOriginal,
} = vi.hoisted(() => ({
	hdhomerunRecordingStreamUrl: vi.fn(
		(playUrl: string, options?: { start?: number; audioIndex?: number; recordingId?: string | null }) =>
			`https://example.com/recording-stream?url=${playUrl}&start=${options?.start ?? ''}&audio=${options?.audioIndex ?? ''}`,
	),
	hdhomerunRecordingDetail: vi.fn(),
	hdhomerunRecordingCaptionsUrl: vi.fn(
		(opts: { recordingId: string; track?: 1 | 2 }) =>
			`https://example.com/captions/${opts.recordingId}.vtt${opts.track && opts.track !== 1 ? `?track=${opts.track}` : ''}`,
	),
	hdhomerunRecordingThumbnailVttUrl: vi.fn(
		(opts: { recordingId: string }) => `https://example.com/thumbs/${opts.recordingId}.vtt`,
	),
	hdhomerunRecordingThumbnailSpriteUrl: vi.fn(
		(opts: { recordingId: string }) => `https://example.com/thumbs/${opts.recordingId}.jpg`,
	),
	addHDHomeRunRecordingRule: vi.fn(),
	deleteHDHomeRunRecordingRule: vi.fn(),
	createChannelHlsSessionForCast: vi.fn(async (channelNumber: string) => ({
		session_id: `sess-${channelNumber}`,
		playlist_url: `https://example.com/api/hls/sess-${channelNumber}/tok/playlist.m3u8`,
	})),
	createRecordingHlsSessionForCast: vi.fn(async () => ({
		session_id: 'sess-rec1',
		playlist_url: 'https://example.com/api/hls/sess-rec1/tok/playlist.m3u8',
	})),
	stopHlsSession: vi.fn(),
	getRecordingTrim: vi.fn(),
	restoreRecordingOriginal: vi.fn(),
}));
vi.mock('#lib/api.ts', () => ({
	api: {
		hdhomerunRecordingStreamUrl,
		hdhomerunRecordingDetail,
		hdhomerunRecordingCaptionsUrl,
		hdhomerunRecordingThumbnailVttUrl,
		hdhomerunRecordingThumbnailSpriteUrl,
		addHDHomeRunRecordingRule,
		deleteHDHomeRunRecordingRule,
		createChannelHlsSessionForCast,
		createRecordingHlsSessionForCast,
		stopHlsSession,
		getRecordingTrim,
		restoreRecordingOriginal,
	},
}));

// jsdom doesn't implement HTMLMediaElement.addTextTrack or VTTCue, so the
// component's caption-track management is faked out here the same way
// mpegts.js is above.
class FakeVTTCue {
	constructor(
		public startTime: number,
		public endTime: number,
		public text: string,
	) {}
}
(globalThis as unknown as { VTTCue: typeof FakeVTTCue }).VTTCue = FakeVTTCue;

function makeFakeTextTrack() {
	return {
		mode: 'hidden',
		cues: [] as FakeVTTCue[],
		addCue(cue: FakeVTTCue) {
			this.cues.push(cue);
		},
		removeCue(cue: FakeVTTCue) {
			this.cues = this.cues.filter((c) => c !== cue);
		},
	};
}
let fakeTextTrack = makeFakeTextTrack();
(HTMLMediaElement.prototype as unknown as { addTextTrack: () => typeof fakeTextTrack }).addTextTrack = () =>
	fakeTextTrack;

import HDHomeRunPlayer from './HDHomeRunPlayer.svelte';
import { setActiveCastSessionId } from '#lib/cast/cast-loader.ts';
import { setAutoSkipCommercials } from '#lib/stores/playback.ts';

const props = { src: 'https://example.com/stream/4.1', title: '4.1 KDFW', onClose: () => {} };

const seekableProps = {
	src: 'https://example.com/stream/4.1',
	title: 'Finished Show',
	onClose: () => {},
	playUrl: '/recorded/rec1',
	recordingId: 'rec1',
	startTimestamp: 1000,
	recordEndTimestamp: 2000,
	seekable: true,
};

async function raiseError(errorType: string) {
	// Let the component's dynamic import('mpegts.js') resolve and register.
	await vi.waitFor(() => expect(listeners.has('error')).toBe(true));
	listeners.get('error')!(errorType);
}

// sampleThroughput() in the component converts mpegts.js's KB/s loader stat
// to Mbps via `(speedKBs * 8) / 1000` - this is the inverse, so tests can
// drive it in the same Mbps units TIER_TARGET_MBPS is expressed in.
function setMeasuredSpeedMbps(mbps: number) {
	statisticsInfo.speed = (mbps * 1000) / 8;
}

// jsdom doesn't implement HTMLMediaElement.buffered, so the component's
// buffer-drain gate (getBufferedAheadSeconds/isBufferDraining) is driven here
// the same way mpegts.js's speed stat is above: a mutable ref the test can
// update between ticks, surfaced as a single TimeRange starting at 0
// (currentTime stays 0 in these tests unless a test sets it itself).
function mockBufferedAheadSeconds(video: HTMLVideoElement, secondsRef: { current: number }) {
	Object.defineProperty(video, 'buffered', {
		configurable: true,
		get: () =>
			({
				length: 1,
				start: () => 0,
				end: () => secondsRef.current,
			}) as unknown as TimeRanges,
	});
}

describe('HDHomeRunPlayer', () => {
	beforeEach(() => {
		vi.clearAllMocks();
		listeners.clear();
		vi.unstubAllGlobals();
		setActiveCastSessionId(null);
		setAutoSkipCommercials(false);
		fakeTextTrack = makeFakeTextTrack();
		delete statisticsInfo.speed;
		// Resume positions saved by one test's pause/unmount would otherwise
		// make the next test's recording start mid-stream.
		localStorage.removeItem('hdhr_resume_positions');
	});

	it('shows a clear error for a DRM channel without a descriptor instead of trying mpegts.js', async () => {
		render(HDHomeRunPlayer, {
			props: {
				...props,
				channel: {
					channel_number: '7.1',
					name: 'DRM-OTA',
					is_hd: true,
					is_drm: true,
					stream_url: 'http://hdhr.local:5004/auto/v7.1',
					playback_url: null,
					now: null,
					next: null,
				},
			},
		});

		expect(await screen.findByText('Cannot play this DRM-protected channel')).toBeInTheDocument();
		expect(createPlayer).not.toHaveBeenCalled();
	});

	it("shows the backend's failure detail on a network error", async () => {
		// mpegts.js discards the response body, so the component re-requests
		// the stream to read the 502's detail — the only place the real
		// ffmpeg failure is reported.
		const fetchMock = vi.fn().mockResolvedValue({
			ok: false,
			json: async () => ({ detail: 'ffmpeg exited with code 1: No VA display found for device' }),
		});
		vi.stubGlobal('fetch', fetchMock);

		render(HDHomeRunPlayer, { props });
		await raiseError('NetworkError');

		expect(await screen.findByText(/No VA display found for device/)).toBeInTheDocument();
		expect(fetchMock).toHaveBeenCalledWith(props.src, { credentials: 'include' });
	});

	it('falls back to the generic hint when the retry succeeds', async () => {
		vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, body: { cancel: vi.fn() } }));

		render(HDHomeRunPlayer, { props });
		await raiseError('NetworkError');

		expect(await screen.findByText(/Playback failed/)).toBeInTheDocument();
		expect(screen.queryByText(/ffmpeg/)).not.toBeInTheDocument();
	});

	it('does not re-request the stream for a non-network error', async () => {
		const fetchMock = vi.fn();
		vi.stubGlobal('fetch', fetchMock);

		render(HDHomeRunPlayer, { props });
		await raiseError('MediaError');

		expect(await screen.findByText(/Playback failed/)).toBeInTheDocument();
		expect(fetchMock).not.toHaveBeenCalled();
	});

	it('builds the stream URL from the start of a completed seekable recording', async () => {
		hdhomerunRecordingDetail.mockResolvedValue({
			is_in_progress: false,
			duration_seconds: 120,
			video: null,
			audio: [],
			has_captions: false,
			transcode: { transcoding: true, preset: 'software', preset_label: 'Software (libx264)', hardware: false },
		});
		vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false }));

		render(HDHomeRunPlayer, { props: seekableProps });

		await vi.waitFor(() =>
			expect(hdhomerunRecordingStreamUrl).toHaveBeenCalledWith('/recorded/rec1', {
				start: 0,
				audioIndex: undefined,
				recordingId: 'rec1',
				provider: null,
			}),
		);
		expect(createPlayer).toHaveBeenCalledWith(
			expect.objectContaining({
				url: 'https://example.com/recording-stream?url=/recorded/rec1&start=0&audio=',
			}),
			expect.anything(),
		);
		expect(screen.getByRole('slider')).toBeInTheDocument();
	});

	it('resumes a completed recording at its saved position and offers Start from Beginning', async () => {
		localStorage.setItem(
			'hdhr_resume_positions',
			JSON.stringify({ rec1: { position: 600, duration: 1800, updatedAt: 1 } }),
		);
		hdhomerunRecordingDetail.mockResolvedValue({
			is_in_progress: false,
			duration_seconds: 1800,
			video: null,
			audio: [],
			has_captions: false,
			transcode: null,
		});
		vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false }));

		render(HDHomeRunPlayer, { props: seekableProps });

		await vi.waitFor(() =>
			expect(createPlayer).toHaveBeenCalledWith(
				expect.objectContaining({
					url: 'https://example.com/recording-stream?url=/recorded/rec1&start=600&audio=',
				}),
				expect.anything(),
			),
		);
		expect(await screen.findByText(/Start from Beginning/)).toBeInTheDocument();
		expect(screen.getByText('Resumed at 10:00')).toBeInTheDocument();
	});

	describe('trim', () => {
		const IDLE = {
			state: 'idle',
			progress: null,
			error: null,
			has_original: false,
			original_size_bytes: null,
			file_size_bytes: 1,
			duration_seconds: 1800,
			suggested_end_seconds: null,
		};

		beforeEach(() => {
			hdhomerunRecordingDetail.mockResolvedValue({
				is_in_progress: false,
				duration_seconds: 1800,
				video: null,
				audio: [],
				has_captions: false,
				transcode: null,
			});
			vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false }));
			getRecordingTrim.mockResolvedValue(IDLE);
		});

		async function openMenu() {
			await vi.waitFor(() => expect(createPlayer).toHaveBeenCalled());
			await fireEvent.click(screen.getByRole('button', { name: /Settings/i }));
		}

		it.each([
			['official recordings', { provider: 'hdhomerun' as const }, false],
			['recordings still being made', { provider: 'builtin' as const }, true],
		])('is not offered for %s', async (_name, extra, inProgress) => {
			const detail = await hdhomerunRecordingDetail();
			hdhomerunRecordingDetail.mockResolvedValue({ ...detail, is_in_progress: inProgress });
			render(HDHomeRunPlayer, { props: { ...seekableProps, ...extra } });
			await openMenu();
			expect(screen.queryByRole('button', { name: 'Trim…' })).not.toBeInTheDocument();
		});

		it('closes on Escape without closing the player', async () => {
			const onClose = vi.fn();
			render(HDHomeRunPlayer, { props: { ...seekableProps, provider: 'builtin', onClose } });
			await openMenu();
			await fireEvent.click(screen.getByRole('button', { name: 'Trim…' }));
			await screen.findByRole('button', { name: 'Start here' });
			await fireEvent.keyDown(window, { key: 'Escape' });
			expect(screen.queryByRole('group', { name: 'Trim recording' })).not.toBeInTheDocument();
			expect(onClose).not.toHaveBeenCalled();
		});

		it('keeps the controls up, and leaves Space to its buttons', async () => {
			render(HDHomeRunPlayer, { props: { ...seekableProps, provider: 'builtin' } });
			await openMenu();
			await fireEvent.click(screen.getByRole('button', { name: 'Trim…' }));
			const button = await screen.findByRole('button', { name: 'Start here' });
			expect(await fireEvent.keyDown(button, { key: ' ' })).toBe(true);

			vi.useFakeTimers();
			await fireEvent.mouseMove(screen.getByRole('dialog'));
			await vi.advanceTimersByTimeAsync(5000);
			vi.useRealTimers();
			expect(document.querySelector('.footer-wrap')).toHaveClass('visible');
		});

		it('loads the replaced recording from its start, and forgets where the old one was', async () => {
			localStorage.setItem(
				'hdhr_resume_positions',
				JSON.stringify({ rec1: { position: 600, duration: 1800, updatedAt: 1 } }),
			);
			getRecordingTrim.mockResolvedValue({ ...IDLE, has_original: true, original_size_bytes: 2 });
			restoreRecordingOriginal.mockResolvedValue(IDLE);
			render(HDHomeRunPlayer, { props: { ...seekableProps, provider: 'builtin' } });
			await openMenu();
			await fireEvent.click(screen.getByRole('button', { name: 'Trim…' }));
			await fireEvent.click(await screen.findByRole('button', { name: 'Restore original' }));

			await vi.waitFor(() => expect(createPlayer).toHaveBeenCalledTimes(2));
			expect(createPlayer).toHaveBeenLastCalledWith(
				expect.objectContaining({ url: expect.stringContaining('start=0') }),
				expect.anything(),
			);
			expect(JSON.parse(localStorage.getItem('hdhr_resume_positions')!)).toEqual({});
		});

		it('drops the captions of the recording that was replaced', async () => {
			getRecordingTrim.mockResolvedValue({ ...IDLE, has_original: true, original_size_bytes: 2 });
			restoreRecordingOriginal.mockResolvedValue(IDLE);
			const vtt = 'WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nOld line\n';
			vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, text: async () => vtt }));
			render(HDHomeRunPlayer, { props: { ...seekableProps, provider: 'builtin' } });
			await openMenu();
			await vi.waitFor(() => expect(fakeTextTrack.cues).toHaveLength(1));
			vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false }));
			await fireEvent.click(screen.getByRole('button', { name: 'Trim…' }));
			await fireEvent.click(await screen.findByRole('button', { name: 'Restore original' }));
			await vi.waitFor(() => expect(createPlayer).toHaveBeenCalledTimes(2));
			expect(fakeTextTrack.cues).toHaveLength(0);
		});
	});

	it('does not resume an in-progress recording', async () => {
		localStorage.setItem(
			'hdhr_resume_positions',
			JSON.stringify({ rec1: { position: 600, duration: 1800, updatedAt: 1 } }),
		);
		hdhomerunRecordingDetail.mockResolvedValue({
			is_in_progress: true,
			duration_seconds: 1800,
			video: null,
			audio: [],
			has_captions: false,
			transcode: null,
		});
		vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false }));

		render(HDHomeRunPlayer, { props: seekableProps });

		await vi.waitFor(() => expect(createPlayer).toHaveBeenCalledTimes(1));
		expect(createPlayer).not.toHaveBeenCalledWith(
			expect.objectContaining({ url: expect.stringContaining('start=600') }),
			expect.anything(),
		);
	});

	it('parses the thumbnail VTT manifest and renders a hover preview at the scrubbed position', async () => {
		hdhomerunRecordingDetail.mockResolvedValue({
			is_in_progress: false,
			duration_seconds: 120,
			video: null,
			audio: [],
			has_captions: false,
			transcode: { transcoding: true, preset: 'software', preset_label: 'Software (libx264)', hardware: false },
		});
		const vtt = ['WEBVTT', '', '00:00:10.000 --> 00:00:20.000', 'rec1.jpg#xywh=0,0,160,90', ''].join('\n');
		vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, text: async () => vtt }));
		vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({
			left: 0,
			right: 200,
			top: 0,
			bottom: 20,
			width: 200,
			height: 20,
			x: 0,
			y: 0,
			toJSON: () => {},
		});

		render(HDHomeRunPlayer, { props: seekableProps });

		const scrubBar = await screen.findByRole('slider');
		await vi.waitFor(() => expect(hdhomerunRecordingThumbnailSpriteUrl).toHaveBeenCalled());
		await fireEvent.mouseMove(scrubBar, { clientX: 20 });

		expect(await screen.findByText('0:10')).toBeInTheDocument();
		expect(hdhomerunRecordingThumbnailSpriteUrl).toHaveBeenCalledWith({
			url: '/recorded/rec1',
			recordingId: 'rec1',
			recordEnd: 2000,
		});
	});

	it('re-times caption cues to the new playback origin after a seek', async () => {
		// The captions VTT is generated once for the whole recording, so its
		// cue at absolute 00:05:00 stays at absolute 00:05:00 regardless of
		// where playback starts - but each seek resets the video element's
		// own currentTime to 0, so the cue must be re-added shifted by
		// -baseOffsetSeconds every time the playback origin moves, or it
		// drifts out of sync with what's on screen.
		hdhomerunRecordingDetail.mockResolvedValue({
			is_in_progress: false,
			duration_seconds: 1200,
			video: null,
			audio: [],
			has_captions: true,
			transcode: { transcoding: true, preset: 'software', preset_label: 'Software (libx264)', hardware: false },
		});
		const vtt = ['WEBVTT', '', '00:05:00.000 --> 00:05:02.000', 'Hello there', ''].join('\n');
		vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, text: async () => vtt, json: async () => ({}) }));
		vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({
			left: 0,
			right: 1200,
			top: 0,
			bottom: 20,
			width: 1200,
			height: 20,
			x: 0,
			y: 0,
			toJSON: () => {},
		});

		render(HDHomeRunPlayer, { props: seekableProps });
		const scrubBar = await screen.findByRole('slider');

		await vi.waitFor(() => expect(fakeTextTrack.cues).toHaveLength(1));
		expect(fakeTextTrack.cues[0].startTime).toBeCloseTo(300);
		expect(fakeTextTrack.cues[0].endTime).toBeCloseTo(302);

		// Seek to 100s - now before the cue's absolute start, so it should
		// re-appear shifted by -100s instead of staying at its original time.
		await fireEvent.click(scrubBar, { clientX: 100 });

		await vi.waitFor(() => expect(fakeTextTrack.cues).toHaveLength(1));
		expect(fakeTextTrack.cues[0].startTime).toBeCloseTo(200);
		expect(fakeTextTrack.cues[0].endTime).toBeCloseTo(202);
	});

	it('strips ffmpeg\'s literal "\\h" CEA-608 space escape from caption text', async () => {
		hdhomerunRecordingDetail.mockResolvedValue({
			is_in_progress: false,
			duration_seconds: 1200,
			video: null,
			audio: [],
			has_captions: true,
			transcode: { transcoding: true, preset: 'software', preset_label: 'Software (libx264)', hardware: false },
		});
		const vtt = ['WEBVTT', '', '00:00:01.000 --> 00:00:02.000', '\\h\\h\\h\\h- Hello\\hthere', ''].join('\n');
		vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, text: async () => vtt, json: async () => ({}) }));

		render(HDHomeRunPlayer, { props: seekableProps });

		await vi.waitFor(() => expect(fakeTextTrack.cues).toHaveLength(1));
		expect(fakeTextTrack.cues[0].text).toBe('    - Hello there');
	});

	it('parses MM:SS.mmm format and handles cue settings', async () => {
		hdhomerunRecordingDetail.mockResolvedValue({
			is_in_progress: false,
			duration_seconds: 1200,
			video: null,
			audio: [],
			has_captions: true,
			transcode: { transcoding: true, preset: 'software', preset_label: 'Software (libx264)', hardware: false },
		});
		const vtt = [
			'WEBVTT',
			'',
			'00:05.000 --> 00:07.500 position:50% line:90% align:center',
			'Subtitles with settings',
			'',
		].join('\n');
		vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, text: async () => vtt, json: async () => ({}) }));

		render(HDHomeRunPlayer, { props: seekableProps });

		await vi.waitFor(() => expect(fakeTextTrack.cues).toHaveLength(1));
		expect(fakeTextTrack.cues[0].startTime).toBeCloseTo(5);
		expect(fakeTextTrack.cues[0].endTime).toBeCloseTo(7.5);
		expect(fakeTextTrack.cues[0].text).toBe('Subtitles with settings');
	});

	it('toggles captions on/off via button and keyboard shortcut c', async () => {
		hdhomerunRecordingDetail.mockResolvedValue({
			is_in_progress: false,
			duration_seconds: 1200,
			video: null,
			audio: [],
			has_captions: true,
			transcode: { transcoding: true, preset: 'software', preset_label: 'Software (libx264)', hardware: false },
		});
		const vtt = ['WEBVTT', '', '00:01.000 --> 00:03.000', 'Test', ''].join('\n');
		vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, text: async () => vtt, json: async () => ({}) }));

		render(HDHomeRunPlayer, { props: seekableProps });

		const ccButton = await screen.findByRole('button', { name: 'Subtitles / Closed Captions' });
		expect(ccButton.className).not.toMatch(/active/);

		// Click CC button to toggle on
		await fireEvent.click(ccButton);
		expect(ccButton.className).toMatch(/active/);
		// The native TextTrack must stay hidden - the .caption-overlay is the
		// only caption UI, since showing both double-renders every line.
		expect(fakeTextTrack.mode).toBe('hidden');

		// Press 'c' keyboard shortcut to toggle off
		await fireEvent.keyDown(window, { key: 'c' });
		expect(ccButton.className).not.toMatch(/active/);
		expect(fakeTextTrack.mode).toBe('hidden');
	});

	it('does not render a caption-track picker for a finished recording (secondary_captions is null)', async () => {
		hdhomerunRecordingDetail.mockResolvedValue({
			is_in_progress: false,
			duration_seconds: 1200,
			video: null,
			audio: [],
			has_captions: true,
			secondary_captions: null,
			transcode: { transcoding: true, preset: 'software', preset_label: 'Software (libx264)', hardware: false },
		});
		vi.stubGlobal(
			'fetch',
			vi.fn().mockResolvedValue({ ok: true, text: async () => 'WEBVTT\n\n', json: async () => ({}) }),
		);

		render(HDHomeRunPlayer, { props: seekableProps });

		await screen.findByRole('button', { name: 'Subtitles / Closed Captions' });
		expect(screen.queryByRole('button', { name: 'CC Track' })).not.toBeInTheDocument();
	});

	it('lets the user switch to caption Track 2 on a live recording, resetting cues to the new track', async () => {
		hdhomerunRecordingDetail.mockResolvedValue({
			is_in_progress: true,
			duration_seconds: 30,
			video: null,
			audio: [],
			has_captions: true,
			secondary_captions: 'available',
			transcode: { transcoding: true, preset: 'software', preset_label: 'Software (libx264)', hardware: false },
		});
		const vttTrack1 = ['WEBVTT', '', '00:00:01.000 --> 00:00:03.000', 'Track 1 line', ''].join('\n');
		const vttTrack2 = ['WEBVTT', '', '00:00:01.000 --> 00:00:03.000', 'Track 2 line', ''].join('\n');
		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce({ ok: true, text: async () => vttTrack1 })
			.mockResolvedValueOnce({ ok: true, text: async () => vttTrack2 });
		vi.stubGlobal('fetch', fetchMock);

		render(HDHomeRunPlayer, { props: seekableProps });

		await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
		expect(fetchMock.mock.calls[0][0]).not.toMatch(/track=/);

		const trackMenuBtn = await screen.findByRole('button', { name: 'CC Track' });
		await fireEvent.click(trackMenuBtn);
		const track2Btn = screen.getByRole('button', { name: /Track 2/ });
		expect(track2Btn).not.toBeDisabled();
		await fireEvent.click(track2Btn);

		await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
		expect(fetchMock.mock.calls[1][0]).toMatch(/track=2/);

		// Enable the overlay and confirm only the new track's cue is showing.
		// currentTime stays well inside LIVE_CAPTION_MIN_DISPLAY_SECONDS (1.5s -
		// the guaranteed floor regardless of cue text length) so the stretched
		// "Track 2 line" cue is still in its display window.
		const ccButton = screen.getByRole('button', { name: 'Subtitles / Closed Captions' });
		await fireEvent.click(ccButton);
		const video = document.querySelector('video')!;
		Object.defineProperty(video, 'currentTime', { value: 0.2, configurable: true });
		await fireEvent(video, new Event('timeupdate'));

		expect(await screen.findByText('Track 2 line')).toBeInTheDocument();
		expect(screen.queryByText('Track 1 line')).not.toBeInTheDocument();
	});

	it('disables Track 2 in the picker when secondary_captions is unavailable', async () => {
		hdhomerunRecordingDetail.mockResolvedValue({
			is_in_progress: true,
			duration_seconds: 30,
			video: null,
			audio: [],
			has_captions: true,
			secondary_captions: 'unavailable',
			transcode: { transcoding: true, preset: 'software', preset_label: 'Software (libx264)', hardware: false },
		});
		const fetchMock = vi.fn().mockResolvedValue({ ok: true, text: async () => 'WEBVTT\n\n' });
		vi.stubGlobal('fetch', fetchMock);

		render(HDHomeRunPlayer, { props: seekableProps });

		const trackMenuBtn = await screen.findByRole('button', { name: 'CC Track' });
		await fireEvent.click(trackMenuBtn);
		const track2Btn = screen.getByRole('button', { name: /Track 2/ });
		expect(track2Btn).toBeDisabled();

		const callsBeforeClick = fetchMock.mock.calls.length;
		await fireEvent.click(track2Btn);
		// Disabled button click is a no-op - no extra fetch for a track switch.
		expect(fetchMock.mock.calls.length).toBe(callsBeforeClick);
	});

	it('renders active caption text in the on-screen overlay when captions are enabled', async () => {
		hdhomerunRecordingDetail.mockResolvedValue({
			is_in_progress: false,
			duration_seconds: 1200,
			video: null,
			audio: [],
			has_captions: true,
			transcode: { transcoding: true, preset: 'software', preset_label: 'Software (libx264)', hardware: false },
		});
		const vtt = [
			'WEBVTT',
			'',
			'00:00:00.000 --> 00:00:05.000',
			'<c.yellow>Welcome to the show</c>',
			'Enjoy the broadcast',
			'',
		].join('\n');
		vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, text: async () => vtt, json: async () => ({}) }));

		render(HDHomeRunPlayer, { props: seekableProps });

		const ccButton = await screen.findByRole('button', { name: 'Subtitles / Closed Captions' });
		// Initially off
		expect(screen.queryByText('Welcome to the show')).not.toBeInTheDocument();

		// Toggle captions on
		await fireEvent.click(ccButton);

		expect(await screen.findByText('Welcome to the show')).toBeInTheDocument();
		expect(screen.getByText('Enjoy the broadcast')).toBeInTheDocument();
		const overlay = document.querySelector('.caption-overlay');
		expect(overlay).toBeInTheDocument();
		expect(overlay).toHaveAttribute('aria-live', 'polite');

		// Advance video currentTime past cue end
		const video = document.querySelector('video')!;
		Object.defineProperty(video, 'currentTime', { value: 6, configurable: true });
		await fireEvent(video, new Event('timeupdate'));

		expect(screen.queryByText('Welcome to the show')).not.toBeInTheDocument();
	});

	it('eagerly discovers and loads captions for completed recordings even if detail has_captions was false', async () => {
		hdhomerunRecordingDetail.mockResolvedValue({
			is_in_progress: false,
			duration_seconds: 1200,
			video: null,
			audio: [],
			has_captions: false,
			transcode: { transcoding: true, preset: 'software', preset_label: 'Software (libx264)', hardware: false },
		});
		const vtt = ['WEBVTT', '', '00:00:00.000 --> 00:00:05.000', 'Discovered Captions', ''].join('\n');
		vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, text: async () => vtt, json: async () => ({}) }));

		render(HDHomeRunPlayer, { props: seekableProps });

		// The CC button should appear once the 200 VTT is parsed
		const ccButton = await screen.findByRole('button', { name: 'Subtitles / Closed Captions' });
		expect(ccButton).toBeInTheDocument();

		await fireEvent.click(ccButton);
		expect(await screen.findByText('Discovered Captions')).toBeInTheDocument();
	});

	it('updates on-screen caption overlay when seeking through a recording', async () => {
		hdhomerunRecordingDetail.mockResolvedValue({
			is_in_progress: false,
			duration_seconds: 1200,
			video: null,
			audio: [],
			has_captions: true,
			transcode: { transcoding: true, preset: 'software', preset_label: 'Software (libx264)', hardware: false },
		});
		const vtt = [
			'WEBVTT',
			'',
			'00:01:00.000 --> 00:01:05.000',
			'Scene at 1 minute',
			'',
			'00:05:00.000 --> 00:05:05.000',
			'Scene at 5 minutes',
			'',
		].join('\n');
		vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, text: async () => vtt, json: async () => ({}) }));
		vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({
			left: 0,
			right: 1200,
			top: 0,
			bottom: 20,
			width: 1200,
			height: 20,
			x: 0,
			y: 0,
			toJSON: () => {},
		});

		render(HDHomeRunPlayer, { props: seekableProps });

		const ccButton = await screen.findByRole('button', { name: 'Subtitles / Closed Captions' });
		await fireEvent.click(ccButton);

		// Seek to 60s (1 minute)
		const scrubBar = await screen.findByRole('slider');
		await fireEvent.click(scrubBar, { clientX: 60 });

		expect(await screen.findByText('Scene at 1 minute')).toBeInTheDocument();
		expect(screen.queryByText('Scene at 5 minutes')).not.toBeInTheDocument();

		// Seek to 300s (5 minutes)
		await fireEvent.click(scrubBar, { clientX: 300 });

		expect(await screen.findByText('Scene at 5 minutes')).toBeInTheDocument();
		expect(screen.queryByText('Scene at 1 minute')).not.toBeInTheDocument();
	});

	it('renders stretched live captions in the on-screen overlay', async () => {
		vi.useFakeTimers({ shouldAdvanceTime: true });
		hdhomerunRecordingDetail.mockResolvedValue({
			is_in_progress: true,
			duration_seconds: 30,
			video: null,
			audio: [],
			has_captions: true,
			transcode: { transcoding: true, preset: 'software', preset_label: 'Software (libx264)', hardware: false },
		});
		const vttEmpty = 'WEBVTT\n\n';
		const vttLive = ['WEBVTT', '', '00:00:31.000 --> 00:00:32.000', 'Live Breaking News', ''].join('\n');
		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce({ ok: true, text: async () => vttEmpty })
			.mockResolvedValueOnce({ ok: true, text: async () => vttLive });
		vi.stubGlobal('fetch', fetchMock);

		render(HDHomeRunPlayer, { props: seekableProps });

		const ccButton = await screen.findByRole('button', { name: 'Subtitles / Closed Captions' });
		await fireEvent.click(ccButton);

		const video = document.querySelector('video')!;
		Object.defineProperty(video, 'currentTime', { value: 5, configurable: true });
		Object.defineProperty(video, 'paused', { value: false, configurable: true });
		await fireEvent(video, new Event('timeupdate'));

		await vi.advanceTimersByTimeAsync(2_000);

		// Stretched cue starts at nowAbsolute = 30 + 5 = 35s, with currentTime = 5s (pos = 35s)
		expect(await screen.findByText('Live Breaking News')).toBeInTheDocument();

		vi.useRealTimers();
	});

	it('eagerly loads live captions while in progress, then appends only new cues on the next poll', async () => {
		vi.useFakeTimers({ shouldAdvanceTime: true });
		hdhomerunRecordingDetail.mockResolvedValue({
			is_in_progress: true,
			duration_seconds: 30,
			video: null,
			audio: [],
			has_captions: true,
			transcode: { transcoding: true, preset: 'software', preset_label: 'Software (libx264)', hardware: false },
		});
		const vttV1 = ['WEBVTT', '', '00:00:31.000 --> 00:00:32.000', 'First', ''].join('\n');
		const vttV2 = [vttV1, '00:00:33.000 --> 00:00:34.000', 'Second', ''].join('\n');
		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce({ ok: true, text: async () => vttV1 })
			.mockResolvedValueOnce({ ok: true, text: async () => vttV2 });
		vi.stubGlobal('fetch', fetchMock);

		render(HDHomeRunPlayer, { props: seekableProps });

		await vi.waitFor(() => expect(fakeTextTrack.cues).toHaveLength(1));
		expect(fakeTextTrack.cues[0].text).toBe('First');

		// Live captions poll on their own faster interval, decoupled from the
		// heavier 5s detail poll, so they don't add avoidable extra latency
		// on top of whatever's already sitting in the backend's sidecar file.
		await vi.advanceTimersByTimeAsync(2_000);

		await vi.waitFor(() => expect(fakeTextTrack.cues).toHaveLength(2));
		expect(fakeTextTrack.cues[1].text).toBe('Second');

		vi.useRealTimers();
	});

	it('stretches a live cue that arrives already past its natural end so it can still render', async () => {
		vi.useFakeTimers({ shouldAdvanceTime: true });
		hdhomerunRecordingDetail.mockResolvedValue({
			is_in_progress: true,
			duration_seconds: 30,
			video: null,
			audio: [],
			has_captions: true,
			transcode: { transcoding: true, preset: 'software', preset_label: 'Software (libx264)', hardware: false },
		});
		const vttEmpty = 'WEBVTT\n\n';
		// Absolute 31-32s -> local 1-2s once baseOffsetSeconds (30) is applied,
		// well behind the currentTime we set below by the time it's fetched.
		const vttStale = ['WEBVTT', '', '00:00:31.000 --> 00:00:32.000', 'Stale', ''].join('\n');
		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce({ ok: true, text: async () => vttEmpty })
			.mockResolvedValueOnce({ ok: true, text: async () => vttStale });
		vi.stubGlobal('fetch', fetchMock);

		render(HDHomeRunPlayer, { props: seekableProps });

		await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
		expect(fakeTextTrack.cues).toHaveLength(0);

		const video = document.querySelector('video')!;
		Object.defineProperty(video, 'currentTime', { value: 10, configurable: true });
		Object.defineProperty(video, 'paused', { value: false, configurable: true });
		await fireEvent(video, new Event('timeupdate'));

		await vi.advanceTimersByTimeAsync(2_000);

		await vi.waitFor(() => expect(fakeTextTrack.cues).toHaveLength(1));
		// The cue's natural window (1-2s) is already behind currentTime (10s) by
		// the time it arrives, so instead of silently never activating it gets
		// rescheduled to start now and held for at least
		// LIVE_CAPTION_MIN_DISPLAY_SECONDS (1.5s - 'Stale' is too short to reach
		// that floor at LIVE_CAPTION_CPS on its own).
		expect(fakeTextTrack.cues[0].startTime).toBeCloseTo(10);
		expect(fakeTextTrack.cues[0].endTime).toBeCloseTo(10 + 1.5);

		vi.useRealTimers();
	});

	it('staggers several already-stale cues delivered in the same poll instead of stacking them', async () => {
		vi.useFakeTimers({ shouldAdvanceTime: true });
		hdhomerunRecordingDetail.mockResolvedValue({
			is_in_progress: true,
			duration_seconds: 30,
			video: null,
			audio: [],
			has_captions: true,
			transcode: { transcoding: true, preset: 'software', preset_label: 'Software (libx264)', hardware: false },
		});
		const vttEmpty = 'WEBVTT\n\n';
		// Both absolute cues (31-32s, 33-34s) are already behind the
		// currentTime set below, as if a backlog delivered them together.
		const vttStaleBurst = [
			'WEBVTT',
			'',
			'00:00:31.000 --> 00:00:32.000',
			'First',
			'',
			'00:00:33.000 --> 00:00:34.000',
			'Second',
			'',
		].join('\n');
		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce({ ok: true, text: async () => vttEmpty })
			.mockResolvedValueOnce({ ok: true, text: async () => vttStaleBurst });
		vi.stubGlobal('fetch', fetchMock);

		render(HDHomeRunPlayer, { props: seekableProps });

		await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
		expect(fakeTextTrack.cues).toHaveLength(0);

		const video = document.querySelector('video')!;
		Object.defineProperty(video, 'currentTime', { value: 10, configurable: true });
		Object.defineProperty(video, 'paused', { value: false, configurable: true });
		await fireEvent(video, new Event('timeupdate'));

		await vi.advanceTimersByTimeAsync(2_000);

		await vi.waitFor(() => expect(fakeTextTrack.cues).toHaveLength(2));
		// Both cues are stale on arrival, but instead of both piling up at
		// the same slot the second is pushed to start where the first's window
		// ends, so they play one after another instead of stacking as
		// multiple simultaneous lines. Both are short ('First'/'Second'), so
		// each clamps to the LIVE_CAPTION_MIN_DISPLAY_SECONDS (1.5s) floor.
		expect(fakeTextTrack.cues[0].startTime).toBeCloseTo(10);
		expect(fakeTextTrack.cues[0].endTime).toBeCloseTo(10 + 1.5);
		expect(fakeTextTrack.cues[1].startTime).toBeCloseTo(10 + 1.5);
		expect(fakeTextTrack.cues[1].endTime).toBeCloseTo(10 + 1.5 * 2);

		vi.useRealTimers();
	});

	it('re-anchors each poll to now instead of drifting forward across separate polls', async () => {
		vi.useFakeTimers({ shouldAdvanceTime: true });
		hdhomerunRecordingDetail.mockResolvedValue({
			is_in_progress: true,
			duration_seconds: 30,
			video: null,
			audio: [],
			has_captions: true,
			transcode: { transcoding: true, preset: 'software', preset_label: 'Software (libx264)', hardware: false },
		});
		const vttEmpty = 'WEBVTT\n\n';
		// Both absolute cues (31-32s, 33-34s) are already stale relative to the
		// currentTime set below, but unlike the same-poll staggering test above,
		// each is delivered on its OWN separate poll - closer together than
		// LIVE_CUE_MIN_DISPLAY_SECONDS (4s) apart, mirroring real roll-up cadence
		// (observed as low as ~0.4-1s between consecutive cues in production).
		const vtt1 = ['WEBVTT', '', '00:00:31.000 --> 00:00:32.000', 'First', ''].join('\n');
		const vtt2 = [vtt1, '00:00:33.000 --> 00:00:34.000', 'Second', ''].join('\n');
		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce({ ok: true, text: async () => vttEmpty })
			.mockResolvedValueOnce({ ok: true, text: async () => vtt1 })
			.mockResolvedValueOnce({ ok: true, text: async () => vtt2 });
		vi.stubGlobal('fetch', fetchMock);

		render(HDHomeRunPlayer, { props: seekableProps });

		await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
		expect(fakeTextTrack.cues).toHaveLength(0);

		const video = document.querySelector('video')!;
		Object.defineProperty(video, 'currentTime', { value: 10, configurable: true });
		Object.defineProperty(video, 'paused', { value: false, configurable: true });
		await fireEvent(video, new Event('timeupdate'));

		await vi.advanceTimersByTimeAsync(500);
		await vi.waitFor(() => expect(fakeTextTrack.cues).toHaveLength(1));
		expect(fakeTextTrack.cues[0].startTime).toBeCloseTo(10);
		expect(fakeTextTrack.cues[0].endTime).toBeCloseTo(10 + 1.5);

		await vi.advanceTimersByTimeAsync(500);
		await vi.waitFor(() => expect(fakeTextTrack.cues).toHaveLength(2));
		// If the second cue's reservation carried over from the first poll's
		// nextStretchSlotAbsolute, it would queue right after the first cue's
		// window and every later cue would drift further ahead of real time
		// with each new poll, never catching back up - the permanent-freeze
		// bug. Anchoring fresh to "now" on this separate poll instead puts it
		// right alongside the first cue, at the same slot.
		expect(fakeTextTrack.cues[1].startTime).toBeCloseTo(10);
		expect(fakeTextTrack.cues[1].endTime).toBeCloseTo(10 + 1.5);

		vi.useRealTimers();
	});

	it('caps how far a large backlog burst of stale cues gets staggered into the future', async () => {
		vi.useFakeTimers({ shouldAdvanceTime: true });
		hdhomerunRecordingDetail.mockResolvedValue({
			is_in_progress: true,
			duration_seconds: 30,
			video: null,
			audio: [],
			has_captions: true,
			transcode: { transcoding: true, preset: 'software', preset_label: 'Software (libx264)', hardware: false },
		});
		const vttEmpty = 'WEBVTT\n\n';
		// A roll-up decoder that flushes a cue per line increment can hand
		// back a large backlog on the very first poll after enabling
		// captions mid-show (e.g. ccextractor's SRT output vs ffmpeg's
		// coarser per-completed-line cues). All ten are tightly packed and
		// well behind the currentTime set below, as if the whole backlog
		// arrived in one poll.
		const blocks = [];
		// Padded to 68 characters so LIVE_CAPTION_CPS (17 cps) yields exactly a
		// 4s display duration per cue - long enough to actually need reading
		// time, matching the stagger math below.
		const padding = 'x'.repeat(63);
		for (let i = 0; i < 10; i++) {
			const startS = (31 + i * 0.1).toFixed(3);
			const endS = (31.1 + i * 0.1).toFixed(3);
			blocks.push(`00:00:${startS} --> 00:00:${endS}`, `Cue${i} ${padding}`, '');
		}
		const vttBacklog = ['WEBVTT', '', ...blocks].join('\n');
		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce({ ok: true, text: async () => vttEmpty })
			.mockResolvedValueOnce({ ok: true, text: async () => vttBacklog });
		vi.stubGlobal('fetch', fetchMock);

		render(HDHomeRunPlayer, { props: seekableProps });

		await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
		expect(fakeTextTrack.cues).toHaveLength(0);

		const video = document.querySelector('video')!;
		Object.defineProperty(video, 'currentTime', { value: 10, configurable: true });
		Object.defineProperty(video, 'paused', { value: false, configurable: true });
		await fireEvent(video, new Event('timeupdate'));

		await vi.advanceTimersByTimeAsync(2_000);

		// Every cue still lands in the track (history is preserved for
		// rewind), but only the leading run within
		// LIVE_CUE_MAX_CATCHUP_SECONDS (20s) of "now" (10s) gets staggered
		// forward - cues 0-5 (slots 10,14,...,30, i.e. up to +20 past now).
		// Past that, later backlog cues are left at their natural (already
		// past) timestamps instead of queuing the catch-up arbitrarily far
		// into the future - which is what previously made captions on a
		// large backlog read as "stopped after the first one."
		await vi.waitFor(() => expect(fakeTextTrack.cues).toHaveLength(10));
		const stretchedStarts = [10, 14, 18, 22, 26, 30];
		for (let i = 0; i < stretchedStarts.length; i++) {
			expect(fakeTextTrack.cues[i].startTime).toBeCloseTo(stretchedStarts[i]);
			expect(fakeTextTrack.cues[i].endTime).toBeCloseTo(stretchedStarts[i] + 4);
		}
		// Cue 6 onward wasn't stretched - its natural start (1.6s = 31.6 - 30)
		// is well before "now" (10s), nowhere near the stretched queue.
		expect(fakeTextTrack.cues[6].startTime).toBeCloseTo(1.6);
		expect(fakeTextTrack.cues[6].startTime).toBeLessThan(stretchedStarts[stretchedStarts.length - 1]);

		vi.useRealTimers();
	});

	it('does not resurrect an already-expired cue when a resync rebuilds the track', async () => {
		vi.useFakeTimers({ shouldAdvanceTime: true });
		hdhomerunRecordingDetail
			.mockResolvedValueOnce({
				is_in_progress: true,
				duration_seconds: 30,
				video: null,
				audio: [],
				has_captions: true,
				transcode: { transcoding: true, preset: 'software', preset_label: 'Software (libx264)', hardware: false },
			})
			.mockResolvedValue({
				is_in_progress: true,
				duration_seconds: 40,
				video: null,
				audio: [],
				has_captions: true,
				transcode: { transcoding: true, preset: 'software', preset_label: 'Software (libx264)', hardware: false },
			});
		// Absolute 31-32s -> local 1-2s, delivered while currentTime is still
		// 0 - not stale on arrival, so it renders normally and is never
		// given a stretched display window.
		const vtt = ['WEBVTT', '', '00:00:31.000 --> 00:00:32.000', 'Old', ''].join('\n');
		vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, text: async () => vtt }));

		render(HDHomeRunPlayer, { props: seekableProps });

		await vi.waitFor(() => expect(fakeTextTrack.cues).toHaveLength(1));
		expect(fakeTextTrack.cues[0].startTime).toBeCloseTo(1);

		const video = document.querySelector('video')!;
		Object.defineProperty(video, 'currentTime', { value: 20, configurable: true });
		Object.defineProperty(video, 'paused', { value: false, configurable: true });
		await fireEvent(video, new Event('timeupdate'));

		await vi.advanceTimersByTimeAsync(5_000);

		// Corrected offset is 40 - 20 = 20, well past the drift threshold, so
		// refreshCaptionCues() rebuilds the track. The cue's window shifts
		// with the corrected offset (31 - 20 = 11, 32 - 20 = 12), but it must
		// NOT be treated as newly arrived and re-stretched to the new "now"
		// (20-24) - that's exactly what would flood the screen with the
		// whole transcript, active all at once, on every resync.
		await vi.waitFor(() => expect(fakeTextTrack.cues[0].startTime).toBeCloseTo(11));
		expect(fakeTextTrack.cues[0].endTime).toBeCloseTo(12);
		expect(fakeTextTrack.cues).toHaveLength(1);

		vi.useRealTimers();
	});

	it('shows two overlapping stretched cues from separate polls simultaneously, then only the newer one once the older expires', async () => {
		vi.useFakeTimers({ shouldAdvanceTime: true });
		hdhomerunRecordingDetail.mockResolvedValue({
			is_in_progress: true,
			duration_seconds: 30,
			video: null,
			audio: [],
			has_captions: true,
			transcode: { transcoding: true, preset: 'software', preset_label: 'Software (libx264)', hardware: false },
		});
		const vttEmpty = 'WEBVTT\n\n';
		// Both short enough to clamp to the LIVE_CAPTION_MIN_DISPLAY_SECONDS
		// (1.5s) floor, delivered on separate polls close enough together
		// that their stretched windows genuinely overlap.
		const vttAlpha = ['WEBVTT', '', '00:00:31.000 --> 00:00:32.000', 'Alpha', ''].join('\n');
		const vttBravo = [vttAlpha, '00:00:33.000 --> 00:00:34.000', 'Bravo', ''].join('\n');
		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce({ ok: true, text: async () => vttEmpty })
			.mockResolvedValueOnce({ ok: true, text: async () => vttAlpha })
			.mockResolvedValueOnce({ ok: true, text: async () => vttBravo });
		vi.stubGlobal('fetch', fetchMock);

		render(HDHomeRunPlayer, { props: seekableProps });

		const ccButton = await screen.findByRole('button', { name: 'Subtitles / Closed Captions' });
		await fireEvent.click(ccButton);

		await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));

		const video = document.querySelector('video')!;
		Object.defineProperty(video, 'currentTime', { value: 10, configurable: true });
		Object.defineProperty(video, 'paused', { value: false, configurable: true });
		await fireEvent(video, new Event('timeupdate'));

		// Alpha arrives first, stretched to [10, 11.5].
		await vi.advanceTimersByTimeAsync(500);
		await vi.waitFor(() => expect(fakeTextTrack.cues).toHaveLength(1));

		// A little real time passes before Bravo arrives on the next poll -
		// enough that its stretched window starts after Alpha's but before
		// Alpha's already ends, so the two genuinely overlap.
		Object.defineProperty(video, 'currentTime', { value: 10.4, configurable: true });
		await fireEvent(video, new Event('timeupdate'));
		await vi.advanceTimersByTimeAsync(500);
		await vi.waitFor(() => expect(fakeTextTrack.cues).toHaveLength(2));
		expect(fakeTextTrack.cues[0].startTime).toBeCloseTo(10);
		expect(fakeTextTrack.cues[0].endTime).toBeCloseTo(10 + 1.5);
		expect(fakeTextTrack.cues[1].startTime).toBeCloseTo(10.4);
		expect(fakeTextTrack.cues[1].endTime).toBeCloseTo(10.4 + 1.5);

		// At 10.5, both windows contain the current position - both lines
		// should render simultaneously.
		Object.defineProperty(video, 'currentTime', { value: 10.5, configurable: true });
		await fireEvent(video, new Event('timeupdate'));
		expect(await screen.findByText('Alpha')).toBeInTheDocument();
		expect(screen.getByText('Bravo')).toBeInTheDocument();

		// Once playback moves past Alpha's window (11.5) but is still inside
		// Bravo's (ends 11.9), only Bravo remains.
		Object.defineProperty(video, 'currentTime', { value: 11.6, configurable: true });
		await fireEvent(video, new Event('timeupdate'));
		expect(screen.queryByText('Alpha')).not.toBeInTheDocument();
		expect(screen.getByText('Bravo')).toBeInTheDocument();

		vi.useRealTimers();
	});

	it('evicts the oldest open cue once a third stretched cue needs a slot, truncating its display window', async () => {
		vi.useFakeTimers({ shouldAdvanceTime: true });
		hdhomerunRecordingDetail.mockResolvedValue({
			is_in_progress: true,
			duration_seconds: 30,
			video: null,
			audio: [],
			has_captions: true,
			transcode: { transcoding: true, preset: 'software', preset_label: 'Software (libx264)', hardware: false },
		});
		const vttEmpty = 'WEBVTT\n\n';
		// 51 characters / LIVE_CAPTION_CPS (17) = a 3s natural hold - long
		// enough that it's still short of that when the cap forces eviction.
		const longText = 'y'.repeat(51);
		const vtt1 = ['WEBVTT', '', '00:00:31.000 --> 00:00:32.000', longText, ''].join('\n');
		const vtt2 = [vtt1, '00:00:31.100 --> 00:00:32.100', longText, ''].join('\n');
		const vtt3 = [vtt2, '00:00:31.200 --> 00:00:32.200', 'C', ''].join('\n');
		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce({ ok: true, text: async () => vttEmpty })
			.mockResolvedValueOnce({ ok: true, text: async () => vtt1 })
			.mockResolvedValueOnce({ ok: true, text: async () => vtt2 })
			.mockResolvedValueOnce({ ok: true, text: async () => vtt3 });
		vi.stubGlobal('fetch', fetchMock);

		render(HDHomeRunPlayer, { props: seekableProps });

		const ccButton = await screen.findByRole('button', { name: 'Subtitles / Closed Captions' });
		await fireEvent.click(ccButton);

		await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));

		// currentTime never advances across the three polls below, so every
		// cue's own "now" lands on the exact same absolute instant (40) -
		// isolating the cap logic itself, independent of natural expiry.
		const video = document.querySelector('video')!;
		Object.defineProperty(video, 'currentTime', { value: 10, configurable: true });
		Object.defineProperty(video, 'paused', { value: false, configurable: true });
		await fireEvent(video, new Event('timeupdate'));

		await vi.advanceTimersByTimeAsync(500);
		await vi.waitFor(() => expect(fakeTextTrack.cues).toHaveLength(1));
		expect(fakeTextTrack.cues[0].startTime).toBeCloseTo(10);
		expect(fakeTextTrack.cues[0].endTime).toBeCloseTo(13);

		await vi.advanceTimersByTimeAsync(500);
		await vi.waitFor(() => expect(fakeTextTrack.cues).toHaveLength(2));
		expect(fakeTextTrack.cues[1].startTime).toBeCloseTo(10);
		expect(fakeTextTrack.cues[1].endTime).toBeCloseTo(13);

		// A third stretched cue needs a slot while both prior cues are still
		// within their full 3s hold - the new cue is nudged to start right
		// after the oldest's guaranteed minimum (10 + 1.5) instead of
		// stacking on top, and the oldest is evicted: its display window (on
		// both the shared cue data and the hidden TextTrack's cue) is
		// truncated to end exactly there instead of running its full 3s.
		// The second cue, not yet at the cap, is untouched.
		await vi.advanceTimersByTimeAsync(500);
		await vi.waitFor(() => expect(fakeTextTrack.cues).toHaveLength(3));
		expect(fakeTextTrack.cues[0].endTime).toBeCloseTo(10 + 1.5);
		expect(fakeTextTrack.cues[1].endTime).toBeCloseTo(13);
		expect(fakeTextTrack.cues[2].startTime).toBeCloseTo(10 + 1.5);
		expect(fakeTextTrack.cues[2].endTime).toBeCloseTo(10 + 1.5 + 1.5);

		// Never more than 2 lines rendered at once, even right at the
		// boundary where the evicted cue would otherwise still be active.
		Object.defineProperty(video, 'currentTime', { value: 10 + 1.5 - 0.05, configurable: true });
		await fireEvent(video, new Event('timeupdate'));
		expect(document.querySelectorAll('.caption-line').length).toBeLessThanOrEqual(2);

		vi.useRealTimers();
	});

	it('scales a stretched live cue duration to its text length, clamped to the min/max hold', async () => {
		vi.useFakeTimers({ shouldAdvanceTime: true });
		hdhomerunRecordingDetail.mockResolvedValue({
			is_in_progress: true,
			duration_seconds: 30,
			video: null,
			audio: [],
			has_captions: true,
			transcode: { transcoding: true, preset: 'software', preset_label: 'Software (libx264)', hardware: false },
		});
		const vttEmpty = 'WEBVTT\n\n';
		const shortText = 'Hi'; // 2 chars / 17 cps << the 1.5s floor
		const mediumText = 'z'.repeat(34); // 34 / 17 = exactly 2s
		const longText = 'w'.repeat(200); // 200 / 17 = 11.76s, clamped to the 7s ceiling
		const vtt1 = ['WEBVTT', '', '00:00:31.000 --> 00:00:32.000', shortText, ''].join('\n');
		const vtt2 = [vtt1, '00:00:31.100 --> 00:00:32.100', mediumText, ''].join('\n');
		const vtt3 = [vtt2, '00:00:31.200 --> 00:00:32.200', longText, ''].join('\n');
		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce({ ok: true, text: async () => vttEmpty })
			.mockResolvedValueOnce({ ok: true, text: async () => vtt1 })
			.mockResolvedValueOnce({ ok: true, text: async () => vtt2 })
			.mockResolvedValueOnce({ ok: true, text: async () => vtt3 });
		vi.stubGlobal('fetch', fetchMock);

		render(HDHomeRunPlayer, { props: seekableProps });

		await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));

		const video = document.querySelector('video')!;
		Object.defineProperty(video, 'currentTime', { value: 10, configurable: true });
		Object.defineProperty(video, 'paused', { value: false, configurable: true });
		await fireEvent(video, new Event('timeupdate'));

		await vi.advanceTimersByTimeAsync(500);
		await vi.waitFor(() => expect(fakeTextTrack.cues).toHaveLength(1));
		expect(fakeTextTrack.cues[0].endTime - fakeTextTrack.cues[0].startTime).toBeCloseTo(1.5);

		await vi.advanceTimersByTimeAsync(500);
		await vi.waitFor(() => expect(fakeTextTrack.cues).toHaveLength(2));
		expect(fakeTextTrack.cues[1].endTime - fakeTextTrack.cues[1].startTime).toBeCloseTo(2);

		await vi.advanceTimersByTimeAsync(500);
		await vi.waitFor(() => expect(fakeTextTrack.cues).toHaveLength(3));
		expect(fakeTextTrack.cues[2].endTime - fakeTextTrack.cues[2].startTime).toBeCloseTo(7);

		vi.useRealTimers();
	});

	it('keeps a still-open stretched cue alive across a poll that only adds an unrelated new cue', async () => {
		vi.useFakeTimers({ shouldAdvanceTime: true });
		hdhomerunRecordingDetail.mockResolvedValue({
			is_in_progress: true,
			duration_seconds: 30,
			video: null,
			audio: [],
			has_captions: true,
			transcode: { transcoding: true, preset: 'software', preset_label: 'Software (libx264)', hardware: false },
		});
		const vttEmpty = 'WEBVTT\n\n';
		// Long enough that its stretched window (>1.5s) is still open by the
		// time the second poll below fires.
		const longText = 'y'.repeat(51); // 3s hold
		const vtt1 = ['WEBVTT', '', '00:00:31.000 --> 00:00:32.000', longText, ''].join('\n');
		const vtt2 = [vtt1, '00:00:40.000 --> 00:00:41.000', 'Unrelated', ''].join('\n');
		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce({ ok: true, text: async () => vttEmpty })
			.mockResolvedValueOnce({ ok: true, text: async () => vtt1 })
			.mockResolvedValueOnce({ ok: true, text: async () => vtt2 });
		vi.stubGlobal('fetch', fetchMock);

		render(HDHomeRunPlayer, { props: seekableProps });

		const ccButton = await screen.findByRole('button', { name: 'Subtitles / Closed Captions' });
		await fireEvent.click(ccButton);

		await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));

		const video = document.querySelector('video')!;
		Object.defineProperty(video, 'currentTime', { value: 10, configurable: true });
		Object.defineProperty(video, 'paused', { value: false, configurable: true });
		await fireEvent(video, new Event('timeupdate'));

		await vi.advanceTimersByTimeAsync(500);
		await vi.waitFor(() => expect(fakeTextTrack.cues).toHaveLength(1));
		// Stretched to [10, 13] (3s hold) - still well short of its natural
		// end (40s local... n/a here, it was already stale on arrival).
		expect(fakeTextTrack.cues[0].startTime).toBeCloseTo(10);
		expect(fakeTextTrack.cues[0].endTime).toBeCloseTo(13);

		// currentTime doesn't move (still mid-way through the first cue's
		// stretched window) - the second poll's full re-parse of the whole
		// cumulative VTT must not discard the first cue's already-decided
		// displayStart/displayEnd and revert it to its raw, deeply-expired
		// natural timing (which would make it vanish immediately).
		await vi.advanceTimersByTimeAsync(500);
		await vi.waitFor(() => expect(fakeTextTrack.cues).toHaveLength(2));
		expect(fakeTextTrack.cues[0].startTime).toBeCloseTo(10);
		expect(fakeTextTrack.cues[0].endTime).toBeCloseTo(13);
		expect(await screen.findByText(longText)).toBeInTheDocument();

		vi.useRealTimers();
	});

	it('resyncs baseOffsetSeconds when it drifts from the actual playback position', async () => {
		vi.useFakeTimers({ shouldAdvanceTime: true });
		// duration_seconds grows on every detail poll (wall clock elapsed
		// since capture start), same as a real in-progress recording.
		hdhomerunRecordingDetail
			.mockResolvedValueOnce({
				is_in_progress: true,
				duration_seconds: 30,
				video: null,
				audio: [],
				has_captions: true,
				transcode: { transcoding: true, preset: 'software', preset_label: 'Software (libx264)', hardware: false },
			})
			.mockResolvedValue({
				is_in_progress: true,
				duration_seconds: 33,
				video: null,
				audio: [],
				has_captions: true,
				transcode: { transcoding: true, preset: 'software', preset_label: 'Software (libx264)', hardware: false },
			});
		const vtt = ['WEBVTT', '', '00:00:31.000 --> 00:00:32.000', 'First', ''].join('\n');
		vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, text: async () => vtt }));

		render(HDHomeRunPlayer, { props: seekableProps });

		await vi.waitFor(() => expect(fakeTextTrack.cues).toHaveLength(1));
		// baseOffsetSeconds started at 30, so the cue at absolute 31s renders at 1s.
		expect(fakeTextTrack.cues[0].startTime).toBeCloseTo(1);

		const video = document.querySelector('video')!;
		Object.defineProperty(video, 'currentTime', { value: 5, configurable: true });
		Object.defineProperty(video, 'paused', { value: false, configurable: true });
		await fireEvent(video, new Event('timeupdate'));

		await vi.advanceTimersByTimeAsync(5_000);

		// Corrected offset is 33 - 5 = 28 (more than the 1.5s drift threshold
		// away from the original 30), so the cue re-renders at 31 - 28 = 3.
		await vi.waitFor(() => expect(fakeTextTrack.cues[0].startTime).toBeCloseTo(3));

		vi.useRealTimers();
	});

	it('does not resync baseOffsetSeconds while playback is paused', async () => {
		vi.useFakeTimers({ shouldAdvanceTime: true });
		hdhomerunRecordingDetail
			.mockResolvedValueOnce({
				is_in_progress: true,
				duration_seconds: 30,
				video: null,
				audio: [],
				has_captions: true,
				transcode: { transcoding: true, preset: 'software', preset_label: 'Software (libx264)', hardware: false },
			})
			.mockResolvedValue({
				is_in_progress: true,
				duration_seconds: 45,
				video: null,
				audio: [],
				has_captions: true,
				transcode: { transcoding: true, preset: 'software', preset_label: 'Software (libx264)', hardware: false },
			});
		const vtt = ['WEBVTT', '', '00:00:31.000 --> 00:00:32.000', 'First', ''].join('\n');
		vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, text: async () => vtt }));

		render(HDHomeRunPlayer, { props: seekableProps });

		await vi.waitFor(() => expect(fakeTextTrack.cues).toHaveLength(1));
		expect(fakeTextTrack.cues[0].startTime).toBeCloseTo(1);

		const video = document.querySelector('video')!;
		Object.defineProperty(video, 'currentTime', { value: 5, configurable: true });
		Object.defineProperty(video, 'paused', { value: true, configurable: true });
		await fireEvent(video, new Event('timeupdate'));

		await vi.advanceTimersByTimeAsync(5_000);

		// Still paused, so no resync should have happened - the cue stays at
		// its original position instead of drifting while nothing's playing.
		expect(fakeTextTrack.cues[0].startTime).toBeCloseTo(1);

		vi.useRealTimers();
	});

	it('shows the transcode preset (with a HW badge) in the playback-info panel', async () => {
		hdhomerunRecordingDetail.mockResolvedValue({
			is_in_progress: false,
			duration_seconds: 120,
			video: { codec: 'h264', width: 1280, height: 720, fps: 29.97 },
			audio: [],
			has_captions: false,
			transcode: {
				transcoding: true,
				preset: 'videotoolbox',
				preset_label: 'Apple VideoToolbox (macOS)',
				hardware: true,
			},
		});

		render(HDHomeRunPlayer, { props: seekableProps });

		const infoBtn = await screen.findByRole('button', { name: 'Playback Info' });
		await fireEvent.click(infoBtn);

		expect(await screen.findByText(/Transcoding via Apple VideoToolbox/)).toBeInTheDocument();
		expect(screen.getByText('HW')).toBeInTheDocument();
	});

	it('shows direct passthrough when server-side transcoding is disabled', async () => {
		hdhomerunRecordingDetail.mockResolvedValue({
			is_in_progress: false,
			duration_seconds: 120,
			video: { codec: 'h264', width: 1280, height: 720, fps: 29.97 },
			audio: [],
			has_captions: false,
			transcode: { transcoding: false, preset: null, preset_label: null, hardware: false },
		});

		render(HDHomeRunPlayer, { props: seekableProps });

		const infoBtn = await screen.findByRole('button', { name: 'Playback Info' });
		await fireEvent.click(infoBtn);

		expect(await screen.findByText('Direct passthrough')).toBeInTheDocument();
	});

	it('shows an analyzing placeholder while in progress before enough data exists to probe', async () => {
		hdhomerunRecordingDetail.mockResolvedValue({
			is_in_progress: true,
			duration_seconds: 5,
			video: null,
			audio: [],
			has_captions: false,
			transcode: { transcoding: true, preset: 'software', preset_label: 'Software (libx264)', hardware: false },
		});

		render(HDHomeRunPlayer, { props: seekableProps });

		const infoBtn = await screen.findByRole('button', { name: 'Playback Info' });
		await fireEvent.click(infoBtn);

		expect(await screen.findByText('Analyzing stream…')).toBeInTheDocument();
	});

	it('renders Record button when playing a live channel and opens menu', async () => {
		const onRecordEpisode = vi.fn();
		const onRecordSeries = vi.fn();
		const channel = {
			channel_number: '4.1',
			name: 'KDFW',
			is_hd: true,
			is_drm: false,
			stream_url: 'http://tuner/auto/v4.1',
			playback_url: '/auto/v4.1',
			now: {
				title: 'Evening News',
				episode_title: 'Breaking Stories',
				series_id: 'SERIES123',
				start: 1700000000,
				end: 1700003600,
			},
			next: null,
		};

		render(HDHomeRunPlayer, {
			props: {
				...props,
				channel,
				airing: channel.now,
				onRecordEpisode,
				onRecordSeries,
			},
		});

		const recordBtn = screen.getByRole('button', { name: /Record/i });
		expect(recordBtn).toBeInTheDocument();

		await fireEvent.click(recordBtn);

		expect(screen.getByRole('button', { name: /Record Episode/i })).toBeInTheDocument();
		expect(screen.getByRole('button', { name: /Record Series/i })).toBeInTheDocument();
		expect(screen.getByRole('button', { name: /Recording options…/i })).toBeInTheDocument();
	});

	it('calls onRecordEpisode when Record Episode is clicked in the popover', async () => {
		const onRecordEpisode = vi.fn();
		const channel = {
			channel_number: '4.1',
			name: 'KDFW',
			is_hd: true,
			is_drm: false,
			stream_url: 'http://tuner/auto/v4.1',
			playback_url: '/auto/v4.1',
			now: {
				title: 'Evening News',
				episode_title: null,
				series_id: null,
				start: 1700000000,
				end: 1700003600,
			},
			next: null,
		};

		render(HDHomeRunPlayer, {
			props: {
				...props,
				channel,
				airing: channel.now,
				onRecordEpisode,
			},
		});

		const recordBtn = screen.getByRole('button', { name: /Record/i });
		await fireEvent.click(recordBtn);

		const episodeBtn = screen.getByRole('button', { name: /Record Episode/i });
		await fireEvent.click(episodeBtn);

		expect(onRecordEpisode).toHaveBeenCalledWith(null, '4.1', 1700000000, { title: 'Evening News' });
	});

	it('calls onRecordSeries when Record Series is clicked in the popover', async () => {
		const onRecordSeries = vi.fn();
		const channel = {
			channel_number: '4.1',
			name: 'KDFW',
			is_hd: true,
			is_drm: false,
			stream_url: 'http://tuner/auto/v4.1',
			playback_url: '/auto/v4.1',
			now: {
				title: 'Evening News',
				episode_title: null,
				series_id: 'SERIES123',
				start: 1700000000,
				end: 1700003600,
			},
			next: null,
		};

		render(HDHomeRunPlayer, {
			props: {
				...props,
				channel,
				airing: channel.now,
				onRecordSeries,
			},
		});

		const recordBtn = screen.getByRole('button', { name: /Record/i });
		await fireEvent.click(recordBtn);

		const seriesBtn = screen.getByRole('button', { name: /Record Series/i });
		await fireEvent.click(seriesBtn);

		expect(onRecordSeries).toHaveBeenCalledWith('SERIES123', '4.1', { title: 'Evening News' });
	});

	it('calls onRecordSeries with "auto" when Record Series is clicked and airing has no series_id', async () => {
		const onRecordSeries = vi.fn();
		const channel = {
			channel_number: '4.1',
			name: 'KDFW',
			is_hd: true,
			is_drm: false,
			stream_url: 'http://tuner/auto/v4.1',
			playback_url: '/auto/v4.1',
			now: {
				title: 'Evening News',
				episode_title: null,
				series_id: null,
				start: 1700000000,
				end: 1700003600,
			},
			next: null,
		};

		render(HDHomeRunPlayer, {
			props: {
				...props,
				channel,
				airing: channel.now,
				onRecordSeries,
			},
		});

		const recordBtn = screen.getByRole('button', { name: /Record/i });
		await fireEvent.click(recordBtn);

		const seriesBtn = screen.getByRole('button', { name: /Record Series/i });
		await fireEvent.click(seriesBtn);

		expect(onRecordSeries).toHaveBeenCalledWith('auto', '4.1', { title: 'Evening News' });
	});

	it('displays Recording state and triggers onCancelRule when active recording rule exists', async () => {
		const onCancelRule = vi.fn();
		const channel = {
			channel_number: '4.1',
			name: 'KDFW',
			is_hd: true,
			is_drm: false,
			stream_url: 'http://tuner/auto/v4.1',
			playback_url: '/auto/v4.1',
			now: {
				title: 'Evening News',
				episode_title: null,
				series_id: 'SERIES123',
				start: 1700000000,
				end: 1700003600,
			},
			next: null,
		};
		const recordingRules = [
			{
				RecordingRuleID: 'rule_abc123',
				SeriesID: 'SERIES123',
				Title: 'Evening News',
				ChannelOnly: '4.1',
			},
		];

		render(HDHomeRunPlayer, {
			props: {
				...props,
				channel,
				airing: channel.now,
				recordingRules,
				onCancelRule,
			},
		});

		const recordingBtn = screen.getByRole('button', { name: /Recording/i });
		expect(recordingBtn).toBeInTheDocument();
		expect(recordingBtn).toHaveClass('recording');

		await fireEvent.click(recordingBtn);

		const cancelBtn = screen.getByRole('button', { name: /Cancel Recording/i });
		await fireEvent.click(cancelBtn);

		expect(onCancelRule).toHaveBeenCalledWith('rule_abc123');
	});

	it('allows updating an existing recording rule from the player recording options dialog', async () => {
		const onUpdateRule = vi.fn();
		const channel = {
			channel_number: '4.1',
			name: 'KDFW',
			is_hd: true,
			is_drm: false,
			stream_url: 'http://tuner/auto/v4.1',
			playback_url: '/auto/v4.1',
			now: {
				title: 'Evening News',
				episode_title: null,
				series_id: 'SERIES123',
				start: 1700000000,
				end: 1700003600,
			},
			next: null,
		};
		const recordingRules = [
			{
				RecordingRuleID: 'rule_abc123',
				SeriesID: 'SERIES123',
				Title: 'Evening News',
				ChannelOnly: '4.1',
				StartPadding: 0,
				EndPadding: 0,
			},
		];

		render(HDHomeRunPlayer, {
			props: {
				...props,
				channel,
				airing: channel.now,
				recordingRules,
				onUpdateRule,
			},
		});

		const recordingBtn = screen.getByRole('button', { name: /Recording/i });
		await fireEvent.click(recordingBtn);

		const optionsBtn = screen.getByRole('button', { name: /Recording options…/i });
		await fireEvent.click(optionsBtn);

		expect(screen.getByRole('dialog', { name: /Recording Options/i })).toBeInTheDocument();

		const updateBtn = screen.getByRole('button', { name: /Update Recording/i });
		await fireEvent.click(updateBtn);

		expect(onUpdateRule).toHaveBeenCalledWith('rule_abc123', 'series', expect.objectContaining({
			title: 'Evening News',
			channel: '4.1',
		}));
	});

	it('opens recording options dialog and confirms custom options', async () => {
		const onRecordEpisode = vi.fn();
		const channel = {
			channel_number: '4.1',
			name: 'KDFW',
			is_hd: true,
			is_drm: false,
			stream_url: 'http://tuner/auto/v4.1',
			playback_url: '/auto/v4.1',
			now: {
				title: 'Evening News',
				episode_title: null,
				series_id: null,
				start: 1700000000,
				end: 1700003600,
			},
			next: null,
		};

		render(HDHomeRunPlayer, {
			props: {
				...props,
				channel,
				airing: channel.now,
				onRecordEpisode,
			},
		});

		const recordBtn = screen.getByRole('button', { name: /Record/i });
		await fireEvent.click(recordBtn);

		const optionsBtn = screen.getByRole('button', { name: /Recording options…/i });
		await fireEvent.click(optionsBtn);

		expect(screen.getByRole('dialog', { name: /Recording Options/i })).toBeInTheDocument();

		const confirmBtn = screen.getByRole('button', { name: /Record Episode/i });
		await fireEvent.click(confirmBtn);

		expect(onRecordEpisode).toHaveBeenCalled();
	});

	it('falls back to direct API call when onRecordEpisode prop is omitted', async () => {
		addHDHomeRunRecordingRule.mockResolvedValue([]);
		const channel = {
			channel_number: '4.1',
			name: 'KDFW',
			is_hd: true,
			is_drm: false,
			stream_url: 'http://tuner/auto/v4.1',
			playback_url: '/auto/v4.1',
			now: {
				title: 'Evening News',
				episode_title: null,
				series_id: null,
				start: 1700000000,
				end: 1700003600,
			},
			next: null,
		};

		render(HDHomeRunPlayer, {
			props: {
				...props,
				channel,
				airing: channel.now,
			},
		});

		const recordBtn = screen.getByRole('button', { name: /Record/i });
		await fireEvent.click(recordBtn);

		const episodeBtn = screen.getByRole('button', { name: /Record Episode/i });
		await fireEvent.click(episodeBtn);

		expect(addHDHomeRunRecordingRule).toHaveBeenCalledWith(
			expect.objectContaining({
				series_id: 'auto',
				channel: '4.1',
				date_time: 1700000000,
				title: 'Evening News',
			}),
		);
	});

	it('falls back to direct API call when onRecordSeries prop is omitted', async () => {
		addHDHomeRunRecordingRule.mockResolvedValue([]);
		const channel = {
			channel_number: '4.1',
			name: 'KDFW',
			is_hd: true,
			is_drm: false,
			stream_url: 'http://tuner/auto/v4.1',
			playback_url: '/auto/v4.1',
			now: {
				title: 'Evening News',
				episode_title: null,
				series_id: 'SERIES123',
				start: 1700000000,
				end: 1700003600,
			},
			next: null,
		};

		render(HDHomeRunPlayer, {
			props: {
				...props,
				channel,
				airing: channel.now,
			},
		});

		const recordBtn = screen.getByRole('button', { name: /Record/i });
		await fireEvent.click(recordBtn);

		const seriesBtn = screen.getByRole('button', { name: /Record Series/i });
		await fireEvent.click(seriesBtn);

		expect(addHDHomeRunRecordingRule).toHaveBeenCalledWith(
			expect.objectContaining({
				series_id: 'SERIES123',
				channel: '4.1',
				title: 'Evening News',
			}),
		);
	});

	it('calls onRecordSeries from options dialog inside the player', async () => {
		const onRecordSeries = vi.fn();
		const channel = {
			channel_number: '4.1',
			name: 'KDFW',
			is_hd: true,
			is_drm: false,
			stream_url: 'http://tuner/auto/v4.1',
			playback_url: '/auto/v4.1',
			now: {
				title: 'Evening News',
				episode_title: null,
				series_id: 'SERIES123',
				start: 1700000000,
				end: 1700003600,
			},
			next: null,
		};

		render(HDHomeRunPlayer, {
			props: {
				...props,
				channel,
				airing: channel.now,
				onRecordSeries,
			},
		});

		const recordBtn = screen.getByRole('button', { name: /Record/i });
		await fireEvent.click(recordBtn);

		const optionsBtn = screen.getByRole('button', { name: /Recording options…/i });
		await fireEvent.click(optionsBtn);

		expect(screen.getByRole('dialog', { name: /Recording Options/i })).toBeInTheDocument();

		const confirmBtn = screen.getByRole('button', { name: /Record Series/i });
		await fireEvent.click(confirmBtn);

		expect(onRecordSeries).toHaveBeenCalledWith(
			'SERIES123',
			'4.1',
			expect.objectContaining({
				title: 'Evening News',
			}),
		);
	});

	it('does not render Record button during seekable recorded file playback', () => {
		render(HDHomeRunPlayer, { props: seekableProps });
		expect(screen.queryByRole('button', { name: /^Record/i })).not.toBeInTheDocument();
	});

	describe('AirPlay', () => {
		it('stays hidden until webkitplaybacktargetavailabilitychanged reports a route, swaps to a real HLS playlist right away, and opens the picker synchronously on click', async () => {
			// Feature-detected the same way Safari itself exposes AirPlay - other
			// browsers never define this, so the button never appears there.
			vi.stubGlobal('WebKitPlaybackTargetAvailabilityEvent', class {});
			vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined);
			vi.spyOn(HTMLMediaElement.prototype, 'load').mockImplementation(() => {});
			const showPicker = vi.fn();
			(
				HTMLVideoElement.prototype as unknown as { webkitShowPlaybackTargetPicker: () => void }
			).webkitShowPlaybackTargetPicker = showPicker;

			render(HDHomeRunPlayer, {
				props: {
					...props,
					channel: {
						channel_number: '4.1',
						name: 'KDFW',
						is_hd: true,
						is_drm: false,
						stream_url: '',
						playback_url: null,
						now: null,
						next: null,
					},
				},
			});
			expect(screen.queryByRole('button', { name: 'AirPlay' })).not.toBeInTheDocument();

			// The overlay is use:portal-ed onto document.body (see JellyfinPlayer.svelte),
			// so it lives outside render()'s own container.
			const video = document.body.querySelector('video')!;
			// Let the initial mount's local mpegts.js attachment finish first,
			// so the later assertion can tell a fresh re-attachment apart from
			// this one.
			await vi.waitFor(() => expect(createPlayer).toHaveBeenCalledTimes(1));
			const availabilityEvent = new Event('webkitplaybacktargetavailabilitychanged');
			(availabilityEvent as unknown as { availability: string }).availability = 'available';
			await fireEvent(video, availabilityEvent);

			// Regression guard: confirmed against real Safari/Apple TV hardware,
			// WebKit negotiates AirPlay as audio-only (remote control works, no
			// picture) whenever the video's src is still the mpegts.js MSE blob:
			// URL at the moment a route is picked - swapping afterwards doesn't
			// upgrade it. So the swap to a directly-fetchable HLS URL has to
			// happen as soon as a route is merely *available*, well before any
			// click. This must be the for_cast/token session, matching Google
			// Cast - once a route actually connects, the Apple TV itself fetches
			// the playlist directly (same as a Chromecast receiver) and has no
			// way to send this browser's session cookie, so a cookie-only
			// session 404s/401s on the TV's own fetch (confirmed on real
			// hardware as a "can't play" no-entry icon on the TV).
			await vi.waitFor(() => expect(createChannelHlsSessionForCast).toHaveBeenCalledWith('4.1'));
			await vi.waitFor(() =>
				expect(video.src).toBe('https://example.com/api/hls/sess-4.1/tok/playlist.m3u8'),
			);
			// The for_cast route's wildcard Access-Control-Allow-Origin is only
			// legal for a non-credentialed fetch - this page's own <video>
			// element would otherwise still send the crossorigin="use-credentials"
			// cookie and get the fetch aborted client-side (confirmed via a real
			// Safari console error: "Cannot use wildcard in
			// Access-Control-Allow-Origin when credentials flag is true").
			expect(video.getAttribute('crossorigin')).toBeNull();

			const airplayBtn = await screen.findByRole('button', { name: 'AirPlay' });
			// webkitShowPlaybackTargetPicker() only opens while the click's
			// transient user activation is still live - Safari silently no-ops
			// it once anything gets awaited first (the same constraint Chrome's
			// Cast picker has, see requestCastSession() in cast-loader.ts). By
			// this point the swap above has already happened, so the click
			// handler itself does no async work and can call it synchronously.
			fireEvent.click(airplayBtn);
			expect(showPicker).toHaveBeenCalledTimes(1);
		});

		it('reverts to the local mpegts.js pipeline once the route is no longer available', async () => {
			vi.stubGlobal('WebKitPlaybackTargetAvailabilityEvent', class {});
			vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined);
			vi.spyOn(HTMLMediaElement.prototype, 'load').mockImplementation(() => {});

			render(HDHomeRunPlayer, {
				props: {
					...props,
					channel: {
						channel_number: '4.1',
						name: 'KDFW',
						is_hd: true,
						is_drm: false,
						stream_url: '',
						playback_url: null,
						now: null,
						next: null,
					},
				},
			});

			const video = document.body.querySelector('video')!;
			await vi.waitFor(() => expect(createPlayer).toHaveBeenCalledTimes(1));

			const availableEvent = new Event('webkitplaybacktargetavailabilitychanged');
			(availableEvent as unknown as { availability: string }).availability = 'available';
			await fireEvent(video, availableEvent);
			await vi.waitFor(() =>
				expect(video.src).toBe('https://example.com/api/hls/sess-4.1/tok/playlist.m3u8'),
			);

			const unavailableEvent = new Event('webkitplaybacktargetavailabilitychanged');
			(unavailableEvent as unknown as { availability: string }).availability = 'not-available';
			await fireEvent(video, unavailableEvent);

			await vi.waitFor(() => expect(stopHlsSession).toHaveBeenCalledWith('sess-4.1'));
			// Reverting re-attaches the local mpegts.js pipeline rather than
			// leaving the native HLS src in place.
			await vi.waitFor(() => expect(createPlayer).toHaveBeenCalledTimes(2));
			// crossorigin has to come back too, or normal cookie-authenticated
			// playback/captions break once local playback resumes.
			expect(video.getAttribute('crossorigin')).toBe('use-credentials');
		});
	});

	describe('Google Cast', () => {
		// jsdom doesn't implement HTMLMediaElement.play()/pause() - real
		// browsers return a real Promise from play(), which the
		// onCastingChange handler below relies on.
		beforeEach(() => {
			vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined);
			vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {});
		});

		// A minimal fake of the slice of window.cast/window.chrome.cast that
		// cast-loader.ts touches - see that file's local ambient Window typing
		// for the exact surface being stood in for here.
		function makeFakeCastGlobals(initialState: string) {
			let state = initialState;
			let session: { loadMedia: ReturnType<typeof vi.fn> } | null = null;
			const stateListeners: Array<(event: { castState: string }) => void> = [];
			const notify = () => stateListeners.forEach((listener) => listener({ castState: state }));
			class FakeMediaInfo {
				metadata?: { title?: string; subtitle?: string; images?: unknown[] };
				constructor(
					public contentUrl: string,
					public contentType: string,
				) {}
			}
			class FakeLoadRequest {
				constructor(public media: FakeMediaInfo) {}
			}
			const context = {
				setOptions: vi.fn(),
				getCurrentSession: () => session,
				requestSession: vi.fn(async () => {
					state = 'connected';
					session = { loadMedia: vi.fn(async () => {}) };
					notify();
				}),
				endCurrentSession: vi.fn(() => {
					state = 'not_connected';
					session = null;
					notify();
				}),
				getCastState: () => state,
				addEventListener: (_type: string, listener: (event: { castState: string }) => void) => {
					stateListeners.push(listener);
				},
				removeEventListener: vi.fn(),
			};
			return {
				context,
				cast: {
					framework: {
						CastContext: { getInstance: () => context },
						CastContextEventType: { CAST_STATE_CHANGED: 'caststatechanged' },
					},
				},
				chrome: {
					cast: {
						media: {
							DEFAULT_MEDIA_RECEIVER_APP_ID: 'CC1AD845',
							MediaInfo: FakeMediaInfo,
							GenericMediaMetadata: class {
								title?: string;
								subtitle?: string;
								images?: unknown[];
							},
							LoadRequest: FakeLoadRequest,
						},
						Image: class {
							constructor(public url: string) {}
						},
						AutoJoinPolicy: { ORIGIN_SCOPED: 'origin_scoped' },
					},
				},
			};
		}

		it('stays hidden with no receiver on the network', () => {
			render(HDHomeRunPlayer, {
				props: {
					...props,
					channel: {
						channel_number: '4.1',
						name: 'KDFW',
						is_hd: true,
						is_drm: false,
						stream_url: '',
						playback_url: null,
						now: null,
						next: null,
					},
				},
			});
			expect(screen.queryByRole('button', { name: 'Cast' })).not.toBeInTheDocument();
		});

		it('hides Cast for a DRM channel even with a receiver available', async () => {
			const fake = makeFakeCastGlobals('not_connected');
			vi.stubGlobal('cast', fake.cast);
			vi.stubGlobal('chrome', fake.chrome);

			render(HDHomeRunPlayer, {
				props: {
					...props,
					onToggleMultiView: vi.fn(),
					channel: {
						channel_number: '7.1',
						name: 'DRM-OTA',
						is_hd: true,
						is_drm: true,
						stream_url: '',
						playback_url: null,
						now: null,
						next: null,
					},
				},
			});

			expect(await screen.findByText('Cannot play this DRM-protected channel')).toBeInTheDocument();
			expect(screen.queryByRole('button', { name: 'Cast' })).not.toBeInTheDocument();
			expect(screen.queryByRole('button', { name: 'Multi-View' })).not.toBeInTheDocument();
			expect(createChannelHlsSessionForCast).not.toHaveBeenCalled();
		});

		it('loads the for_cast HLS playlist onto the receiver once a device is available', async () => {
			const fake = makeFakeCastGlobals('not_connected');
			vi.stubGlobal('cast', fake.cast);
			vi.stubGlobal('chrome', fake.chrome);

			render(HDHomeRunPlayer, {
				props: {
					...props,
					channel: {
						channel_number: '4.1',
						name: 'KDFW',
						is_hd: true,
						is_drm: false,
						stream_url: '',
						playback_url: null,
						now: null,
						next: null,
					},
				},
			});

			const castBtn = await screen.findByRole('button', { name: 'Cast' });
			await fireEvent.click(castBtn);

			await vi.waitFor(() => expect(createChannelHlsSessionForCast).toHaveBeenCalledWith('4.1'));
			await vi.waitFor(() =>
				expect(fake.context.getCurrentSession()?.loadMedia).toHaveBeenCalledWith(
					expect.objectContaining({
						media: expect.objectContaining({
							contentUrl: 'https://example.com/api/hls/sess-4.1/tok/playlist.m3u8',
						}),
					}),
				),
			);
			expect(await screen.findByRole('button', { name: 'Stop Casting' })).toBeInTheDocument();
		});

		it('requests the Cast session before minting the (slow) backend HLS session, not after', async () => {
			// Regression guard: requestSession() opens Chrome's native device
			// picker, which only works while the click's user-activation is
			// still live. Previously this app awaited the backend HLS-session
			// call (which can take several real seconds while ffmpeg spins up)
			// *before* calling requestSession() - by the time it ran, the
			// picker's gesture window had expired, requestSession() never
			// resolved, and the button hung on "Connecting..." forever. Model
			// that slowness here with a delayed backend response and assert
			// requestSession() is still called (and resolves) first.
			const fake = makeFakeCastGlobals('not_connected');
			vi.stubGlobal('cast', fake.cast);
			vi.stubGlobal('chrome', fake.chrome);
			let resolveBackendCall!: () => void;
			createChannelHlsSessionForCast.mockImplementationOnce(
				(channelNumber: string) =>
					new Promise((resolve) => {
						resolveBackendCall = () =>
							resolve({
								session_id: `sess-${channelNumber}`,
								playlist_url: `https://example.com/api/hls/sess-${channelNumber}/tok/playlist.m3u8`,
							});
					}),
			);

			render(HDHomeRunPlayer, {
				props: {
					...props,
					channel: {
						channel_number: '4.1',
						name: 'KDFW',
						is_hd: true,
						is_drm: false,
						stream_url: '',
						playback_url: null,
						now: null,
						next: null,
					},
				},
			});

			const castBtn = await screen.findByRole('button', { name: 'Cast' });
			await fireEvent.click(castBtn);

			// The device picker (requestSession) must already have resolved -
			// and the receiver session must already exist - well before the
			// backend call is allowed to finish, proving it wasn't blocked
			// behind that slow await.
			await vi.waitFor(() => expect(fake.context.requestSession).toHaveBeenCalledTimes(1));
			expect(fake.context.getCurrentSession()).not.toBeNull();

			resolveBackendCall();
			await vi.waitFor(() =>
				expect(fake.context.getCurrentSession()?.loadMedia).toHaveBeenCalledTimes(1),
			);
		});

		it('keeps casting alive across an SPA navigation (component unmount), and lets a freshly-mounted player stop it', async () => {
			// Regression guard: CastButton's onDestroy used to unconditionally
			// call endCastSession()/stop the backend session whenever it
			// unmounted - which happens on every client-side route navigation
			// away from the player, not just when the user actually wants to
			// stop casting. window.cast's CastContext is page-scoped and
			// survives navigation on its own; the backend session id is now
			// tracked at module scope (cast-loader.ts) so a CastButton mounted
			// on a later page can still discover and stop the right session.
			const fake = makeFakeCastGlobals('not_connected');
			vi.stubGlobal('cast', fake.cast);
			vi.stubGlobal('chrome', fake.chrome);

			const { unmount } = render(HDHomeRunPlayer, {
				props: {
					...props,
					channel: {
						channel_number: '4.1',
						name: 'KDFW',
						is_hd: true,
						is_drm: false,
						stream_url: '',
						playback_url: null,
						now: null,
						next: null,
					},
				},
			});

			const castBtn = await screen.findByRole('button', { name: 'Cast' });
			await fireEvent.click(castBtn);
			await vi.waitFor(() => expect(fake.context.getCurrentSession()?.loadMedia).toHaveBeenCalledTimes(1));

			unmount();
			expect(stopHlsSession).not.toHaveBeenCalled();
			expect(fake.context.endCurrentSession).not.toHaveBeenCalled();
			// Still connected as far as the Cast SDK itself is concerned.
			expect(fake.context.getCastState()).toBe('connected');

			// A CastButton mounted on a different "page" after navigation.
			render(HDHomeRunPlayer, {
				props: {
					...props,
					channel: {
						channel_number: '5.1',
						name: 'KXAS',
						is_hd: true,
						is_drm: false,
						stream_url: '',
						playback_url: null,
						now: null,
						next: null,
					},
				},
			});

			const stopBtn = await screen.findByRole('button', { name: 'Stop Casting' });
			await fireEvent.click(stopBtn);

			await vi.waitFor(() => expect(stopHlsSession).toHaveBeenCalledWith('sess-4.1'));
		});
	});

	describe('Jellyfin Player UI & Controls', () => {
		it('toggles play/pause and center flash animation on click and Space key', async () => {
			render(HDHomeRunPlayer, { props: seekableProps });

			const playBtn = screen.getByRole('button', { name: /Pause/i });
			expect(playBtn).toBeInTheDocument();

			const videoContainer = screen.getByRole('button', { name: 'Video playback' });
			await fireEvent.click(videoContainer);

			// Space key toggles play/pause
			await fireEvent.keyDown(window, { key: ' ' });
		});

		it('calculates dynamic Ends at timestamp for seekable recordings and scheduled guide end for live channels', async () => {
			hdhomerunRecordingDetail.mockResolvedValue({
				is_in_progress: false,
				duration_seconds: 7200,
				video: null,
				audio: [],
				has_captions: false,
				transcode: { transcoding: false, preset: '', preset_label: '', hardware: false },
			});

			const { unmount } = render(HDHomeRunPlayer, { props: seekableProps });
			expect(await screen.findByText(/Ends at/i)).toBeInTheDocument();
			unmount();

			// Live channel with guide airing
			const futureEnd = Math.floor(Date.now() / 1000) + 1800;
			const { unmount: unmountLive } = render(HDHomeRunPlayer, {
				props: {
					...props,
					airing: {
						title: 'Evening News',
						episode_title: null,
						start: Math.floor(Date.now() / 1000) - 600,
						end: futureEnd,
						series_id: 'SERIES123',
						channel_number: '4.1',
					},
				},
			});
			expect(await screen.findByText(/Ends at/i)).toBeInTheDocument();
			unmountLive();

			// Live channel with no guide end time
			render(HDHomeRunPlayer, { props });
			expect(screen.queryByText(/Ends at/i)).not.toBeInTheDocument();
		});

		it('supports Fullscreen toggle via button and F key', async () => {
			const requestFullscreen = vi.fn().mockResolvedValue(undefined);
			const exitFullscreen = vi.fn().mockResolvedValue(undefined);
			HTMLElement.prototype.requestFullscreen = requestFullscreen;
			document.exitFullscreen = exitFullscreen;

			render(HDHomeRunPlayer, { props: seekableProps });

			const fsBtn = screen.getByRole('button', { name: /Fullscreen/i });
			await fireEvent.click(fsBtn);
			expect(requestFullscreen).toHaveBeenCalled();

			await fireEvent.keyDown(window, { key: 'f' });
		});

		it('supports Picture-in-Picture toggle via button and P key when supported', async () => {
			Object.defineProperty(document, 'pictureInPictureEnabled', { value: true, configurable: true });
			const requestPiP = vi.fn().mockResolvedValue({});
			HTMLVideoElement.prototype.requestPictureInPicture = requestPiP;

			render(HDHomeRunPlayer, { props: seekableProps });

			const pipBtn = await screen.findByRole('button', { name: /Picture in Picture/i });
			await fireEvent.click(pipBtn);
			expect(requestPiP).toHaveBeenCalled();

			await fireEvent.keyDown(window, { key: 'p' });
		});

		it('toggles mute and persists volume', async () => {
			render(HDHomeRunPlayer, { props: seekableProps });

			const muteBtn = screen.getByRole('button', { name: /Mute/i });
			await fireEvent.click(muteBtn);
			expect(screen.getByRole('button', { name: /Unmute/i })).toBeInTheDocument();

			await fireEvent.keyDown(window, { key: 'm' });
			expect(screen.getByRole('button', { name: /Mute/i })).toBeInTheDocument();
		});

		it('opens Settings menu and allows changing playback rate on seekable playback', async () => {
			render(HDHomeRunPlayer, { props: seekableProps });

			const settingsBtn = screen.getByRole('button', { name: /Settings/i });
			await fireEvent.click(settingsBtn);

			expect(screen.getByText(/Playback Settings/i)).toBeInTheDocument();
			const speedBtn = screen.getByRole('button', { name: /Speed/i });
			await fireEvent.click(speedBtn);

			const speed15 = screen.getByRole('button', { name: /1.5x/i });
			await fireEvent.click(speed15);
		});

		it('hides speed menu and rewind/fast-forward buttons on direct live playback', async () => {
			render(HDHomeRunPlayer, { props });

			// Rewind and Fast Forward should be hidden when !seekable
			expect(screen.queryByRole('button', { name: /Rewind 10s/i })).not.toBeInTheDocument();
			expect(screen.queryByRole('button', { name: /Fast Forward 10s/i })).not.toBeInTheDocument();

			// Play/Pause is still available
			expect(screen.getByRole('button', { name: /Pause/i })).toBeInTheDocument();

			// Settings menu should not show Speed option
			const settingsBtn = screen.getByRole('button', { name: /Settings/i });
			await fireEvent.click(settingsBtn);
			expect(screen.queryByRole('button', { name: /Speed/i })).not.toBeInTheDocument();
		});

		it('toggles channel favorite during live TV and calls onToggleFavorite', async () => {
			const onToggleFavoriteMock = vi.fn();
			const liveProps = {
				...props,
				channel: {
					channel_number: '4.1',
					name: 'KDFW',
					guide_number: '4.1',
					guide_name: 'KDFW',
					is_favorite: false,
					enabled: true,
					is_hd: true,
					is_drm: false,
					stream_url: 'http://192.168.1.100:5004/auto/v4.1',
					playback_url: 'http://192.168.1.100:5004/auto/v4.1',
					now: null,
					next: null,
				},
				favoriteChannels: new Set<string>(['5.1']),
				onToggleFavorite: onToggleFavoriteMock,
			};

			render(HDHomeRunPlayer, { props: liveProps });

			// Initially not favorited (Set only has 5.1)
			const favBtn = screen.getByRole('button', { name: /Add to favorites/i });
			expect(favBtn).toBeInTheDocument();

			await fireEvent.click(favBtn);
			expect(onToggleFavoriteMock).toHaveBeenCalledWith('4.1');
		});

		it('hides favorite button during recorded file playback without a channel', () => {
			render(HDHomeRunPlayer, { props: seekableProps });
			expect(screen.queryByRole('button', { name: /favorites/i })).not.toBeInTheDocument();
		});

		it('renders the loading quip overlay while video is loading and hides when playing', async () => {
			render(HDHomeRunPlayer, { props: seekableProps });

			// Initial state is loading
			const overlay = screen.getByTestId('loading-quip-overlay');
			expect(overlay).toBeInTheDocument();
			const quipText = screen.getByTestId('loading-quip-text');
			expect(quipText).toBeInTheDocument();
			expect(quipText.textContent?.length).toBeGreaterThan(0);

			// Trigger playing event on video element (rendered via portal into document.body)
			const video = document.body.querySelector('video') as HTMLVideoElement;
			expect(video).toBeInTheDocument();
			await fireEvent.playing(video);

			// Overlay should hide
			expect(screen.queryByTestId('loading-quip-overlay')).not.toBeInTheDocument();

			// Trigger waiting/buffering event
			await fireEvent.waiting(video);
			expect(screen.getByTestId('loading-quip-overlay')).toBeInTheDocument();
		});

		it('switches between multiple audio feeds and reloads stream with audioIndex', async () => {
			hdhomerunRecordingDetail.mockResolvedValue({
				is_in_progress: false,
				duration_seconds: 120,
				video: { width: 1920, height: 1080, fps: 30, codec: 'h264' },
				audio: [
					{ index: 0, codec: 'ac3', channels: 6, language: 'eng' },
					{ index: 1, codec: 'ac3', channels: 2, language: 'spa' },
				],
				has_captions: false,
				transcode: { transcoding: true, preset: 'software', preset_label: 'Software (libx264)', hardware: false },
			});
			vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false }));

			render(HDHomeRunPlayer, { props: seekableProps });

			// Open audio tracks popover from footer once loaded
			const audioBtn = await screen.findByRole('button', { name: 'Audio Tracks' });
			await fireEvent.click(audioBtn);

			// Click Spanish track (Track 2, index 1)
			const spaTrackBtn = await screen.findByRole('button', { name: /SPA/i });
			await fireEvent.click(spaTrackBtn);

			// Verify stream URL re-request with audioIndex: 1
			await vi.waitFor(() =>
				expect(hdhomerunRecordingStreamUrl).toHaveBeenCalledWith('/recorded/rec1', {
					start: 0,
					audioIndex: 1,
					recordingId: 'rec1',
					provider: null,
				}),
			);
		});

		it('opens the SyncPlay watch party modal when clicking the SyncPlay header button', async () => {
			render(HDHomeRunPlayer, { props: seekableProps });

			const syncPlayBtns = screen.getAllByRole('button', { name: 'SyncPlay Watch Party' });
			expect(syncPlayBtns.length).toBeGreaterThanOrEqual(1);

			await fireEvent.click(syncPlayBtns[0]);

			expect(screen.getByText('Create New Watch Room')).toBeInTheDocument();
			expect(screen.getByLabelText('Join with Room Code')).toBeInTheDocument();
		});

		it('renders the Popout button in the header and calls window.open and onClose on click', async () => {
			const onCloseMock = vi.fn();
			const openMock = vi.fn();
			vi.stubGlobal('open', openMock);

			render(HDHomeRunPlayer, {
				props: {
					...seekableProps,
					allowPopout: true,
					onClose: onCloseMock,
				},
			});

			const popoutBtn = screen.getByRole('button', { name: 'Popout player' });
			expect(popoutBtn).toBeInTheDocument();

			await fireEvent.click(popoutBtn);

			expect(openMock).toHaveBeenCalledWith(
				expect.stringContaining('/player?recording=rec1'),
				'hdhr_popout_player',
				expect.stringContaining('width=960,height=540'),
			);
			expect(onCloseMock).toHaveBeenCalled();
		});

		it('hides the Popout button in the header when allowPopout is false', () => {
			render(HDHomeRunPlayer, {
				props: {
					...seekableProps,
					allowPopout: false,
				},
			});

			expect(screen.queryByRole('button', { name: 'Popout player' })).not.toBeInTheDocument();
		});
	});

	describe('Quick Channel Switcher', () => {
		const drawerChannels = [
			{
				channel_number: '4.1',
				name: 'KDFW',
				guide_number: '4.1',
				guide_name: 'KDFW',
				is_favorite: false,
				enabled: true,
				is_hd: true,
				is_drm: false,
				stream_url: 'http://192.168.1.100:5004/auto/v4.1',
				playback_url: 'http://192.168.1.100:5004/auto/v4.1',
				now: { title: 'Fox News', episode_title: null, start: null, end: null },
				next: null,
			},
			{
				channel_number: '5.1',
				name: 'KXAS',
				guide_number: '5.1',
				guide_name: 'KXAS',
				is_favorite: false,
				enabled: true,
				is_hd: true,
				is_drm: false,
				stream_url: 'http://192.168.1.100:5004/auto/v5.1',
				playback_url: 'http://192.168.1.100:5004/auto/v5.1',
				now: { title: 'Nightly News', episode_title: null, start: null, end: null },
				next: null,
			},
		];

		function liveChannelProps(overrides: Record<string, unknown> = {}) {
			return {
				...props,
				channel: drawerChannels[0],
				channels: drawerChannels,
				...overrides,
			};
		}

		it('hides the channel switcher trigger during recorded playback', () => {
			render(HDHomeRunPlayer, { props: seekableProps });
			expect(screen.queryByRole('button', { name: 'Channels' })).not.toBeInTheDocument();
		});

		it('opens the channel drawer, selects a channel, and calls onChannelChange', async () => {
			const onChannelChangeMock = vi.fn();
			render(HDHomeRunPlayer, { props: liveChannelProps({ onChannelChange: onChannelChangeMock }) });

			const trigger = screen.getByRole('button', { name: 'Channels' });
			await fireEvent.click(trigger);

			expect(screen.getByRole('dialog', { name: 'Channels' })).toBeInTheDocument();
			expect(screen.getByText('Nightly News')).toBeInTheDocument();

			await fireEvent.click(screen.getByText('KXAS'));

			expect(onChannelChangeMock).toHaveBeenCalledWith(drawerChannels[1]);
			expect(screen.queryByRole('dialog', { name: 'Channels' })).not.toBeInTheDocument();
		});

		it('does not call onChannelChange when re-selecting the current channel', async () => {
			const onChannelChangeMock = vi.fn();
			render(HDHomeRunPlayer, { props: liveChannelProps({ onChannelChange: onChannelChangeMock }) });

			await fireEvent.click(screen.getByRole('button', { name: 'Channels' }));
			await fireEvent.click(screen.getByText('KDFW'));

			expect(onChannelChangeMock).not.toHaveBeenCalled();
			expect(screen.queryByRole('dialog', { name: 'Channels' })).not.toBeInTheDocument();
		});

		it('navigates and selects with the keyboard inside the drawer', async () => {
			const onChannelChangeMock = vi.fn();
			render(HDHomeRunPlayer, { props: liveChannelProps({ onChannelChange: onChannelChangeMock }) });

			await fireEvent.click(screen.getByRole('button', { name: 'Channels' }));

			const dialog = screen.getByRole('dialog', { name: 'Channels' });
			await fireEvent.keyDown(dialog, { key: 'ArrowDown' });
			await fireEvent.keyDown(dialog, { key: 'Enter' });

			expect(onChannelChangeMock).toHaveBeenCalledWith(drawerChannels[1]);
		});

		it('closes only the drawer (not the player) on Escape', async () => {
			const onCloseMock = vi.fn();
			render(HDHomeRunPlayer, { props: liveChannelProps({ onClose: onCloseMock }) });

			await fireEvent.click(screen.getByRole('button', { name: 'Channels' }));
			expect(screen.getByRole('dialog', { name: 'Channels' })).toBeInTheDocument();

			await fireEvent.keyDown(window, { key: 'Escape' });

			expect(screen.queryByRole('dialog', { name: 'Channels' })).not.toBeInTheDocument();
			expect(onCloseMock).not.toHaveBeenCalled();
		});

		it('reloads the mpegts stream when zapped to a different channel (regression: title updated but video kept playing the old channel)', async () => {
			const { rerender } = render(HDHomeRunPlayer, {
				props: liveChannelProps({ src: 'https://example.com/stream/4.1' }),
			});

			await vi.waitFor(() => expect(createPlayer).toHaveBeenCalledTimes(1));
			expect(createPlayer).toHaveBeenCalledWith(
				expect.objectContaining({ url: 'https://example.com/stream/4.1' }),
				expect.anything(),
			);
			const firstPlayer = createPlayer.mock.results[0].value;

			// Mirrors what +page.svelte's watchChannel() does on
			// onChannelChange: reassigns props to the new channel while this
			// same component instance (and its <video> element) stays mounted.
			await rerender({
				...liveChannelProps({ channel: drawerChannels[1], src: 'https://example.com/stream/5.1' }),
				title: '5.1 KXAS',
			});

			await vi.waitFor(() => expect(createPlayer).toHaveBeenCalledTimes(2));
			expect(firstPlayer.destroy).toHaveBeenCalled();
			expect(createPlayer).toHaveBeenCalledWith(
				expect.objectContaining({ url: 'https://example.com/stream/5.1' }),
				expect.anything(),
			);
		});
	});

	describe('Commercial Skip', () => {
		it('renders an amber commercial band on the scrub bar and a Skip Commercial button at the right position', async () => {
			hdhomerunRecordingDetail.mockResolvedValue({
				is_in_progress: false,
				duration_seconds: 100,
				video: null,
				audio: [],
				has_captions: false,
				transcode: { transcoding: false, preset: '', preset_label: '', hardware: false },
				commercial_segments: [{ start_seconds: 0, end_seconds: 30 }],
			});

			render(HDHomeRunPlayer, { props: seekableProps });

			const skipBtn = await screen.findByRole('button', { name: 'Skip Commercial' });
			expect(skipBtn).toBeInTheDocument();
		});

		it('seeks to the end of the active commercial segment when Skip Commercial is clicked', async () => {
			hdhomerunRecordingDetail.mockResolvedValue({
				is_in_progress: false,
				duration_seconds: 100,
				video: null,
				audio: [],
				has_captions: false,
				transcode: { transcoding: false, preset: '', preset_label: '', hardware: false },
				commercial_segments: [{ start_seconds: 0, end_seconds: 30 }],
			});
			vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false }));

			render(HDHomeRunPlayer, { props: seekableProps });

			const skipBtn = await screen.findByRole('button', { name: 'Skip Commercial' });
			await fireEvent.click(skipBtn);

			await vi.waitFor(() =>
				expect(hdhomerunRecordingStreamUrl).toHaveBeenCalledWith('/recorded/rec1', {
					start: 30,
					audioIndex: undefined,
					recordingId: 'rec1',
					provider: null,
				}),
			);
		});

		it('does not show the Skip Commercial button outside any commercial segment', async () => {
			hdhomerunRecordingDetail.mockResolvedValue({
				is_in_progress: false,
				duration_seconds: 100,
				video: null,
				audio: [],
				has_captions: false,
				transcode: { transcoding: false, preset: '', preset_label: '', hardware: false },
				commercial_segments: [{ start_seconds: 40, end_seconds: 50 }],
			});

			render(HDHomeRunPlayer, { props: seekableProps });

			await vi.waitFor(() => expect(hdhomerunRecordingDetail).toHaveBeenCalled());
			expect(screen.queryByRole('button', { name: 'Skip Commercial' })).not.toBeInTheDocument();
		});
	});

	describe('Auto-skip Commercials', () => {
		it('leaves the manual Skip Commercial button behavior unaffected when the preference is off', async () => {
			setAutoSkipCommercials(false);
			hdhomerunRecordingDetail.mockResolvedValue({
				is_in_progress: false,
				duration_seconds: 100,
				video: null,
				audio: [],
				has_captions: false,
				transcode: { transcoding: false, preset: '', preset_label: '', hardware: false },
				commercial_segments: [{ start_seconds: 0, end_seconds: 30 }],
			});

			render(HDHomeRunPlayer, { props: seekableProps });

			expect(await screen.findByRole('button', { name: 'Skip Commercial' })).toBeInTheDocument();
			expect(screen.queryByText('Commercial skipped')).not.toBeInTheDocument();
			expect(hdhomerunRecordingStreamUrl).not.toHaveBeenCalledWith('/recorded/rec1', {
				start: 30,
				audioIndex: undefined,
				recordingId: 'rec1',
				provider: null,
			});
		});

		it('auto-seeks past the active segment without a click and shows a self-dismissing pill', async () => {
			vi.useFakeTimers({ shouldAdvanceTime: true });
			setAutoSkipCommercials(true);
			hdhomerunRecordingDetail.mockResolvedValue({
				is_in_progress: false,
				duration_seconds: 100,
				video: null,
				audio: [],
				has_captions: false,
				transcode: { transcoding: false, preset: '', preset_label: '', hardware: false },
				// Doesn't bracket the mount-time position (0) - entering it only
				// once position moves, below, so the component's own initial
				// createPlayerAt() and this test's auto-skip-triggered one never
				// race each other's dynamic import('mpegts.js').
				commercial_segments: [{ start_seconds: 10, end_seconds: 30 }],
			});

			render(HDHomeRunPlayer, { props: seekableProps });
			await vi.waitFor(() =>
				expect(hdhomerunRecordingStreamUrl).toHaveBeenCalledWith('/recorded/rec1', {
					start: 0,
					audioIndex: undefined,
					recordingId: 'rec1',
					provider: null,
				}),
			);

			const video = document.querySelector('video')!;
			Object.defineProperty(video, 'currentTime', { value: 15, configurable: true, writable: true });
			await fireEvent(video, new Event('timeupdate'));

			await vi.waitFor(() =>
				expect(hdhomerunRecordingStreamUrl).toHaveBeenCalledWith('/recorded/rec1', {
					start: 30,
					audioIndex: undefined,
					recordingId: 'rec1',
					provider: null,
				}),
			);
			expect(screen.queryByRole('button', { name: 'Skip Commercial' })).not.toBeInTheDocument();
			expect(await screen.findByText('Commercial skipped')).toBeInTheDocument();

			await vi.advanceTimersByTimeAsync(1_500);
			expect(screen.queryByText('Commercial skipped')).not.toBeInTheDocument();

			vi.useRealTimers();
		});

		it('does not auto-seek a second time while still inside the same (even if re-fetched) segment', async () => {
			vi.useFakeTimers({ shouldAdvanceTime: true });
			setAutoSkipCommercials(true);
			hdhomerunRecordingDetail
				.mockResolvedValueOnce({
					is_in_progress: true,
					duration_seconds: 100,
					video: null,
					audio: [],
					has_captions: false,
					transcode: { transcoding: false, preset: '', preset_label: '', hardware: false },
					// Doesn't bracket the mount-time (live-edge) position of 100 -
					// avoids racing the mount's own createPlayerAt() dynamic import,
					// same as above.
					commercial_segments: [{ start_seconds: 102, end_seconds: 120 }],
				})
				.mockResolvedValue({
					is_in_progress: true,
					duration_seconds: 100,
					video: null,
					audio: [],
					has_captions: false,
					transcode: { transcoding: false, preset: '', preset_label: '', hardware: false },
					// Re-detection widens the same segment's end on the next poll -
					// the guard (keyed on the segment's start_seconds) must still
					// suppress a re-fire even though the segment object changed.
					commercial_segments: [{ start_seconds: 102, end_seconds: 140 }],
				});

			render(HDHomeRunPlayer, { props: seekableProps });
			await vi.waitFor(() => expect(hdhomerunRecordingStreamUrl).toHaveBeenCalledTimes(1));

			const video = document.querySelector('video')!;
			Object.defineProperty(video, 'currentTime', { value: 5, configurable: true, writable: true });
			await fireEvent(video, new Event('timeupdate'));

			// Live-edge position (100) + the 5s bump above lands at 105, inside
			// [102, 120) - triggers the first (and only expected) auto-skip. Its
			// seekTo(120) clamps back to duration (100), since it can't seek
			// past the end.
			await vi.waitFor(() => expect(hdhomerunRecordingStreamUrl).toHaveBeenCalledTimes(2));
			expect(await screen.findByText('Commercial skipped')).toBeInTheDocument();

			// Advance past the 5s detail-poll interval so loadDetail() re-fetches
			// the widened segment list for the same, still-in-progress recording.
			await vi.advanceTimersByTimeAsync(5_000);
			await vi.waitFor(() => expect(hdhomerunRecordingDetail).toHaveBeenCalledTimes(2));

			expect(hdhomerunRecordingStreamUrl).toHaveBeenCalledTimes(2);

			vi.useRealTimers();
		});

		it('resets the guard and auto-skips again once a genuinely new recording loads', async () => {
			setAutoSkipCommercials(true);
			hdhomerunRecordingDetail.mockResolvedValueOnce({
				is_in_progress: false,
				duration_seconds: 100,
				video: null,
				audio: [],
				has_captions: false,
				transcode: { transcoding: false, preset: '', preset_label: '', hardware: false },
				// Doesn't bracket the mount-time position (0) - see the race-avoidance
				// note on the earlier auto-skip tests above.
				commercial_segments: [{ start_seconds: 10, end_seconds: 30 }],
			});

			const { rerender } = render(HDHomeRunPlayer, { props: seekableProps });
			await vi.waitFor(() =>
				expect(hdhomerunRecordingStreamUrl).toHaveBeenCalledWith('/recorded/rec1', {
					start: 0,
					audioIndex: undefined,
					recordingId: 'rec1',
					provider: null,
				}),
			);

			let video = document.querySelector('video')!;
			Object.defineProperty(video, 'currentTime', { value: 15, configurable: true, writable: true });
			await fireEvent(video, new Event('timeupdate'));

			await vi.waitFor(() =>
				expect(hdhomerunRecordingStreamUrl).toHaveBeenCalledWith('/recorded/rec1', {
					start: 30,
					audioIndex: undefined,
					recordingId: 'rec1',
					provider: null,
				}),
			);

			hdhomerunRecordingDetail.mockResolvedValueOnce({
				is_in_progress: false,
				duration_seconds: 100,
				video: null,
				audio: [],
				has_captions: false,
				transcode: { transcoding: false, preset: '', preset_label: '', hardware: false },
				commercial_segments: [{ start_seconds: 10, end_seconds: 20 }],
			});

			await rerender({
				...seekableProps,
				playUrl: '/recorded/rec2',
				recordingId: 'rec2',
				title: 'Another Finished Show',
			});

			await vi.waitFor(() =>
				expect(hdhomerunRecordingStreamUrl).toHaveBeenCalledWith('/recorded/rec2', {
					start: 0,
					audioIndex: undefined,
					recordingId: 'rec2',
					provider: null,
				}),
			);

			// The remount resets videoCurrentTime/baseOffsetSeconds to 0, so the
			// new recording's segment (which also doesn't bracket 0) needs its
			// own timeupdate nudge before the just-reset guard can be exercised.
			video = document.querySelector('video')!;
			Object.defineProperty(video, 'currentTime', { value: 15, configurable: true, writable: true });
			await fireEvent(video, new Event('timeupdate'));

			await vi.waitFor(() =>
				expect(hdhomerunRecordingStreamUrl).toHaveBeenCalledWith('/recorded/rec2', {
					start: 20,
					audioIndex: undefined,
					recordingId: 'rec2',
					provider: null,
				}),
			);
		});
	});

	describe('Auto quality adjustment', () => {
		function mockDetailWithSourceHeight(height: number | null) {
			hdhomerunRecordingDetail.mockResolvedValue({
				is_in_progress: false,
				duration_seconds: 1200,
				video: height === null ? null : { width: Math.round((height * 16) / 9), height, fps: 30, codec: 'h264' },
				audio: [],
				has_captions: false,
				transcode: { transcoding: true, preset: 'software', preset_label: 'Software (libx264)', hardware: false },
			});
		}

		// buildStreamUrl() in the component omits `quality` entirely for "high"
		// (the undefined branch), so a defined value here always means a
		// downgrade actually landed on a lower tier.
		function lastRequestedQuality(): string | undefined {
			const calls = hdhomerunRecordingStreamUrl.mock.calls;
			return (calls[calls.length - 1]?.[1] as { quality?: string } | undefined)?.quality;
		}

		it('does not downgrade a naturally low-bitrate 480p recording over several minutes on a fine connection (regression: comparing delivered throughput against a fixed absolute target misread low-complexity content as a struggling network)', async () => {
			vi.useFakeTimers({ shouldAdvanceTime: true });
			mockDetailWithSourceHeight(480);

			render(HDHomeRunPlayer, { props: seekableProps });
			await vi.waitFor(() => expect(createPlayer).toHaveBeenCalledTimes(1));

			// 1.5 Mbps is a realistic native encode rate for 480p content - well
			// under the "high" tier's 5.0 Mbps target, but perfectly steady.
			// There's no real network problem here.
			setMeasuredSpeedMbps(1.5);
			for (let i = 0; i < 12; i++) {
				await vi.advanceTimersByTimeAsync(5_000);
			}

			expect(createPlayer).toHaveBeenCalledTimes(1);
			expect(screen.queryByText(/Reduced quality/i)).not.toBeInTheDocument();

			vi.useRealTimers();
		});

		it('skips both the upscale-only "medium" (720p) and no-op "low" (480p) tiers when downgrading an exactly-480p source, landing on "minimal" instead (regression: tier-stepping ignored the source resolution)', async () => {
			vi.useFakeTimers({ shouldAdvanceTime: true });
			mockDetailWithSourceHeight(480);

			render(HDHomeRunPlayer, { props: seekableProps });
			await vi.waitFor(() => expect(createPlayer).toHaveBeenCalledTimes(1));

			// A genuine throughput drop alone isn't enough to downgrade anymore -
			// also simulate the buffer actually draining in step with it (see
			// isBufferDraining in the component), since that's the real gate now.
			const video = document.querySelector('video')!;
			const bufferedAheadRef = { current: 15 };
			mockBufferedAheadSeconds(video, bufferedAheadRef);

			// Build a steady baseline well below the "high" tier's target (so the
			// absolute-target comparison is never trusted - see
			// BASELINE_NEAR_TARGET_RATIO in the component), then force a genuine
			// >50% drop from that baseline.
			setMeasuredSpeedMbps(2.0);
			for (let i = 0; i < 4; i++) {
				await vi.advanceTimersByTimeAsync(5_000);
			}
			setMeasuredSpeedMbps(0.5);
			const drainSchedule = [9, 6, 3];
			for (let i = 0; i < 3; i++) {
				bufferedAheadRef.current = drainSchedule[i];
				await vi.advanceTimersByTimeAsync(5_000);
			}

			await vi.waitFor(() => expect(createPlayer).toHaveBeenCalledTimes(2));
			// "low" rescales to 480p - a no-op for this exactly-480p source - and
			// "medium" rescales to 720p - an upscale - so both are collapsed out
			// of the ladder, leaving "minimal" as the only real step down.
			expect(lastRequestedQuality()).toBe('minimal');
			expect(await screen.findByText(/Reduced quality/i)).toBeInTheDocument();

			vi.useRealTimers();
		});

		it('still downgrades a full-resolution (1080p) source on a genuine severe throughput drop (non-regression: the resolution-aware ladder must not suppress real degradation)', async () => {
			vi.useFakeTimers({ shouldAdvanceTime: true });
			mockDetailWithSourceHeight(1080);

			render(HDHomeRunPlayer, { props: seekableProps });
			await vi.waitFor(() => expect(createPlayer).toHaveBeenCalledTimes(1));

			// Also simulate the buffer genuinely draining in step with the
			// throughput collapse below - see isBufferDraining in the component,
			// the actual gate a downgrade now requires.
			const video = document.querySelector('video')!;
			const bufferedAheadRef = { current: 15 };
			mockBufferedAheadSeconds(video, bufferedAheadRef);
			const drainSchedule = [9, 6, 3];

			// Baseline comfortably above the "high" tier's target (safe, no
			// downgrade), then a severe, sustained drop representing a real
			// network collapse.
			setMeasuredSpeedMbps(6.5);
			for (let i = 0; i < 4; i++) {
				await vi.advanceTimersByTimeAsync(5_000);
			}
			setMeasuredSpeedMbps(0.1);
			// Stop as soon as the downgrade lands, so the "Reduced quality" toast
			// (auto-dismissed after 5s) is still checked within its own window -
			// not after however many more ticks it took to loop out.
			for (let i = 0; i < 10 && createPlayer.mock.calls.length < 2; i++) {
				bufferedAheadRef.current = drainSchedule[Math.min(i, drainSchedule.length - 1)];
				await vi.advanceTimersByTimeAsync(5_000);
			}

			expect(createPlayer.mock.calls.length).toBeGreaterThan(1);
			expect(['medium', 'low', 'minimal']).toContain(lastRequestedQuality());
			expect(await screen.findByText(/Reduced quality/i)).toBeInTheDocument();

			vi.useRealTimers();
		});

		it('does not downgrade on a severe measured-throughput drop when the buffer stays healthy and stable (regression: the actual reported bug - a fast LAN reads a low byte-arrival-rate for ordinary live content as a struggling network, even though nothing is draining)', async () => {
			vi.useFakeTimers({ shouldAdvanceTime: true });
			mockDetailWithSourceHeight(1080);

			render(HDHomeRunPlayer, { props: seekableProps });
			await vi.waitFor(() => expect(createPlayer).toHaveBeenCalledTimes(1));

			// Buffer stays large and flat throughout - direct, content-agnostic
			// proof the network is keeping up, regardless of what the measured
			// byte-rate below looks like.
			const video = document.querySelector('video')!;
			mockBufferedAheadSeconds(video, { current: 20 });

			setMeasuredSpeedMbps(6.5);
			for (let i = 0; i < 4; i++) {
				await vi.advanceTimersByTimeAsync(5_000);
			}
			// A severe, sustained drop in measured throughput alone - on its own
			// this used to trigger a downgrade; it must not here, since the
			// buffer never shows any sign of actually losing ground.
			setMeasuredSpeedMbps(0.1);
			for (let i = 0; i < 10; i++) {
				await vi.advanceTimersByTimeAsync(5_000);
			}

			expect(createPlayer).toHaveBeenCalledTimes(1);
			expect(screen.queryByText(/Reduced quality/i)).not.toBeInTheDocument();

			vi.useRealTimers();
		});
	});
});
