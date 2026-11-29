import { describe, expect, it } from 'vitest';
import type { HDHomeRunRecording } from '#lib/api.ts';
import { dedupeById, recordingPlayUrl, recordingTitle, splitByProgress } from './recording-list';

function rec(fields: Partial<HDHomeRunRecording>): HDHomeRunRecording {
	return { title: 'Show', record_end: null, ...fields } as HDHomeRunRecording;
}

describe('dedupeById', () => {
	it('keeps the first of each id and everything without one', () => {
		const result = dedupeById([
			rec({ recording_id: 'a', title: 'first' }),
			rec({ recording_id: 'a', title: 'second' }),
			rec({ title: 'x' }),
			rec({ title: 'y' }),
		]);
		expect(result.map((r) => r.title)).toEqual(['first', 'x', 'y']);
	});
});

describe('splitByProgress', () => {
	it('treats no end, or an end still to come, as in progress', () => {
		const { inProgress, finished } = splitByProgress(
			[rec({ title: 'open' }), rec({ title: 'later', record_end: 101 }), rec({ title: 'done', record_end: 100 })],
			100,
		);
		expect(inProgress.map((r) => r.title)).toEqual(['open', 'later']);
		expect(finished.map((r) => r.title)).toEqual(['done']);
	});
});

describe('recordingPlayUrl', () => {
	it('falls back from the play URL to the recording, then to the channel', () => {
		expect(recordingPlayUrl(rec({ play_url: '/p', recording_id: 'a' }))).toBe('/p');
		expect(recordingPlayUrl(rec({ recording_id: 'a', channel_number: '4.1' }))).toBe('/recorded/a');
		expect(recordingPlayUrl(rec({ channel_number: '4.1' }))).toBe('/auto/v4.1');
		expect(recordingPlayUrl(rec({}))).toBeFalsy();
	});
});

describe('recordingTitle', () => {
	it('adds the episode when there is one', () => {
		expect(recordingTitle(rec({ episode_title: 'Pilot' }))).toBe('Show - Pilot');
		expect(recordingTitle(rec({}))).toBe('Show');
	});
});
