<script lang="ts">
	import { onMount } from 'svelte';
	import { _ } from 'svelte-i18n';
	import { api, type RecordingTrimStatus } from '#lib/api.ts';
	import { formatTime } from '#lib/player-helpers.ts';

	interface Props {
		recordingId: string;
		position: number;
		duration: number | null;
		visible?: boolean;
		// The recording's file has changed, and has to be loaded again.
		onReplaced: () => void;
		onClose: () => void;
	}

	let { recordingId, position, duration, visible = true, onReplaced, onClose }: Props = $props();

	const POLL_INTERVAL_MS = 2_000;
	// What the server asks for.
	const MIN_LENGTH_SECONDS = 5;

	let trim = $state<RecordingTrimStatus | null>(null);
	let start = $state(0);
	// null is the end of the recording.
	let end = $state<number | null>(null);
	let suggested = $state(false);
	let busy = $state(false);
	let confirmingDiscard = $state(false);
	let confirmingRemoval = $state(false);
	let acknowledged = $state(false);
	let error = $state<string | null>(null);
	let pollTimer: ReturnType<typeof setTimeout> | undefined;
	let destroyed = false;

	const total = $derived(duration ?? trim?.duration_seconds ?? null);
	const effectiveEnd = $derived(end ?? total);
	const length = $derived(effectiveEnd === null ? null : effectiveEnd - start);
	const canSave = $derived(
		length !== null && total !== null && length >= MIN_LENGTH_SECONDS && length <= total - 1 && !busy,
	);

	function message(err: unknown): string {
		return err instanceof Error ? err.message : String(err);
	}

	function gigabytes(bytes: number | null): string {
		return `${((bytes ?? 0) / 1_000_000_000).toFixed(1)} GB`;
	}

	function schedulePoll() {
		clearTimeout(pollTimer);
		if (!destroyed) pollTimer = setTimeout(load, POLL_INTERVAL_MS);
	}

	function apply(next: RecordingTrimStatus) {
		const wasRunning = trim?.state === 'running';
		trim = next;
		if (next.state === 'running') schedulePoll();
		else if (wasRunning && next.state === 'idle') onReplaced();
	}

	async function load() {
		const first = trim === null;
		try {
			const next = await api.getRecordingTrim(recordingId);
			if (destroyed) return;
			error = null;
			apply(next);
			if (first && next.suggested_end_seconds !== null && !next.has_original) {
				end = next.suggested_end_seconds;
				suggested = true;
			}
		} catch (err) {
			if (destroyed) return;
			error = message(err);
			// It may only be the connection.
			if (trim?.state === 'running') schedulePoll();
		}
	}

	async function act(call: () => Promise<RecordingTrimStatus>, replaces = false) {
		busy = true;
		error = null;
		try {
			const next = await call();
			if (destroyed) return;
			start = 0;
			end = null;
			suggested = false;
			apply(next);
			if (replaces) onReplaced();
		} catch (err) {
			if (!destroyed) error = message(err);
		} finally {
			busy = false;
			confirmingDiscard = false;
			confirmingRemoval = false;
			acknowledged = false;
		}
	}

	function removeCommercials() {
		if (!acknowledged) return;
		act(() => api.removeRecordingCommercials(recordingId));
	}

	function deletionDate(seconds: number): string {
		return new Date(seconds * 1000).toLocaleDateString();
	}

	function save() {
		if (!canSave || effectiveEnd === null) return;
		const range = { start_seconds: start, end_seconds: effectiveEnd };
		act(() => api.startRecordingTrim(recordingId, range));
	}

	// The player takes Space and Enter for itself otherwise.
	function keepKeys(e: KeyboardEvent) {
		if (e.key === ' ' || e.key === 'Enter') e.stopPropagation();
	}

	onMount(() => {
		load();
		return () => {
			destroyed = true;
			clearTimeout(pollTimer);
		};
	});
</script>

