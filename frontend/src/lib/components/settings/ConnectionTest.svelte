<script lang="ts">
	import { api, type NetworkTestConnectionResult, type ServiceHealth, type TestableService } from '#lib/api.ts';
	import { onMount, type Snippet } from 'svelte';
	import { _ } from 'svelte-i18n';
	import { get } from 'svelte/store';

	interface Props {
		service: TestableService;
		/** The form's unsaved values. */
		payload?: () => Record<string, unknown>;
		disabled?: boolean;
		/** Changes when the settings are saved, which makes earlier results meaningless. */
		version?: number;
		/** Buttons to show beside the test button. */
		children?: Snippet;
	}

	let { service, payload = () => ({}), disabled = false, version = 0, children }: Props = $props();

	let testing = $state(false);
	let result = $state<NetworkTestConnectionResult | null>(null);
	let health = $state<ServiceHealth | null>(null);

	const failing = $derived(health?.failing ? health : null);

	async function loadHealth() {
		try {
			health = (await api.getServicesHealth())[service] ?? null;
		} catch {
			// Only a hint; the test button still works.
		}
	}

	onMount(loadHealth);

	let seenVersion = -1;
	$effect(() => {
		if (seenVersion !== -1 && version !== seenVersion) {
			result = null;
			loadHealth();
		}
		seenVersion = version;
	});

	async function test() {
		testing = true;
		result = null;
		try {
			result = await api.testServiceConnection(service, payload());
			await loadHealth();
		} catch {
			result = { ok: false, detail: null, error: get(_)('common.backend_unreachable') };
		} finally {
			testing = false;
		}
	}

	function formatTime(seconds: number | null): string {
		return seconds == null ? '' : new Date(seconds * 1000).toLocaleString();
	}
</script>

<div class="test-row">
	{@render children?.()}
	<button type="button" class="test" disabled={testing || disabled} onclick={test}>
		{testing ? $_('common.testing') : $_('common.test_connection')}
	</button>
</div>

{#if result}
	<p class="hint" class:ok={result.ok} class:error={!result.ok} role="status">
		{result.ok ? $_('common.test_ok') : result.error}
	</p>
{:else if failing}
	<p class="hint error" role="status">
		{$_('common.service_failing', { values: { error: failing.error ?? '', time: formatTime(failing.last_error) } })}
	</p>
{/if}
