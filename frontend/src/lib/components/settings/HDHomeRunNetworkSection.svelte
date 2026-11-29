<script lang="ts">
	import { api, type NetworkTestConnectionResult } from '#lib/api.ts';
	import { _ } from 'svelte-i18n';
	import { get } from 'svelte/store';
	import { SaveState } from '#lib/save-state.svelte.ts';
	import { loadOnceWhen } from '#lib/load-once.svelte.ts';

	interface Props {
		initialSettings: Record<string, unknown> | null;
	}

	let { initialSettings }: Props = $props();

	let hdhomerunTunerHostInput = $state('');
	let hdhomerunTunerPortInput = $state(80);
	let hdhomerunDvrHostInput = $state('');
	let hdhomerunDvrPortInput = $state(50000);
	let hdhomerunRecordingsPathInput = $state('');
	let hdhomerunSshEnabledInput = $state(false);
	let hdhomerunSshHostInput = $state('');
	let hdhomerunSshPortInput = $state(22);
	let hdhomerunSshUsernameInput = $state('');
	let hdhomerunSshKeyInput = $state('');
	let hdhomerunSshPasswordInput = $state('');
	let hdhomerunSshHasKey = $state(false);
	let hdhomerunSshHasPassword = $state(false);
	// "host:port algorithm key", recorded by the server the first time it connects.
	let hdhomerunSshHostKey = $state('');
	const forgetHostKeyState = new SaveState();
	// Guards saveHdhomerun(): until the real settings have loaded, the
	// $state fields above still hold their blank defaults, and saving then
	// would overwrite genuinely-configured values (e.g. dvr_recordings_path)
	// with those blanks.
	let hdhomerunLoaded = $state(false);
	const hdhomerunState = new SaveState();
	let hdhomerunTestingTuner = $state(false);
	let hdhomerunTunerTestResult = $state<NetworkTestConnectionResult | null>(null);
	let hdhomerunTestingDvr = $state(false);
	let hdhomerunDvrTestResult = $state<NetworkTestConnectionResult | null>(null);
	let hdhomerunTestingMount = $state(false);
	let hdhomerunMountTestResult = $state<NetworkTestConnectionResult | null>(null);
	let hdhomerunTestingSsh = $state(false);
	let hdhomerunSshTestResult = $state<NetworkTestConnectionResult | null>(null);

	loadOnceWhen(
		() => initialSettings !== null,
		() => {
			hdhomerunTunerHostInput = (initialSettings!.tuner_host as string) ?? '';
			hdhomerunTunerPortInput = (initialSettings!.tuner_port as number) ?? 80;
			hdhomerunDvrHostInput = (initialSettings!.dvr_host as string) ?? '';
			hdhomerunDvrPortInput = (initialSettings!.dvr_port as number) ?? 50000;
			hdhomerunRecordingsPathInput = (initialSettings!.dvr_recordings_path as string) ?? '';
			hdhomerunSshEnabledInput = (initialSettings!.dvr_ssh_enabled as boolean) ?? false;
			hdhomerunSshHostInput = (initialSettings!.dvr_ssh_host as string) ?? '';
			hdhomerunSshPortInput = (initialSettings!.dvr_ssh_port as number) ?? 22;
			hdhomerunSshUsernameInput = (initialSettings!.dvr_ssh_username as string) ?? '';
			hdhomerunSshHasKey = Boolean(initialSettings!.has_dvr_ssh_key);
			hdhomerunSshHasPassword = Boolean(initialSettings!.has_dvr_ssh_password);
			hdhomerunSshHostKey = (initialSettings!.dvr_ssh_host_key as string) ?? '';
			hdhomerunLoaded = true;
		},
	);

	function hdhomerunFormSettings(): Record<string, unknown> {
		const settings: Record<string, unknown> = {
			tuner_host: hdhomerunTunerHostInput,
			tuner_port: hdhomerunTunerPortInput,
			dvr_host: hdhomerunDvrHostInput,
			dvr_port: hdhomerunDvrPortInput,
			dvr_recordings_path: hdhomerunRecordingsPathInput,
			dvr_ssh_enabled: hdhomerunSshEnabledInput,
			dvr_ssh_host: hdhomerunSshHostInput,
			dvr_ssh_port: hdhomerunSshPortInput,
			dvr_ssh_username: hdhomerunSshUsernameInput,
		};
		// Secrets are write-only — only send a new value when the user actually
		// typed one, so an empty field on save doesn't clear a saved credential.
		if (hdhomerunSshKeyInput) settings.dvr_ssh_key = hdhomerunSshKeyInput;
		if (hdhomerunSshPasswordInput) settings.dvr_ssh_password = hdhomerunSshPasswordInput;
		return settings;
	}

	async function testHdhomerunTuner() {
		hdhomerunTestingTuner = true;
		hdhomerunTunerTestResult = null;
		try {
			hdhomerunTunerTestResult = await api.testHDHomeRunTunerConnection(hdhomerunFormSettings());
		} catch {
			hdhomerunTunerTestResult = { ok: false, detail: null, error: get(_)('common.backend_unreachable') };
		} finally {
			hdhomerunTestingTuner = false;
		}
	}

	async function testHdhomerunDvr() {
		hdhomerunTestingDvr = true;
		hdhomerunDvrTestResult = null;
		try {
			hdhomerunDvrTestResult = await api.testHDHomeRunDvrConnection(hdhomerunFormSettings());
		} catch {
			hdhomerunDvrTestResult = { ok: false, detail: null, error: get(_)('common.backend_unreachable') };
		} finally {
			hdhomerunTestingDvr = false;
		}
	}

	async function testHdhomerunMount() {
		hdhomerunTestingMount = true;
		hdhomerunMountTestResult = null;
		try {
			hdhomerunMountTestResult = await api.testHDHomeRunRecordingsMount(hdhomerunFormSettings());
		} catch {
			hdhomerunMountTestResult = { ok: false, detail: null, error: get(_)('common.backend_unreachable') };
		} finally {
			hdhomerunTestingMount = false;
		}
	}

	async function testHdhomerunSsh() {
		hdhomerunTestingSsh = true;
		hdhomerunSshTestResult = null;
		try {
			hdhomerunSshTestResult = await api.testHDHomeRunSshConnection(hdhomerunFormSettings());
		} catch {
			hdhomerunSshTestResult = { ok: false, detail: null, error: get(_)('common.backend_unreachable') };
		} finally {
			hdhomerunTestingSsh = false;
		}
	}

	async function forgetHostKey() {
		await forgetHostKeyState.run(
			async () => {
				await api.updateNetworkIntegration('hdhomerun', { dvr_ssh_host_key: '' });
				hdhomerunSshHostKey = '';
				hdhomerunSshTestResult = null;
			},
			get(_)('network_settings.save_error'),
			{ setSaved: false },
		);
	}

	async function saveHdhomerun() {
		await hdhomerunState.run(
			async () => {
				const res = await api.updateNetworkIntegration('hdhomerun', hdhomerunFormSettings());
				hdhomerunSshHasKey = Boolean(res.settings.has_dvr_ssh_key);
				hdhomerunSshHasPassword = Boolean(res.settings.has_dvr_ssh_password);
				hdhomerunSshKeyInput = '';
				hdhomerunSshPasswordInput = '';
			},
			get(_)('network_settings.save_error'),
			{ setSaved: false },
		);
	}
