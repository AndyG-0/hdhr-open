<script lang="ts">
	import { _ } from 'svelte-i18n';
	import { get } from 'svelte/store';
	import { api } from '#lib/api.ts';
	import { SaveState } from '#lib/save-state.svelte.ts';
	import { loadOnceWhen } from '#lib/load-once.svelte.ts';

	// Admin opt-in for app.integrations.hdhomerun_series_watch on the backend:
	// rebuilds recurring recordings for free SiliconDust accounts out of
	// one-time HDHomeRun DVR rules. Off by default - it's unofficial.
	interface Props {
		initialEnabled: string | null;
	}

	let { initialEnabled }: Props = $props();

	let enabled = $state(false);
	const saveState = new SaveState();

	loadOnceWhen(
		() => initialEnabled !== null,
		() => {
			enabled = initialEnabled === 'true';
		},
	);

	async function save() {
		await saveState.run(async () => {
			await api.updateSettings({
				hdhomerun_free_series_workaround_enabled: enabled ? 'true' : 'false',
			});
		}, get(_)('network_settings.free_series_workaround_error'));
	}
</script>

<section>
	<h3>{$_('network_settings.free_series_workaround_heading')}</h3>
	<p class="hint">{$_('network_settings.free_series_workaround_hint')}</p>
	<p class="hint disclaimer">{$_('network_settings.free_series_workaround_disclaimer')}</p>
	<label>
		<span class="checkbox-row">
			<input type="checkbox" bind:checked={enabled} />
			{$_('network_settings.free_series_workaround_label')}
		</span>
	</label>

	{#if saveState.error}
		<p class="hint error">{saveState.error}</p>
	{/if}
	{#if saveState.saved}
		<p class="hint">{$_('network_settings.free_series_workaround_saved')}</p>
	{/if}
	<button class="save" disabled={saveState.saving} onclick={save}>
		{saveState.saving
			? $_('network_settings.free_series_workaround_saving')
			: $_('network_settings.free_series_workaround_save')}
	</button>
</section>

<style>
	.checkbox-row {
		flex-direction: row;
		align-items: center;
		gap: 0.5rem;
		display: flex;
	}

	.checkbox-row input {
		width: auto;
	}

	.disclaimer {
		border-left: 3px solid var(--color-warning);
		padding-left: 0.6rem;
	}
</style>
