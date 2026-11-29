import type { CommercialSegment } from '#lib/api.ts';
import type { CaptionCue } from '#lib/vtt-parser.ts';

export function formatAgo(seconds: number): string {
	if (seconds < 60) return `${Math.max(0, Math.round(seconds))}s`;
	const minutes = Math.round(seconds / 60);
	return `${minutes}m`;
}

export function formatTime(seconds: number): string {
	if (isNaN(seconds) || seconds < 0) return '0:00';
	const m = Math.floor(seconds / 60);
	const s = Math.floor(seconds % 60);
	const h = Math.floor(m / 60);
	const remM = m % 60;
	if (h > 0) {
		return `${h}:${remM.toString().padStart(2, '0')}:${s.toString().padStart(2, '0')}`;
	}
	return `${m}:${s.toString().padStart(2, '0')}`;
}

export function commercialSegmentAt(segments: CommercialSegment[], position: number): CommercialSegment | null {
	for (const segment of segments) {
		if (position >= segment.start_seconds && position < segment.end_seconds) {
			return segment;
		}
	}
	return null;
}

/** The non-empty lines of every cue on screen at `position`. */
export function captionLinesAt(cues: CaptionCue[], position: number): string[] {
	const active = cues.filter((cue) => {
		const start = cue.displayStart ?? cue.start;
		const end = cue.displayEnd ?? cue.end;
		return position >= start && position <= end;
	});
	const lines: string[] = [];
	for (const cue of active) {
		for (const line of cue.text.split('\n')) {
			if (line.length > 0) lines.push(line);
		}
	}
	return lines;
}
