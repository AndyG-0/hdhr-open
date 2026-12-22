<script lang="ts">
	import { api } from '#lib/api.ts';
	import { SaveState } from '#lib/save-state.svelte.ts';
	import { loadOnceWhen } from '#lib/load-once.svelte.ts';
	import { resetRecordingPaddingDefaults } from '#lib/recording-padding.ts';

	interface Props {
		initialStartSeconds: number | null;
		initialEndSeconds: number | null;
	}

	let { initialStartSeconds, initialEndSeconds }: Props = $props();

	// Mirrors backend app.dvr.rule_models.MAX_PADDING_SECONDS.
	const MAX_SECONDS = 6 * 60 * 60;

	let startSeconds = $state(0);
	let endSeconds = $state(0);
	const paddingState = new SaveState();

	loadOnceWhen(
		() => initialStartSeconds !== null && initialEndSeconds !== null,
		() => {
			startSeconds = initialStartSeconds ?? 0;
			endSeconds = initialEndSeconds ?? 0;
		},
	);

	function clamp(value: number): number {
		return Math.min(MAX_SECONDS, Math.max(0, Math.round(Number(value) || 0)));
	}

	async function savePadding() {
		await paddingState.run(async () => {
			await api.updateSettings({
				default_start_padding_seconds: clamp(startSeconds),
				default_end_padding_seconds: clamp(endSeconds),
			});
			resetRecordingPaddingDefaults();
		}, 'Could not save default recording padding.');
	}
</script>

<section>
	<h3>Default recording padding</h3>
	<p class="hint">
		How early to start and how late to end a new recording that doesn't set its own padding. Applies when a rule is
		created; existing rules keep the padding they were created with.
	</p>
	<div class="padding-row">
		<label>
			Start early (seconds)
			<input type="number" min="0" max={MAX_SECONDS} step="15" bind:value={startSeconds} />
		</label>
		<label>
			End late (seconds)
			<input type="number" min="0" max={MAX_SECONDS} step="15" bind:value={endSeconds} />
		</label>
	</div>

	{#if paddingState.error}
		<p class="hint error">{paddingState.error}</p>
	{/if}
	{#if paddingState.saved}
		<p class="hint">Saved.</p>
	{/if}
	<button class="save" disabled={paddingState.saving} onclick={savePadding}>
		{paddingState.saving ? 'Saving…' : 'Save default padding'}
	</button>
</section>

<style>
	.padding-row {
		display: flex;
		gap: 1rem;
		flex-wrap: wrap;
	}
</style>
