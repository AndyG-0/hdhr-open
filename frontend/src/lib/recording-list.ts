import type { HDHomeRunRecording } from '#lib/api.ts';

// Keeps the first entry per recording_id (entries without one are kept):
// the grids are keyed on recording_id, and a duplicate key crashes them.
export function dedupeById(recordings: HDHomeRunRecording[]): HDHomeRunRecording[] {
	const seen = new Set<string>();
	return recordings.filter((r) => {
		if (r.recording_id == null) return true;
		if (seen.has(r.recording_id)) return false;
		seen.add(r.recording_id);
		return true;
	});
}

export interface SplitRecordings {
	inProgress: HDHomeRunRecording[];
	finished: HDHomeRunRecording[];
}

export function splitByProgress(recordings: HDHomeRunRecording[], nowSeconds: number): SplitRecordings {
	return {
		inProgress: recordings.filter((r) => r.record_end === null || r.record_end > nowSeconds),
		finished: recordings.filter((r) => r.record_end !== null && r.record_end <= nowSeconds),
	};
}

export function recordingPlayUrl(recording: HDHomeRunRecording) {
	let playUrl = recording.play_url;
	if (!playUrl && recording.recording_id) {
		playUrl = `/recorded/${recording.recording_id}`;
	}
	if (!playUrl && recording.channel_number) {
		playUrl = `/auto/v${recording.channel_number}`;
	}
	return playUrl;
}

export function recordingTitle(recording: HDHomeRunRecording): string {
	return recording.episode_title ? `${recording.title} - ${recording.episode_title}` : recording.title;
}
