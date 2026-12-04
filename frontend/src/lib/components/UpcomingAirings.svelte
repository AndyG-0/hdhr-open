<script lang="ts">
	import { untrack } from 'svelte';
	import { _ } from 'svelte-i18n';
	import { api, type HDHomeRunRecordingRule, type ScheduledAiring } from '#lib/api.ts';
	import { ruleSourceLabel } from '#lib/rule-source.ts';

	interface Props {
		/** Only to reload when they change: the airings follow from the rules. */
		rules: HDHomeRunRecordingRule[];
		/** Called when skipping an airing also removed the rule it belonged to. */
		onRulesChanged: () => void;
	}

	let { rules, onRulesChanged }: Props = $props();

	// The server works out a changed rule's airings just after it answers.
	const RELOAD_DELAY_MS = 2000;

	let airings = $state<ScheduledAiring[]>([]);
	let savingId = $state<string | null>(null);
	let error = $state<string | null>(null);

	async function load() {
		try {
			airings = await api.listScheduledAirings();
		} catch {
			// The rules above still show what is set to record.
		}
	}

	$effect(() => {
		void rules;
		untrack(load);
		const timer = setTimeout(load, RELOAD_DELAY_MS);
		return () => clearTimeout(timer);
	});

	async function toggle(airing: ScheduledAiring) {
		error = null;
		savingId = airing.id;
		try {
			airings = await api.setAiringSkipped(airing.id, airing.status !== 'cancelled');
			if (!airings.some((a) => a.id === airing.id)) onRulesChanged();
		} catch (err) {
			error = err instanceof Error && err.message ? err.message : $_('common.connection_save_error');
		} finally {
			savingId = null;
		}
	}

	function formatStart(seconds: number): string {
		return new Date(seconds * 1000).toLocaleString([], {
			weekday: 'short',
			month: 'short',
			day: 'numeric',
			hour: 'numeric',
			minute: '2-digit',
		});
	}
</script>

{#if error}
	<p class="error">{error}</p>
{/if}
{#if airings.length > 0}
	<details class="upcoming">
		<summary>{$_('hdhomerun.detail.upcoming_airings', { values: { count: airings.length } })}</summary>
		<ul>
			{#each airings as airing (airing.id)}
				<li class:skipped={airing.status === 'cancelled'}>
					<span class="title">
						{airing.title}{#if airing.episode_title}<span class="episode"> · {airing.episode_title}</span>{/if}
					</span>
					<span class="when">{formatStart(airing.start)} · {airing.channel_number}</span>
					{#if airing.rule_source}
						{@const ruleLabel = ruleSourceLabel($_, airing.rule_source, airing.rule_title)}
						{#if ruleLabel}<span class="rule">{ruleLabel}</span>{/if}
					{/if}
					{#if airing.status === 'in_progress'}
						<span class="status">{$_('hdhomerun.tile.recording_badge')}</span>
					{:else}
						{#if airing.status === 'cancelled'}
							<span class="status">{$_('hdhomerun.detail.skipped_badge')}</span>
						{/if}
						<button
							type="button"
							disabled={savingId !== null}
							onclick={() => toggle(airing)}
							title={airing.status === 'cancelled' ? undefined : $_('hdhomerun.detail.skip_airing_hint')}
						>
							{airing.status === 'cancelled'
								? $_('hdhomerun.detail.unskip_airing')
								: $_('hdhomerun.detail.skip_airing')}
						</button>
					{/if}
				</li>
			{/each}
		</ul>
	</details>
{/if}

<style>
	.error {
		color: var(--color-error, #e05a5a);
	}

	.upcoming {
		margin: 0 0 1.5rem;
	}

	summary {
		cursor: pointer;
		font-weight: 600;
		padding: 0.4rem 0;
	}

	ul {
		list-style: none;
		margin: 0.25rem 0 0;
		padding: 0;
		display: flex;
		flex-direction: column;
		gap: 0.35rem;
	}

	li {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.3rem 1rem;
		background: var(--color-surface);
		border: 1px solid var(--color-border);
		border-radius: 0.5rem;
		padding: 0.45rem 0.85rem;
		font-size: 0.85rem;
	}

	.title {
		flex: 1 1 14rem;
		min-width: 0;
		overflow-wrap: anywhere;
		font-weight: 600;
	}

	.episode,
	.when,
	.rule,
	.status {
		color: var(--color-text-muted);
		font-weight: 400;
	}

	li.skipped .title {
		text-decoration: line-through;
		color: var(--color-text-muted);
	}

	button {
		background: none;
		border: 1px solid var(--color-border);
		color: var(--color-text);
		border-radius: 0.4rem;
		padding: 0.25rem 0.6rem;
		font-size: 0.8rem;
		cursor: pointer;
	}
</style>
