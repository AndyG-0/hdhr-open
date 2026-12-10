<script lang="ts">
	import { api, type AppSettings, type XMLTVFeedChannel, type SchedulesDirectStation } from '#lib/api.ts';

	import { user } from '#lib/stores/user.ts';
	import { _ } from 'svelte-i18n';
	import { get } from 'svelte/store';
	import { SaveState } from '#lib/save-state.svelte.ts';
	import { loadOnceWhen } from '#lib/load-once.svelte.ts';
	import Tabs from '#lib/components/Tabs.svelte';
	import PriorityList from '#lib/components/settings/PriorityList.svelte';
	import TmdbSection from '#lib/components/settings/TmdbSection.svelte';
	import SportsDataSection from '#lib/components/settings/SportsDataSection.svelte';
	import AISettingsSection from '#lib/components/settings/AISettingsSection.svelte';
	import HouseholdMembersSection from '#lib/components/settings/HouseholdMembersSection.svelte';
	import ProfileSection from '#lib/components/settings/ProfileSection.svelte';
	import LanguageSection from '#lib/components/settings/LanguageSection.svelte';
	import AppearanceSection from '#lib/components/settings/AppearanceSection.svelte';
	import TimezoneSection from '#lib/components/settings/TimezoneSection.svelte';
	import SportsExtensionSection from '#lib/components/settings/SportsExtensionSection.svelte';
	import CommercialRemovalSection from '#lib/components/settings/CommercialRemovalSection.svelte';
	import ComskipSection from '#lib/components/settings/ComskipSection.svelte';
	import RecordingPaddingSection from '#lib/components/settings/RecordingPaddingSection.svelte';
	import SelfSignupSection from '#lib/components/settings/SelfSignupSection.svelte';
	import FreeSeriesWorkaroundSection from '#lib/components/settings/FreeSeriesWorkaroundSection.svelte';
	import DiscoverySection from '#lib/components/settings/DiscoverySection.svelte';
	import PosterBackfillSection from '#lib/components/settings/PosterBackfillSection.svelte';
	import FavoriteTeamsSection from '#lib/components/settings/FavoriteTeamsSection.svelte';
	import UnresolvedNetworksSection from '#lib/components/settings/UnresolvedNetworksSection.svelte';
	import HDHomeRunNetworkSection from '#lib/components/settings/HDHomeRunNetworkSection.svelte';
	import PlaybackSection from '#lib/components/settings/PlaybackSection.svelte';
	import XmltvFeedSection from '#lib/components/settings/XmltvFeedSection.svelte';
	import SchedulesDirectSection from '#lib/components/settings/SchedulesDirectSection.svelte';
	import ChannelLineupSection from '#lib/components/settings/ChannelLineupSection.svelte';
	import JobsSection from '#lib/components/settings/JobsSection.svelte';

	let settings = $state<AppSettings | null>(null);
	let error = $state<string | null>(null);

	let activeTab = $state('your-settings');

	let tabs = $derived(
		$user?.role === 'admin'
			? [
					{ id: 'your-settings', label: $_('settings.tabs.your_settings') },
					{ id: 'household', label: $_('settings.tabs.household') },
					{ id: 'guide-channels', label: $_('settings.tabs.guide_channels') },
					{ id: 'tuners-network', label: $_('settings.tabs.tuners_network') },
					{ id: 'recording', label: $_('settings.tabs.recording') },
					{ id: 'integrations', label: $_('settings.tabs.integrations') },
					{ id: 'system', label: $_('settings.tabs.system') },
				]
			: [{ id: 'your-settings', label: $_('settings.tabs.your_settings') }],
	);

	// /api/settings is admin-only — load it lazily once $user is known to be
	// an admin, so a member never fires a request that's guaranteed to 403.
	loadOnceWhen(() => $user?.role === 'admin', loadSettings);

	const VALID_GUIDE_PROVIDERS = ['xmltv', 'schedules_direct', 'hdhomerun_cloud'] as const;
	type GuideProviderId = (typeof VALID_GUIDE_PROVIDERS)[number];

	let guidePriorityList = $state<GuideProviderId[]>(['xmltv', 'schedules_direct', 'hdhomerun_cloud']);
	const guidePriorityState = new SaveState();

	const VALID_DVR_SERVERS = ['builtin', 'hdhomerun'] as const;
	type DvrServerId = (typeof VALID_DVR_SERVERS)[number];

	let dvrPriorityList = $state<DvrServerId[]>(['builtin', 'hdhomerun']);
	const dvrPriorityState = new SaveState();

	function parseGuidePriority(raw: string | undefined): GuideProviderId[] {
		const items = (raw ?? '')
			.split(',')
			.map((s) => s.trim())
			.filter((s): s is GuideProviderId => VALID_GUIDE_PROVIDERS.includes(s as GuideProviderId));
		for (const p of VALID_GUIDE_PROVIDERS) {
			if (!items.includes(p)) items.push(p);
		}
		return items;
	}

	function reorderGuidePriority(next: GuideProviderId[]) {
		guidePriorityList = next;
		guidePriorityState.saved = false;
	}

	function providerLabel(id: GuideProviderId): string {
		switch (id) {
			case 'xmltv':
				return get(_)('network_settings.guide_provider_xmltv');
			case 'schedules_direct':
				return get(_)('network_settings.guide_provider_schedules_direct');
			case 'hdhomerun_cloud':
				return get(_)('network_settings.guide_provider_hdhomerun');
		}
	}

	function providerSubLabel(id: GuideProviderId): string {
		switch (id) {
			case 'xmltv':
				return get(_)('network_settings.section_xmltv');
			case 'schedules_direct':
				return get(_)('network_settings.section_schedules_direct');
			case 'hdhomerun_cloud':
				return get(_)('network_settings.section_hdhomerun');
		}
	}

	function parseDvrPriority(raw: string | undefined): DvrServerId[] {
		const items = (raw ?? '')
			.split(',')
			.map((s) => s.trim())
			.filter((s): s is DvrServerId => VALID_DVR_SERVERS.includes(s as DvrServerId));
		for (const s of VALID_DVR_SERVERS) {
			if (!items.includes(s)) items.push(s);
		}
		return items;
	}

	function reorderDvrPriority(next: DvrServerId[]) {
		dvrPriorityList = next;
		dvrPriorityState.saved = false;
	}

	function dvrServerLabel(id: DvrServerId): string {
		switch (id) {
			case 'builtin':
				return get(_)('network_settings.dvr_provider_builtin');
			case 'hdhomerun':
				return get(_)('network_settings.dvr_provider_hdhomerun');
		}
	}

	function dvrServerDesc(id: DvrServerId): string {
		switch (id) {
			case 'builtin':
				return get(_)('network_settings.dvr_provider_builtin_desc');
			case 'hdhomerun':
				return get(_)('network_settings.dvr_provider_hdhomerun_desc');
		}
	}

	async function loadSettings() {
		try {
			settings = await api.settings();
			guidePriorityList = parseGuidePriority(settings.guide_provider_priority);
			dvrPriorityList = parseDvrPriority(settings.dvr_server_priority);
		} catch {
			error = 'Could not load settings.';
		}
	}

	// HDHomeRun network settings (tuner/DVR connection + optional XMLTV guide
	// URL) — same admin-only load-gate pattern as loadSettings() above,
	// since /api/network-settings writes (and this page's reads) are
	// admin-only.
	let hdhomerunNetworkSettings = $state<Record<string, unknown> | null>(null);

	// XMLTV guide feed — a separate network integration from the HDHomeRun
	// tuner/DVR connection above, so it has its own load/save flow against
	// the 'xmltv' network-integration type. Owned by XmltvFeedSection; only
	// the initial seed and the cross-cutting xmltvFeedChannels array (also
	// read by ChannelLineupSection) stay lifted here.
	let xmltvInitialUrl = $state<string | null>(null);
	let xmltvFeedChannels = $state<XMLTVFeedChannel[]>([]);

	// Schedules Direct settings — owned by SchedulesDirectSection; only the
	// initial seed and the cross-cutting sdStations array (also read by
	// ChannelLineupSection) stay lifted here.
	let sdInitialUsername = $state<string | null>(null);
	let sdInitialHasPassword = $state<boolean | null>(null);
	let sdStations = $state<SchedulesDirectStation[]>([]);

	// TMDB settings — seeded via loadNetworkIntegrations() below, owned by TmdbSection
	let tmdbInitialHasApiKey = $state<boolean | null>(null);

	// Sports data settings — seeded via loadNetworkIntegrations() below, owned by SportsDataSection
	let thesportsdbInitialHasApiKey = $state<boolean | null>(null);

	// AI assistant settings — seeded via loadNetworkIntegrations() below, owned by AISettingsSection
	let aiInitialSettings = $state<Record<string, unknown> | null>(null);

	loadOnceWhen(() => $user?.role === 'admin', loadNetworkIntegrations);

	async function loadNetworkIntegrations() {
		try {
			const rows = await api.listNetworkIntegrations();

			const hdhomerun = rows.find((r) => r.type === 'hdhomerun');
			hdhomerunNetworkSettings = hdhomerun?.settings ?? {};

			const xmltv = rows.find((r) => r.type === 'xmltv');
			xmltvInitialUrl = (xmltv?.settings.url as string) ?? '';

			const sd = rows.find((r) => r.type === 'schedules_direct');
			sdInitialUsername = (sd?.settings.username as string) ?? '';
			sdInitialHasPassword = Boolean(sd?.settings.has_password);

			const tmdb = rows.find((r) => r.type === 'tmdb');
			tmdbInitialHasApiKey = Boolean(tmdb?.settings.has_api_key);

			const thesportsdb = rows.find((r) => r.type === 'thesportsdb');
			thesportsdbInitialHasApiKey = Boolean(thesportsdb?.settings.has_api_key);

			const ai = rows.find((r) => r.type === 'ai');
			aiInitialSettings = ai?.settings ?? {};
		} catch {
			error = 'Could not load network settings.';
		}
	}

	async function saveGuidePriority() {
		await guidePriorityState.run(async () => {
			const priorityStr = guidePriorityList.join(',');
			settings = await api.updateSettings({ guide_provider_priority: priorityStr });
		}, get(_)('network_settings.guide_priority_error'));
	}

	async function saveDvrPriority() {
		await dvrPriorityState.run(async () => {
			const priorityStr = dvrPriorityList.join(',');
			settings = await api.updateSettings({ dvr_server_priority: priorityStr });
		}, get(_)('network_settings.dvr_priority_error'));
	}
