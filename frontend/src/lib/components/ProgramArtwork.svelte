<script lang="ts">
	import { api, type ProgramArtworkSource } from '#lib/api.ts';
	import { isLogoArtwork } from '#lib/logo-artwork.ts';
	import type { Snippet } from 'svelte';
	import { _ } from 'svelte-i18n';

	interface Props {
		program: ProgramArtworkSource;
		// A poster beside the program's details, or a banner above them.
		layout?: 'poster' | 'banner';
		// Shown when there is no picture.
		placeholder?: Snippet;
	}

	let { program, layout = 'poster', placeholder }: Props = $props();

	// Each picture has an element of its own, so that a late error isn't taken for the next picture's.
	type Artwork = { urls: string[]; logo: boolean };

	const candidates = $derived.by(() => {
		const found: Artwork[] = [];
		if (program.matchup_logos) found.push({ urls: program.matchup_logos, logo: true });
		if (program.image_url) found.push({ urls: [program.image_url], logo: isLogoArtwork(program.image_url) });
		if (program.league_logo_url) found.push({ urls: [api.artworkUrl(program.league_logo_url)], logo: true });
		return found;
	});

	let failedUrls = $state<string[]>([]);
	const artwork = $derived(candidates.find((candidate) => !candidate.urls.some((url) => failedUrls.includes(url))));
</script>

{#if artwork?.urls.length === 2}
	<div
		class="program-artwork logo matchup {layout}"
		role="img"
		aria-label={program.episode_title
			? $_('hdhomerun.detail.matchup_logos_named', { values: { matchup: program.episode_title } })
			: $_('hdhomerun.detail.matchup_logos')}
	>
		{#each artwork.urls as url, index (url)}
			{#if index === 1}<span aria-hidden="true">{$_('hdhomerun.detail.matchup_versus')}</span>{/if}
			<img src={url} alt="" onerror={() => failedUrls.push(url)} />
		{/each}
	</div>
{:else if artwork}
	{#each artwork.urls as url (url)}
		<img
			class="program-artwork {layout}"
			class:logo={artwork.logo}
			src={url}
			alt=""
			onerror={() => failedUrls.push(url)}
		/>
	{/each}
{:else}
	{@render placeholder?.()}
{/if}

<style>
	.program-artwork {
		display: block;
		width: 100%;
		object-fit: cover;
		background: var(--color-surface-hover, rgba(255, 255, 255, 0.05));
	}

	.poster {
		aspect-ratio: 2 / 3;
		border-radius: 0.35rem;
		margin-bottom: 0.6rem;
	}

	.banner {
		height: 100%;
		max-height: 180px;
		border: 1px solid var(--color-border);
		border-radius: 0.6rem;
	}

	.logo {
		box-sizing: border-box;
		object-fit: contain;
		padding: 0.75rem;
		background: #f1f5f9;
	}

	.matchup {
		display: flex;
		align-items: center;
		justify-content: center;
		gap: 0.35rem;
	}

	.matchup.poster {
		flex-direction: column;
	}

	.matchup.banner {
		height: 180px;
		gap: 1.5rem;
	}

	.matchup img {
		flex: 1 1 0;
		min-width: 0;
		min-height: 0;
		width: 100%;
		height: 100%;
		object-fit: contain;
	}

	.matchup.banner img {
		flex: 0 1 140px;
	}

	.matchup span {
		font-size: 0.85rem;
		font-weight: 700;
		color: #475569;
	}
</style>
