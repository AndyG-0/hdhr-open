import type { HDHomeRunChannel, HDHomeRunGuideEntry } from '#lib/api.ts';

export interface SearchResultItem {
	channel: HDHomeRunChannel;
	airing: HDHomeRunGuideEntry;
	isLive: boolean;
	isRecording: boolean;
	isPending: boolean;
}

export function isAiringMatch(airing: HDHomeRunGuideEntry, channel: HDHomeRunChannel, q: string): boolean {
	if (!q) return false;
	if (airing.title?.toLowerCase().includes(q)) return true;
	if (airing.episode_title?.toLowerCase().includes(q)) return true;
	if (airing.synopsis?.toLowerCase().includes(q)) return true;
	if (channel.name?.toLowerCase().includes(q)) return true;
	if (channel.channel_number?.toLowerCase().includes(q)) return true;
	return false;
}