</script>

<div class="settings-page">
	<h1>{$_('settings.page.title')}</h1>

	<Tabs {tabs} activeId={activeTab} onSelect={(id) => (activeTab = id)} />

	<div class="settings-group" role="tabpanel" id="panel-your-settings" hidden={activeTab !== 'your-settings'}>
		<ProfileSection />

		<LanguageSection />

		<AppearanceSection />
	</div>

	{#if $user?.role === 'admin'}
		<div class="settings-group" role="tabpanel" id="panel-household" hidden={activeTab !== 'household'}>
			<HouseholdMembersSection />

			{#if !settings}
				<p class="hint">{error ?? 'Loading…'}</p>
			{:else}
				<SelfSignupSection initialEnabled={settings.allow_self_signup} />
				<TimezoneSection initialTimezone={settings.timezone} />
			{/if}
		</div>

		<div class="settings-group" role="tabpanel" id="panel-guide-channels" hidden={activeTab !== 'guide-channels'}>
			<XmltvFeedSection initialUrl={xmltvInitialUrl} onFeedChannelsChanged={(fc) => (xmltvFeedChannels = fc)} />

			<SchedulesDirectSection
				initialUsername={sdInitialUsername}
				initialHasPassword={sdInitialHasPassword}
				onStationsChanged={(st) => (sdStations = st)}
			/>

			<PriorityList
				heading={$_('network_settings.guide_priority_heading')}
				hint={$_('network_settings.guide_priority_hint')}
				items={guidePriorityList}
				onReorder={reorderGuidePriority}
				itemLabel={providerLabel}
				itemSubLabel={providerSubLabel}
				moveUpLabel={$_('network_settings.guide_priority_move_up')}
				moveDownLabel={$_('network_settings.guide_priority_move_down')}
				saving={guidePriorityState.saving}
				saved={guidePriorityState.saved}
				error={guidePriorityState.error}
				savedLabel={$_('network_settings.guide_priority_saved')}
				saveLabel={$_('network_settings.guide_priority_save')}
				savingLabel={$_('network_settings.guide_priority_saving')}
				onSave={saveGuidePriority}
			/>

			<ChannelLineupSection
				{xmltvFeedChannels}
				{sdStations}
				onFeedChannelsChanged={(fc) => (xmltvFeedChannels = fc)}
				onStationsChanged={(st) => (sdStations = st)}
			/>
		</div>

		<div class="settings-group" role="tabpanel" id="panel-tuners-network" hidden={activeTab !== 'tuners-network'}>
			<HDHomeRunNetworkSection initialSettings={hdhomerunNetworkSettings} />

			<PlaybackSection initialSettings={hdhomerunNetworkSettings} />
		</div>

		<div class="settings-group" role="tabpanel" id="panel-recording" hidden={activeTab !== 'recording'}>
			<RecordingPaddingSection
				initialStartSeconds={settings?.default_start_padding_seconds ?? null}
				initialEndSeconds={settings?.default_end_padding_seconds ?? null}
			/>

			<SportsExtensionSection
				initialEnabled={settings?.sports_extension_enabled ?? null}
				initialMaxMinutes={settings?.sports_extension_max_minutes ?? null}
			/>

			<ComskipSection initialMode={settings?.comskip_mode ?? null} />

			<CommercialRemovalSection
				initialMode={settings?.commercial_cut_mode ?? null}
				initialAcknowledged={settings?.commercial_cut_risk_acknowledged ?? null}
				initialRetentionDays={settings?.recording_original_retention_days ?? null}
			/>

			<DiscoverySection initialEnabled={settings?.discovery_enabled ?? null} />

			<PosterBackfillSection initialEnabled={settings?.poster_backfill_enabled ?? null} />

			<FavoriteTeamsSection
				initialEnabled={settings?.sports_autorecord_enabled ?? null}
				initialTop25Enabled={settings?.sports_autorecord_top25_enabled ?? null}
			/>

			<UnresolvedNetworksSection />

			<PriorityList
				heading={$_('network_settings.dvr_priority_heading')}
				hint={$_('network_settings.dvr_priority_hint')}
				items={dvrPriorityList}
				onReorder={reorderDvrPriority}
				itemLabel={dvrServerLabel}
				itemSubLabel={dvrServerDesc}
				moveUpLabel={$_('network_settings.dvr_priority_move_up')}
				moveDownLabel={$_('network_settings.dvr_priority_move_down')}
				saving={dvrPriorityState.saving}
				saved={dvrPriorityState.saved}
				error={dvrPriorityState.error}
				savedLabel={$_('network_settings.dvr_priority_saved')}
				saveLabel={$_('network_settings.dvr_priority_save')}
				savingLabel={$_('network_settings.dvr_priority_saving')}
				onSave={saveDvrPriority}
			/>

			<FreeSeriesWorkaroundSection initialEnabled={settings?.hdhomerun_free_series_workaround_enabled ?? null} />
		</div>

		<div class="settings-group" role="tabpanel" id="panel-integrations" hidden={activeTab !== 'integrations'}>
			<TmdbSection initialHasApiKey={tmdbInitialHasApiKey} />

			<SportsDataSection initialHasApiKey={thesportsdbInitialHasApiKey} />

			<AISettingsSection initialSettings={aiInitialSettings} />
		</div>

		<div class="settings-group" role="tabpanel" id="panel-system" hidden={activeTab !== 'system'}>
			<JobsSection />
		</div>
	{/if}

	<p class="disclaimer">{$_('settings.page.disclaimer')}</p>
</div>

<style>
	.settings-page {
		box-sizing: border-box;
		width: 100%;
		padding: 2rem;
		min-height: 100vh;
		max-width: 90rem;
		margin: 0 auto;
	}

	.disclaimer {
		margin-top: 2rem;
		color: var(--color-text-muted);
		font-size: 0.8rem;
	}

	h1 {
		margin: 0 0 1.5rem;
	}

	/* Shared by the section components. :where() keeps these as weak as plain
	   element and class selectors, so a section's own styles still win. */
	:global(:where(.settings-page) section) {
		display: flex;
		flex-direction: column;
		gap: 0.75rem;
		margin-bottom: 1.25rem;
		background: var(--color-surface);
		border: 1px solid var(--color-border);
		border-radius: 0.75rem;
		padding: 1rem;
	}

	:global(:where(.settings-page) section h3) {
		margin: 0;
		font-size: 1rem;
	}

	:global(:where(.settings-page) section h4) {
		margin: 0.5rem 0 0;
		font-size: 0.9rem;
	}

	:global(:where(.settings-page) section h4:first-of-type) {
		margin-top: 0;
	}

	:global(:where(.settings-page) .optional) {
		font-weight: normal;
		color: var(--color-text-muted);
		font-size: 0.85rem;
	}

	:global(:where(.settings-page) .test-row) {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.75rem;
	}

	:global(:where(.settings-page) .test) {
		align-self: flex-start;
		background: none;
		border: 1px solid var(--color-border);
		border-radius: 0.5rem;
		padding: 0.5rem 1rem;
		color: var(--color-accent);
		cursor: pointer;
	}

	:global(:where(.settings-page) .test-result) {
		font-size: 0.85rem;
	}

	:global(:where(.settings-page) .test-result.ok) {
		color: var(--color-success);
	}

	:global(:where(.settings-page) .test-result.fail) {
		color: var(--color-error);
	}

	/* A grid, not CSS columns: those rebalance when a card grows, which moves
	   cards to another column while they're being used. */
	.settings-group:not([hidden]) {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(min(22rem, 100%), 1fr));
		column-gap: 1.25rem;
		align-items: start;
		margin-bottom: 2rem;
	}

	:global(:where(.settings-page) .channel-lineup-section) {
		grid-column: 1 / -1;
	}

	:global(:where(.settings-page) label) {
		display: flex;
		flex-direction: column;
		gap: 0.25rem;
		font-size: 0.9rem;
		color: var(--color-text-muted);
	}

	:global(:where(.settings-page) label select),
	:global(:where(.settings-page) label input) {
		max-width: 100%;
	}

	:global(:where(.settings-page) input),
	:global(:where(.settings-page) select),
	:global(:where(.settings-page) textarea) {
		font: inherit;
		padding: 0.5rem 0.75rem;
		border-radius: 0.5rem;
		border: 1px solid var(--color-border);
		background: var(--color-surface);
		color: var(--color-text);
	}

	:global(:where(.settings-page) textarea) {
		font-family: var(--font-mono, monospace);
		font-size: 0.85rem;
		resize: vertical;
	}

	:global(:where(.settings-page) .clear) {
		align-self: flex-start;
		background: none;
		border: none;
		color: var(--color-text-muted);
		text-decoration: underline;
		cursor: pointer;
		padding: 0;
		font-size: 0.85rem;
	}

	:global(:where(.settings-page) .save) {
		align-self: flex-start;
		background: var(--color-accent);
		color: var(--color-surface);
		border: none;
		border-radius: 0.5rem;
		padding: 0.5rem 1rem;
		cursor: pointer;
	}

	:global(:where(.settings-page) .save:disabled),
	:global(:where(.settings-page) .danger:disabled) {
		opacity: 0.5;
		cursor: default;
	}

	:global(:where(.settings-page) .danger-link) {
		align-self: flex-start;
		background: none;
		border: none;
		color: var(--color-error);
		text-decoration: underline;
		cursor: pointer;
		padding: 0;
		font-size: 0.85rem;
	}

	:global(:where(.settings-page) .confirm-actions) {
		display: flex;
		gap: 0.5rem;
		align-items: center;
	}

	:global(:where(.settings-page) .confirm-actions .cancel) {
		background: none;
		border: none;
		color: var(--color-text-muted);
		cursor: pointer;
		padding: 0;
		font-size: 0.85rem;
	}

	:global(:where(.settings-page) .danger) {
		background: var(--color-error);
		color: var(--color-surface);
		border: none;
		border-radius: 0.5rem;
		padding: 0.4rem 0.75rem;
		cursor: pointer;
		font-size: 0.85rem;
	}

	:global(:where(.settings-page) .hint) {
		color: var(--color-text-muted);
		margin: 0.25rem 0 0;
		overflow-wrap: break-word;
	}

	:global(:where(.settings-page) .hint.error) {
		color: var(--color-error);
	}

	:global(:where(.settings-page) .hint.ok) {
		color: var(--color-success, #4caf50);
	}

	:global(:where(.settings-page) .section-header-row) {
		display: flex;
		justify-content: space-between;
		align-items: flex-start;
		gap: 1rem;
		flex-wrap: wrap;
	}

	:global(:where(.settings-page) .save.small) {
		padding: 0.35rem 0.75rem;
		font-size: 0.85rem;
	}
</style>