</script>

<section>
	<h3>{$_('network_settings.section_hdhomerun')}</h3>
	<h4>{$_('hdhomerun.detail.tuner_heading')}</h4>
	<label>
		{$_('hdhomerun.detail.host_label')}
		<input type="text" bind:value={hdhomerunTunerHostInput} placeholder="hdhomerun.local" />
	</label>
	<label>
		{$_('hdhomerun.detail.port_label')}
		<input type="number" min="1" max="65535" bind:value={hdhomerunTunerPortInput} />
	</label>
	<div class="test-row">
		<button class="test" disabled={hdhomerunTestingTuner} onclick={testHdhomerunTuner}>
			{hdhomerunTestingTuner ? $_('common.testing') : $_('common.test_connection')}
		</button>
		{#if hdhomerunTunerTestResult}
			{#if hdhomerunTunerTestResult.ok}
				<span class="test-result ok"
					>{$_('network_settings.test_ok', { values: { detail: hdhomerunTunerTestResult.detail } })}</span
				>
			{:else}
				<span class="test-result fail"
					>{$_('network_settings.test_fail', { values: { error: hdhomerunTunerTestResult.error } })}</span
				>
			{/if}
		{/if}
	</div>

	<h4>
		{$_('hdhomerun.detail.dvr_settings_heading')} <span class="optional">{$_('hdhomerun.detail.optional')}</span>
	</h4>
	<label>
		{$_('hdhomerun.detail.host_label')}
		<input type="text" bind:value={hdhomerunDvrHostInput} placeholder="dvr.local" />
	</label>
	<label>
		{$_('hdhomerun.detail.port_label')}
		<input type="number" min="1" max="65535" bind:value={hdhomerunDvrPortInput} />
	</label>
	<label>
		{$_('hdhomerun.detail.recordings_path_label')}
		<input
			type="text"
			bind:value={hdhomerunRecordingsPathInput}
			placeholder="/mnt/hdhomerun-recordings"
		/>
	</label>
	<p class="hint">{$_('hdhomerun.detail.recordings_path_hint')}</p>
	<div class="test-row">
		<button class="test" disabled={hdhomerunTestingMount} onclick={testHdhomerunMount}>
			{hdhomerunTestingMount ? $_('common.testing') : $_('hdhomerun.detail.test_mount')}
		</button>
		{#if hdhomerunMountTestResult}
			{#if hdhomerunMountTestResult.ok}
				<span class="test-result ok"
					>{$_('network_settings.test_ok', { values: { detail: hdhomerunMountTestResult.detail } })}</span
				>
			{:else}
				<span class="test-result fail"
					>{$_('network_settings.test_fail', { values: { error: hdhomerunMountTestResult.error } })}</span
				>
			{/if}
		{/if}
	</div>
	<div class="test-row">
		<button class="test" disabled={hdhomerunTestingDvr} onclick={testHdhomerunDvr}>
			{hdhomerunTestingDvr ? $_('common.testing') : $_('common.test_connection')}
		</button>
		{#if hdhomerunDvrTestResult}
			{#if hdhomerunDvrTestResult.ok}
				<span class="test-result ok"
					>{$_('network_settings.test_ok', { values: { detail: hdhomerunDvrTestResult.detail } })}</span
				>
			{:else}
				<span class="test-result fail"
					>{$_('network_settings.test_fail', { values: { error: hdhomerunDvrTestResult.error } })}</span
				>
			{/if}
		{/if}
	</div>

	<h4>
		{$_('hdhomerun.detail.ssh_heading')} <span class="optional">{$_('hdhomerun.detail.optional')}</span>
	</h4>
	<label>
		<input type="checkbox" bind:checked={hdhomerunSshEnabledInput} />
		{$_('hdhomerun.detail.ssh_enabled_label')}
	</label>
	{#if hdhomerunSshEnabledInput}
		<label>
			{$_('hdhomerun.detail.host_label')}
			<input type="text" bind:value={hdhomerunSshHostInput} placeholder="dvr.local" />
		</label>
		<label>
			{$_('hdhomerun.detail.port_label')}
			<input type="number" min="1" max="65535" bind:value={hdhomerunSshPortInput} />
		</label>
		<label>
			{$_('hdhomerun.detail.ssh_username_label')}
			<input type="text" bind:value={hdhomerunSshUsernameInput} />
		</label>
		<label>
			{$_('hdhomerun.detail.ssh_key_label')}
			<textarea bind:value={hdhomerunSshKeyInput} placeholder={hdhomerunSshHasKey ? '(unchanged)' : ''} rows="3"
			></textarea>
		</label>
		<label>
			{$_('hdhomerun.detail.ssh_password_label')}
			<input
				type="password"
				bind:value={hdhomerunSshPasswordInput}
				placeholder={hdhomerunSshHasPassword ? '(unchanged)' : ''}
			/>
		</label>
		<div class="test-row">
			<button class="test" disabled={hdhomerunTestingSsh} onclick={testHdhomerunSsh}>
				{hdhomerunTestingSsh ? $_('common.testing') : $_('common.test_connection')}
			</button>
			{#if hdhomerunSshTestResult}
				{#if hdhomerunSshTestResult.ok}
					<span class="test-result ok"
						>{$_('network_settings.test_ok', { values: { detail: hdhomerunSshTestResult.detail } })}</span
					>
				{:else}
					<span class="test-result fail"
						>{$_('network_settings.test_fail', { values: { error: hdhomerunSshTestResult.error } })}</span
					>
				{/if}
			{/if}
		</div>
		{#if hdhomerunSshHostKey}
			<p class="hint">
				{$_('hdhomerun.detail.ssh_host_key_hint', { values: { host: hdhomerunSshHostKey.split(' ')[0] } })}
			</p>
			<div class="test-row">
				<button class="test" disabled={forgetHostKeyState.saving} onclick={forgetHostKey}>
					{$_('hdhomerun.detail.ssh_forget_host_key')}
				</button>
				{#if forgetHostKeyState.error}
					<span class="test-result fail">{forgetHostKeyState.error}</span>
				{/if}
			</div>
		{/if}
	{/if}

	{#if hdhomerunState.error}
		<p class="hint error">{hdhomerunState.error}</p>
	{/if}

	<button class="save" disabled={hdhomerunState.saving || !hdhomerunLoaded} onclick={saveHdhomerun}>
		{hdhomerunState.saving ? $_('common.saving') : $_('common.save')}
	</button>
</section>
