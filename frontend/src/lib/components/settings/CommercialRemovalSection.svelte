<script lang="ts">
	import { api } from '#lib/api.ts';
	import { SaveState } from '#lib/save-state.svelte.ts';
	import { loadOnceWhen } from '#lib/load-once.svelte.ts';

	interface Props {
		initialMode: string | null;
		initialAcknowledged: boolean | null;
		initialRetentionDays: string | null;
	}

	let { initialMode, initialAcknowledged, initialRetentionDays }: Props = $props();

	// What the server takes.
	const MAX_RETENTION_DAYS = 3650;

	let mode = $state<'none' | 'all' | 'per_rule'>('none');
	let acknowledged = $state(false);
	let keepForever = $state(true);
	let retentionDays = $state(30);
	const removalState = new SaveState();

	const daysValid = $derived(
		keepForever || (Number.isInteger(retentionDays) && retentionDays >= 1 && retentionDays <= MAX_RETENTION_DAYS),
	);
	const blockedByRisk = $derived(mode !== 'none' && !acknowledged);

	loadOnceWhen(
		() => initialMode !== null && initialAcknowledged !== null && initialRetentionDays !== null,
		() => {
			mode = initialMode === 'all' || initialMode === 'per_rule' ? initialMode : 'none';
			acknowledged = initialAcknowledged ?? false;
			const days = Number(initialRetentionDays) || 0;
			keepForever = days <= 0;
			if (days > 0) retentionDays = days;
		},
	);

	async function saveRemoval() {
		if (blockedByRisk || !daysValid) return;
		await removalState.run(async () => {
			await api.updateSettings({
				commercial_cut_mode: mode,
				commercial_cut_risk_acknowledged: acknowledged,
				recording_original_retention_days: keepForever ? '0' : String(retentionDays),
			});
		}, 'Could not save commercial removal settings.');
	}
</script>

<section>
	<h3>Commercial removal</h3>
	<p class="hint">
		Cuts the commercials that commercial detection found out of Built-in DVR recordings for good, to save space and
		skipping. One recording at a time can also be cut from the player's Trim panel.
	</p>
	<div class="warning" role="note">
		<strong>Read this before turning it on.</strong>
		Detection isn't perfect: it can mistake part of the show for a commercial, and that part is cut out with it. Cuts land
		on keyframes, so a few seconds may be lost or left in at each break. The original is kept beside the cut recording until
		it is discarded, restored, or deleted after the days set below. Once it is gone, what was cut can't be brought back.
	</div>
	<label>
		<span class="checkbox-row">
			<input type="checkbox" bind:checked={acknowledged} />
			I understand that removing commercials can permanently lose part of a recording
		</span>
	</label>

	<fieldset>
		<legend>Remove commercials automatically after detection</legend>
		<label class="radio-row">
			<input type="radio" name="commercial-cut-mode" value="none" bind:group={mode} />
			Never (only when asked from the player)
		</label>
		<label class="radio-row">
			<input type="radio" name="commercial-cut-mode" value="all" bind:group={mode} disabled={!acknowledged} />
			Always, unless a recording rule says never
		</label>
		<label class="radio-row">
			<input type="radio" name="commercial-cut-mode" value="per_rule" bind:group={mode} disabled={!acknowledged} />
			Only for recording rules set to always
		</label>
	</fieldset>
	{#if blockedByRisk}
		<p class="hint error">Tick the acknowledgment above to remove commercials automatically.</p>
	{/if}

	<fieldset>
		<legend>Keep originals of trimmed or cut recordings</legend>
		<label class="radio-row">
			<input type="radio" name="original-retention" value={true} bind:group={keepForever} />
			Until someone discards or restores them
		</label>
		<label class="radio-row">
			<input type="radio" name="original-retention" value={false} bind:group={keepForever} />
			For
			<input
				class="days"
				type="number"
				min="1"
				max={MAX_RETENTION_DAYS}
				step="1"
				bind:value={retentionDays}
				disabled={keepForever}
				aria-label="Days to keep originals"
			/>
			days, then delete them
		</label>
	</fieldset>
	{#if !daysValid}
		<p class="hint error">Enter a whole number of days from 1 to {MAX_RETENTION_DAYS}.</p>
	{/if}

	{#if removalState.error}
		<p class="hint error">{removalState.error}</p>
	{/if}
	{#if removalState.saved}
		<p class="hint">Saved.</p>
	{/if}
	<button class="save" disabled={removalState.saving || blockedByRisk || !daysValid} onclick={saveRemoval}>
		{removalState.saving ? 'Saving…' : 'Save commercial removal'}
	</button>
</section>

<style>
	.checkbox-row,
	.radio-row {
		flex-direction: row;
		align-items: center;
		gap: 0.5rem;
		display: flex;
	}

	.checkbox-row input,
	.radio-row input {
		width: auto;
	}

	.radio-row .days {
		width: 5rem;
	}

	fieldset {
		border: none;
		margin: 0.75rem 0 0;
		padding: 0;
	}

	legend {
		font-weight: 600;
		margin-bottom: 0.25rem;
	}

	.warning {
		border-left: 3px solid #f59e0b;
		padding: 0.5rem 0.75rem;
		margin: 0.5rem 0;
		background: rgba(245, 158, 11, 0.1);
	}
</style>