{#if visible}
	<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
	<div class="trim-panel" role="group" aria-label={$_('player.trim.title')} onkeydown={keepKeys}>
		<div class="header">
			<span class="title">{$_('player.trim.title')}</span>
			<button type="button" class="close" aria-label={$_('common.close')} onclick={onClose}>✕</button>
		</div>

		{#if error ?? trim?.error}
			<p class="error" role="alert">{error ?? trim?.error}</p>
		{/if}

		{#if trim?.state === 'running'}
			<p role="status">
				{$_(trim.operation === 'remove_commercials' ? 'player.trim.removing' : 'player.trim.running', {
					values: { percent: Math.round((trim.progress ?? 0) * 100) },
				})}
			</p>
			<p class="note">{$_('player.trim.running_note')}</p>
		{:else if trim?.has_original}
			<p>
				{$_('player.trim.original_kept', {
					values: { size: gigabytes(trim.original_size_bytes), trimmed: gigabytes(trim.file_size_bytes) },
				})}
				{#if trim.original_kept_until}
					{$_('player.trim.kept_until', { values: { date: deletionDate(trim.original_kept_until) } })}
				{/if}
			</p>
			{#if confirmingDiscard}
				<p>{$_('player.trim.discard_confirm')}</p>
				<div class="actions">
					<button
						type="button"
						class="danger"
						disabled={busy}
						onclick={() => act(() => api.discardRecordingOriginal(recordingId))}
					>
						{$_('player.trim.discard')}
					</button>
					<button type="button" disabled={busy} onclick={() => (confirmingDiscard = false)}>
						{$_('common.cancel')}
					</button>
				</div>
			{:else}
				<div class="actions">
					<button type="button" disabled={busy} onclick={onClose}>{$_('player.trim.keep')}</button>
					<button type="button" disabled={busy} onclick={() => (confirmingDiscard = true)}>
						{$_('player.trim.discard')}
					</button>
					<button
						type="button"
						disabled={busy}
						onclick={() => act(() => api.restoreRecordingOriginal(recordingId), true)}
					>
						{$_('player.trim.restore')}
					</button>
				</div>
			{/if}
		{:else if trim && confirmingRemoval}
			<p class="title">{$_('player.trim.remove_commercials_title')}</p>
			<p>{$_('player.trim.remove_commercials_warning')}</p>
			<p>
				{trim.original_retention_days
					? $_('player.trim.retention_days', { values: { days: trim.original_retention_days } })
					: $_('player.trim.retention_forever')}
			</p>
			<label class="acknowledge">
				<input type="checkbox" bind:checked={acknowledged} />
				{$_('player.trim.remove_commercials_acknowledge')}
			</label>
			<div class="actions">
				<button type="button" class="danger" disabled={!acknowledged || busy} onclick={removeCommercials}>
					{$_('player.trim.remove_commercials_confirm')}
				</button>
				<button
					type="button"
					disabled={busy}
					onclick={() => {
						confirmingRemoval = false;
						acknowledged = false;
					}}
				>
					{$_('common.cancel')}
				</button>
			</div>
		{:else if trim}
			<div class="actions">
				<button type="button" onclick={() => (start = position)}>{$_('player.trim.start_here')}</button>
				<button
					type="button"
					onclick={() => {
						end = position;
						suggested = false;
					}}
				>
					{$_('player.trim.end_here')}
				</button>
				<button type="button" class="primary" disabled={!canSave} onclick={save}>
					{$_('player.trim.save')}
				</button>
			</div>
			<p>
				{formatTime(start)} – {effectiveEnd === null ? '–' : formatTime(effectiveEnd)}
				{#if length !== null && length >= 0}
					· {$_('player.trim.new_length', { values: { length: formatTime(length) } })}
				{/if}
			</p>
			{#if length !== null && length < MIN_LENGTH_SECONDS}
				<p class="error">{$_('player.trim.end_before_start')}</p>
			{/if}
			{#if suggested}<p class="note">{$_('player.trim.suggested')}</p>{/if}
			<p class="note">{$_('player.trim.hint')}</p>
			{#if trim.has_commercials}
				<div class="actions">
					<button type="button" onclick={() => (confirmingRemoval = true)}>
						{$_('player.trim.remove_commercials')}
					</button>
				</div>
			{/if}
		{:else if !error}
			<p>{$_('common.loading')}</p>
		{/if}
	</div>
{/if}

<style>
	.trim-panel {
		position: absolute;
		bottom: 7rem;
		left: 50%;
		transform: translateX(-50%);
		z-index: 120;
		width: min(26rem, calc(100vw - 1.5rem));
		box-sizing: border-box;
		padding: 0.75rem 0.9rem;
		background: rgba(22, 22, 26, 0.96);
		border: 1px solid rgba(255, 255, 255, 0.18);
		border-radius: 0.75rem;
		box-shadow: 0 12px 36px rgba(0, 0, 0, 0.75);
		color: #ffffff;
		font-size: 0.85rem;
	}

	/* The footer's controls wrap onto more rows at this width. */
	@media (max-width: 28.75rem) {
		.trim-panel {
			bottom: 12rem;
		}
	}

	.header,
	.actions {
		display: flex;
		align-items: center;
		gap: 0.5rem;
	}

	.header {
		justify-content: space-between;
		margin-bottom: 0.5rem;
	}

	.actions {
		flex-wrap: wrap;
	}

	.title {
		font-weight: 600;
	}

	.acknowledge {
		display: flex;
		align-items: flex-start;
		gap: 0.5rem;
		margin-top: 0.5rem;
	}

	.acknowledge input {
		margin-top: 0.15rem;
	}

	p + .actions {
		margin-top: 0.5rem;
	}

	p {
		margin: 0.5rem 0 0;
		font-variant-numeric: tabular-nums;
	}

	.note {
		color: rgba(255, 255, 255, 0.65);
		font-size: 0.78rem;
	}

	.error {
		color: #fca5a5;
	}

	button {
		padding: 0.45rem 0.75rem;
		border: 1px solid rgba(255, 255, 255, 0.2);
		border-radius: 0.4rem;
		background: rgba(255, 255, 255, 0.1);
		color: inherit;
		font: inherit;
		cursor: pointer;
	}

	button:hover:not(:disabled) {
		background: rgba(255, 255, 255, 0.2);
	}

	button:disabled {
		opacity: 0.4;
		cursor: not-allowed;
	}

	.primary {
		background: #0369a1;
	}

	.danger {
		background: #b91c1c;
	}

	.close {
		padding: 0.2rem 0.45rem;
		border: none;
		background: none;
	}
</style>
