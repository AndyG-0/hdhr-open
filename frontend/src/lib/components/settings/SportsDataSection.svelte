<script lang="ts">
	import { api } from '#lib/api.ts';
	import { _ } from 'svelte-i18n';
	import { get } from 'svelte/store';
	import { SaveState } from '#lib/save-state.svelte.ts';
	import { loadOnceWhen } from '#lib/load-once.svelte.ts';
	import ConnectionTest from './ConnectionTest.svelte';

	interface Props {
		initialHasApiKey: boolean | null;
	}

	let { initialHasApiKey }: Props = $props();

	let keyInput = $state('');
	let hasApiKey = $state(false);
	let version = $state(0);
	const saveState = new SaveState();

	loadOnceWhen(
		() => initialHasApiKey !== null,
		() => {
			hasApiKey = initialHasApiKey ?? false;
		},
	);

	async function saveKey(apiKey: string) {
		await saveState.run(
			async () => {
				const res = await api.updateNetworkIntegration('thesportsdb', { api_key: apiKey });
				hasApiKey = Boolean(res.settings.has_api_key);
				keyInput = '';
				version += 1;
			},
			get(_)('network_settings.save_error'),
			{ setSaved: false },
		);
	}
</script>

<section>
	<h3>{$_('network_settings.section_sports_data')}</h3>
	<p class="hint">{$_('network_settings.sports_data_hint')}</p>

	<h4>ESPN</h4>
	<p class="hint">{$_('network_settings.espn_hint')}</p>
	<ConnectionTest service="espn" />

	<h4>TheSportsDB</h4>
	<label>
		{$_('network_settings.thesportsdb_api_key_label')}
		<input
			type="password"
			bind:value={keyInput}
			placeholder={hasApiKey ? $_('common.password_set_hint') : $_('network_settings.thesportsdb_free_key')}
		/>
	</label>
	<p class="hint">{$_('network_settings.thesportsdb_hint')}</p>

	{#if saveState.error}
		<p class="hint error">{saveState.error}</p>
	{/if}

	<ConnectionTest
		service="thesportsdb"
		{version}
		payload={() => (keyInput.trim() ? { api_key: keyInput.trim() } : {})}
	>
		<button class="save" disabled={saveState.saving || !keyInput.trim()} onclick={() => saveKey(keyInput.trim())}>
			{saveState.saving ? $_('common.saving') : $_('common.save')}
		</button>
		{#if hasApiKey}
			<button type="button" class="test" disabled={saveState.saving} onclick={() => saveKey('')}>
				{$_('network_settings.thesportsdb_use_free_key')}
			</button>
		{/if}
	</ConnectionTest>
</section>
