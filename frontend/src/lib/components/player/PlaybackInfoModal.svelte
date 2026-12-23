<script lang="ts">
	import { _ } from 'svelte-i18n';
	import type { HDHomeRunRecordingAudioInfo, HDHomeRunTranscodeInfo } from '#lib/api.ts';
	import type { AutoTier, QualityAdjustment } from '#lib/quality-controller.ts';
	import type { QualityPreference } from '#lib/quality-preference.ts';
	import { formatAgo, formatTime } from '#lib/player-helpers.ts';

	interface VideoInfo {
		codec: string | null;
		width: number | null;
		height: number | null;
		fps: number | null;
	}

	interface Props {
		transcodeInfo: HDHomeRunTranscodeInfo | null;
		seekable: boolean;
		quality: QualityPreference;
		autoEffectiveTier: AutoTier;
		lastQualityAdjustment: QualityAdjustment | null;
		measuredSpeedMbps: number | null;
		isInProgress: boolean;
		videoInfo: VideoInfo | null;
		audioTracks: HDHomeRunRecordingAudioInfo[];
		actualMediaInfo: (VideoInfo & { audioCodec: string | null }) | null;
		decodedFrames: number | null;
		droppedFrames: number | null;
		duration: number | null;
		onClose: () => void;
	}

	let {
		transcodeInfo,
		seekable,
		quality,
		autoEffectiveTier,
		lastQualityAdjustment,
		measuredSpeedMbps,
		isInProgress,
		videoInfo,
		audioTracks,
		actualMediaInfo,
		decodedFrames,
		droppedFrames,
		duration,
		onClose,
	}: Props = $props();
</script>

