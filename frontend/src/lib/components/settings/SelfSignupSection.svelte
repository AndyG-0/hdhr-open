<script lang="ts">
	import { _ } from 'svelte-i18n';
	import { get } from 'svelte/store';
	import { api } from '#lib/api.ts';
	import { SaveState } from '#lib/save-state.svelte.ts';
	import { loadOnceWhen } from '#lib/load-once.svelte.ts';

	// Off by default: anyone who can reach the login page could otherwise make
	// themselves a profile.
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
				allow_self_signup: enabled ? 'true' : 'false',
			});
		}, get(_)('settings.self_signup.error'));
	}
</script>

<section>
	<h3>{$_('settings.self_signup.heading')}</h3>
	<p class="hint">{$_('settings.self_signup.hint')}</p>
	<label>
		<span class="checkbox-row">
			<input type="checkbox" bind:checked={enabled} />
			{$_('settings.self_signup.label')}
		</span>
	</label>

	{#if saveState.error}
		<p class="hint error">{saveState.error}</p>
	{/if}
	{#if saveState.saved}
		<p class="hint">{$_('settings.self_signup.saved')}</p>
	{/if}
	<button class="save" disabled={saveState.saving} onclick={save}>
		{saveState.saving
			? $_('settings.self_signup.saving')
			: $_('settings.self_signup.save')}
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
</style>
