<script lang="ts">
	import type { HDHomeRunTuner } from '#lib/api.ts';
	import { _ } from 'svelte-i18n';

	interface Props {
		tuner: HDHomeRunTuner;
		terminating: boolean;
		onConfirm: () => void;
		onClose: () => void;
	}

	let { tuner, terminating, onConfirm, onClose }: Props = $props();
</script>

<div
	class="tuner-modal-backdrop"
	onclick={onClose}
	onkeydown={(e) => e.key === 'Escape' && onClose()}
	role="dialog"
	aria-modal="true"
	tabindex="-1"
>
	<!-- svelte-ignore a11y_click_events_have_key_events -->
	<div class="tuner-modal-card" onclick={(e) => e.stopPropagation()} role="presentation">
		<h3 class="tuner-modal-title">
			{$_('hdhomerun.detail.tuner_terminate_modal_title', { values: { index: tuner.index } })}
		</h3>
		<div class="tuner-modal-body">
			{#if tuner.warning}
				<div class="tuner-warning-callout" class:danger={tuner.warning.severity === 'danger'}>
					<p>{tuner.warning.message}</p>
				</div>
			{:else}
				<p>{$_('hdhomerun.detail.tuner_terminate_modal_body')}</p>
			{/if}
		</div>
		<div class="tuner-modal-actions">
			<button
				type="button"
				class="button-secondary"
				disabled={terminating}
				onclick={onClose}
			>
				{$_('hdhomerun.detail.tuner_terminate_modal_cancel')}
			</button>
			<button
				type="button"
				class="button-danger"
				disabled={terminating}
				onclick={onConfirm}
			>
				{#if terminating}
					{$_('hdhomerun.detail.tuner_terminating')}
				{:else}
					{$_('hdhomerun.detail.tuner_terminate_modal_confirm')}
				{/if}
			</button>
		</div>
	</div>
</div>

<style>
	.tuner-modal-backdrop {
		position: fixed;
		inset: 0;
		background: rgba(0, 0, 0, 0.65);
		display: flex;
		align-items: center;
		justify-content: center;
		z-index: 1000;
		padding: 1rem;
	}

	.tuner-modal-card {
		background: var(--color-surface);
		border: 1px solid var(--color-border);
		border-radius: 0.75rem;
		max-width: 28rem;
		width: 100%;
		padding: 1.25rem;
		box-shadow: 0 8px 32px rgba(0, 0, 0, 0.4);
		display: flex;
		flex-direction: column;
		gap: 1rem;
	}

	.tuner-modal-title {
		margin: 0;
		font-size: 1.15rem;
		font-weight: 600;
		color: var(--color-text);
	}

	.tuner-modal-body {
		font-size: 0.9rem;
		color: var(--color-text);
		line-height: 1.4;
	}

	.tuner-warning-callout {
		padding: 0.75rem;
		border-radius: 0.5rem;
		background: rgba(229, 160, 13, 0.12);
		border: 1px solid rgba(229, 160, 13, 0.35);
		color: var(--color-text);
	}

	.tuner-warning-callout.danger {
		background: rgba(224, 90, 90, 0.12);
		border-color: rgba(224, 90, 90, 0.35);
	}

	.tuner-warning-callout p {
		margin: 0;
	}

	.tuner-modal-actions {
		display: flex;
		justify-content: flex-end;
		gap: 0.5rem;
	}

	.tuner-modal-actions .button-secondary {
		padding: 0.45rem 0.9rem;
		border-radius: 0.375rem;
		background: transparent;
		border: 1px solid var(--color-border);
		color: var(--color-text);
		cursor: pointer;
	}

	.tuner-modal-actions .button-danger {
		padding: 0.45rem 0.9rem;
		border-radius: 0.375rem;
		background: #e05a5a;
		border: 1px solid #e05a5a;
		color: #fff;
		font-weight: 500;
		cursor: pointer;
	}

	.tuner-modal-actions .button-danger:disabled,
	.tuner-modal-actions .button-secondary:disabled {
		opacity: 0.5;
		cursor: not-allowed;
	}
</style>