<div class="info-overlay-modal" role="dialog" aria-label={$_('player.playback_info', { default: 'Playback Info' })}>
	<div class="info-card">
		<div class="info-header">
			<h3>{$_('player.playback_info', { default: 'Playback Info' })}</h3>
			<button type="button" class="info-close" onclick={onClose}>✕</button>
		</div>
		<div class="info-body">
			<div class="info-row">
				<span class="label">{$_('player.container', { default: 'Container' })}:</span>
				<span class="value uppercase">MPEG-TS</span>
			</div>
			{#if transcodeInfo}
				<div class="info-row">
					<span class="label">{$_('player.transcoding', { default: 'Transcoding' })}:</span>
					<span class="value">
						{#if transcodeInfo.transcoding}
							{$_('player.transcoding_via', {
								values: { preset: transcodeInfo.preset_label },
								default: `Transcoding (${transcodeInfo.preset_label})`,
							})}
							{#if transcodeInfo.hardware}<span class="hw-badge">HW</span>{/if}
						{:else}
							{$_('player.direct_passthrough', { default: 'Direct Passthrough' })}
						{/if}
					</span>
				</div>
			{/if}
			{#if seekable}
				<div class="info-row">
					<span class="label">{$_('player.quality', { default: 'Quality' })}:</span>
					<span class="value uppercase">
						{#if quality === 'auto'}
							{$_('player.quality_auto_at', {
								values: { tier: autoEffectiveTier },
								default: `Auto (${autoEffectiveTier})`,
							})}
						{:else}
							{quality}
						{/if}
					</span>
				</div>
				{#if quality === 'auto' && lastQualityAdjustment}
					<div class="info-row">
						<span class="label">{$_('player.quality_last_change', { default: 'Last change' })}:</span>
						<span class="value">
							{#if lastQualityAdjustment.direction === 'down'}
								{lastQualityAdjustment.reason === 'stalling'
									? $_('player.quality_reason_stalling', {
											values: { tier: lastQualityAdjustment.tier },
											default: `Reduced to ${lastQualityAdjustment.tier} after repeated stalls`,
										})
									: $_('player.quality_reason_throughput', {
											values: { tier: lastQualityAdjustment.tier },
											default: `Reduced to ${lastQualityAdjustment.tier} - network throughput too low`,
										})}
							{:else}
								{$_('player.quality_reason_recovered', {
									values: { tier: lastQualityAdjustment.tier },
									default: `Increased to ${lastQualityAdjustment.tier} - network improved`,
								})}
							{/if}
							· {formatAgo((Date.now() - lastQualityAdjustment.at) / 1000)}
							{$_('player.ago', { default: 'ago' })}
						</span>
					</div>
				{/if}
				{#if measuredSpeedMbps !== null}
					<div class="info-row">
						<span class="label">{$_('player.network_speed', { default: 'Network Speed' })}:</span>
						<span class="value">{measuredSpeedMbps.toFixed(1)} Mbps</span>
					</div>
				{/if}
			{/if}
			{#if isInProgress && !videoInfo && audioTracks.length === 0}
				<div class="info-row">
					<span class="value">{$_('player.analyzing_stream', { default: 'Analyzing stream…' })}</span>
				</div>
			{/if}
			{#if actualMediaInfo}
				<div class="info-section-heading">{$_('player.playing_now', { default: 'Playing Now (Actual)' })}</div>
				<div class="info-row">
					<span class="label">Codec:</span>
					<span class="value uppercase">{actualMediaInfo.codec ?? $_('common.unknown', { default: 'Unknown' })}</span>
				</div>
				{#if actualMediaInfo.width && actualMediaInfo.height}
					<div class="info-row">
						<span class="label">{$_('player.resolution', { default: 'Resolution' })}:</span>
						<span class="value">{actualMediaInfo.width}×{actualMediaInfo.height}</span>
					</div>
				{/if}
				{#if actualMediaInfo.fps}
					<div class="info-row">
						<span class="label">Framerate:</span>
						<span class="value">{actualMediaInfo.fps} fps</span>
					</div>
				{/if}
				{#if actualMediaInfo.audioCodec}
					<div class="info-row">
						<span class="label">{$_('player.audio_codec', { default: 'Audio Codec' })}:</span>
						<span class="value uppercase">{actualMediaInfo.audioCodec}</span>
					</div>
				{/if}
				{#if decodedFrames !== null}
					<div class="info-row">
						<span class="label">{$_('player.dropped_frames', { default: 'Dropped Frames' })}:</span>
						<span class="value">{droppedFrames ?? 0} / {decodedFrames}</span>
					</div>
				{/if}
			{/if}
			{#if videoInfo}
				<div class="info-section-heading">{$_('player.source_video', { default: 'Source (Original)' })}</div>
				<div class="info-row">
					<span class="label">Codec:</span>
					<span class="value uppercase">{videoInfo.codec ?? $_('common.unknown', { default: 'Unknown' })}</span>
				</div>
				{#if videoInfo.width && videoInfo.height}
					<div class="info-row">
						<span class="label">{$_('player.resolution', { default: 'Resolution' })}:</span>
						<span class="value">{videoInfo.width}×{videoInfo.height}</span>
					</div>
				{/if}
				{#if videoInfo.fps}
					<div class="info-row">
						<span class="label">Framerate:</span>
						<span class="value">{videoInfo.fps} fps</span>
					</div>
				{/if}
			{/if}
			{#if audioTracks.length > 0}
				<div class="info-section-heading">{$_('player.audio', { default: 'Audio' })}</div>
				{#each audioTracks as track (track.index)}
					<div class="info-row">
						<span class="label">Track {track.index + 1}:</span>
						<span class="value uppercase">
							{track.codec ?? $_('common.unknown', { default: 'Unknown' })} · {track.channels ?? '?'}ch
						</span>
					</div>
				{/each}
			{/if}
			<div class="info-row">
				<span class="label">{$_('player.duration', { default: 'Duration' })}:</span>
				<span class="value">
					{duration !== null ? formatTime(duration) : $_('common.unknown', { default: 'Live / Unknown' })}
				</span>
			</div>
		</div>
	</div>
</div>

<style>
	.info-overlay-modal {
		position: absolute;
		inset: 0;
		z-index: 160;
		background: rgba(0, 0, 0, 0.65);
		backdrop-filter: blur(6px);
		display: flex;
		align-items: center;
		justify-content: center;
		padding: 1rem;
	}

	.info-card {
		background: rgba(28, 28, 34, 0.96);
		border: 1px solid rgba(255, 255, 255, 0.2);
		border-radius: 0.75rem;
		width: 100%;
		max-width: 24rem;
		padding: 1.25rem;
		color: #fff;
		box-shadow: 0 12px 32px rgba(0, 0, 0, 0.7);
	}

	.info-header {
		display: flex;
		align-items: center;
		justify-content: space-between;
		margin-bottom: 1rem;
	}

	.info-header h3 {
		margin: 0;
		font-size: 1.1rem;
	}

	.info-close {
		background: none;
		border: none;
		color: rgba(255, 255, 255, 0.6);
		font-size: 1.1rem;
		cursor: pointer;
	}

	.info-close:hover {
		color: #ffffff;
	}

	.info-body {
		display: flex;
		flex-direction: column;
		gap: 0.4rem;
		font-size: 0.9rem;
	}

	.info-section-heading {
		font-size: 0.75rem;
		font-weight: 600;
		text-transform: uppercase;
		color: #38bdf8;
		margin-top: 0.6rem;
		margin-bottom: 0.2rem;
		border-bottom: 1px solid rgba(255, 255, 255, 0.1);
		padding-bottom: 0.2rem;
	}

	.info-row {
		display: flex;
		justify-content: space-between;
		gap: 1rem;
	}

	.info-row .label {
		color: rgba(255, 255, 255, 0.6);
	}

	.info-row .value {
		font-weight: 500;
		text-align: right;
	}

	.uppercase {
		text-transform: uppercase;
	}

	.hw-badge {
		display: inline-block;
		margin-left: 0.4rem;
		padding: 0.05rem 0.35rem;
		font-size: 0.65rem;
		font-weight: 700;
		border-radius: 3px;
		background: rgba(56, 189, 248, 0.2);
		color: #38bdf8;
	}
</style>
