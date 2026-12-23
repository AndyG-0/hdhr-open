import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest';
import { flushSync } from 'svelte';
import { get } from 'svelte/store';

vi.mock('#lib/api.ts', () => ({
	api: { heartbeatWatch: vi.fn().mockResolvedValue(undefined), stopWatch: vi.fn() },
}));

vi.mock('#lib/cast/cast-loader.ts', () => ({
	getActiveCastSessionId: () => null,
	endCastSession: vi.fn(),
	setActiveCastSessionId: vi.fn(),
}));

import { playback, startPlayback, stopPlayback, type PlaybackContext } from './playback';
import { useOwnedPlaybackContext } from './use-owned-playback-context.svelte';

const context = (overrides: Partial<PlaybackContext> = {}): PlaybackContext => ({
	channels: [],
	favoriteChannels: new Set<string>(),
	recordingRules: [],
	pendingRuleIds: new Set<string>(),
	officialDvrActive: false,
	recordingLoading: null,
	...overrides,
});

const media = { title: 'Show', url: 'https://example.com/stream', seekable: false };

describe('useOwnedPlaybackContext', () => {
	let cleanup: (() => void) | null = null;

	// Runs the hook inside a standalone effect root, as a component would.
	function mount(pathname: string | (() => string), build: () => PlaybackContext) {
		cleanup = $effect.root(() => {
			useOwnedPlaybackContext(pathname, build);
		});
		flushSync();
	}

	beforeEach(() => {
		stopPlayback();
	});

	afterEach(() => {
		cleanup?.();
		cleanup = null;
		stopPlayback();
	});

	it('pushes the page context when the page started playback', () => {
		startPlayback(media, '/recordings', context());
		mount('/recordings', () => context({ recordingLoading: 'rec-123' }));
		expect(get(playback).context?.recordingLoading).toBe('rec-123');
	});

	it('leaves the context alone when another page started playback', () => {
		startPlayback(media, '/', context());
		mount('/recordings', () => context({ recordingLoading: 'rec-456' }));
		expect(get(playback).context?.recordingLoading).toBeNull();
	});

	it('re-pushes when reactive state read by buildContext changes', () => {
		startPlayback(media, '/', context());
		let loading = $state<string | null>('rule-1');
		mount(
			() => '/',
			() => context({ recordingLoading: loading }),
		);
		expect(get(playback).context?.recordingLoading).toBe('rule-1');

		loading = 'rule-2';
		flushSync();
		expect(get(playback).context?.recordingLoading).toBe('rule-2');
	});
});
