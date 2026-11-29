<script lang="ts">
	import { goto } from '$app/navigation';
	import { api, ApiError } from '#lib/api.ts';
	import { user, logout } from '#lib/stores/user.ts';
	import { _ } from 'svelte-i18n';
	import { get } from 'svelte/store';
	import { SaveState } from '#lib/save-state.svelte.ts';
	import { loadOnceWhen } from '#lib/load-once.svelte.ts';

	let profileNameInput = $state('');
	let profileAvatarInput = $state('');
	let profilePinInput = $state('');
	let currentPinInput = $state('');
	const profileHasPin = $derived($user?.has_pin ?? false);
	const profileState = new SaveState();
	let confirmingDeleteProfile = $state(false);
	let deletingProfile = $state(false);

	// $user loads asynchronously (see +layout.svelte's gate), so seed these
	// inputs the first time it becomes available rather than in onMount.
	loadOnceWhen(
		() => !!$user,
		() => {
			profileNameInput = $user!.name;
			profileAvatarInput = $user!.avatar ?? '';
		},
	);

	function currentPinMissing(): boolean {
		if (!profileHasPin || currentPinInput) return false;
		profileState.error = get(_)('settings.profile.current_pin_required');
		return true;
	}

	async function saveProfile() {
		if (profilePinInput && !/^\d{4,8}$/.test(profilePinInput)) {
			profileState.error = get(_)('settings.profile.pin_invalid');
			return;
		}
		if (profilePinInput && currentPinMissing()) return;
		const partial: Parameters<typeof api.updateUser>[0] = {
			name: profileNameInput.trim(),
			avatar: profileAvatarInput.trim(),
		};
		if (profilePinInput) {
			partial.pin = profilePinInput;
			if (profileHasPin) partial.current_pin = currentPinInput;
		}
		await updateProfile(partial, get(_)('settings.profile.save_error'));
	}

	async function clearPin() {
		if (currentPinMissing()) return;
		await updateProfile({ pin: '', current_pin: currentPinInput }, get(_)('settings.profile.clear_pin_error'));
	}

	async function updateProfile(partial: Parameters<typeof api.updateUser>[0], errorMessage: string) {
		let wrongPin = false;
		await profileState.run(async () => {
			try {
				user.set(await api.updateUser(partial));
			} catch (err) {
				wrongPin = err instanceof ApiError && err.status === 403;
				throw err;
			}
			profilePinInput = '';
			currentPinInput = '';
		}, errorMessage);
		if (wrongPin) profileState.error = get(_)('settings.profile.current_pin_incorrect');
	}

	async function deleteProfile() {
		deletingProfile = true;
		profileState.error = null;
		try {
			await api.deleteUser();
			await logout().catch(() => {});
			goto('/login');
		} catch {
			profileState.error = get(_)('settings.profile.delete_error');
			deletingProfile = false;
			confirmingDeleteProfile = false;
		}
	}
</script>

<section>
	<h3>{$_('settings.profile.heading')}</h3>
	<label>
		{$_('settings.profile.name_label')}
		<input type="text" bind:value={profileNameInput} maxlength="40" />
	</label>
	<label>
		{$_('settings.profile.avatar_label')}
		<input type="text" bind:value={profileAvatarInput} placeholder="🐱" maxlength="8" />
	</label>
	{#if profileHasPin}
		<label>
			{$_('settings.profile.current_pin_label')}
			<input
				type="password"
				inputmode="numeric"
				autocomplete="current-password"
				bind:value={currentPinInput}
				maxlength="8"
			/>
		</label>
	{/if}
	<label>
		{$_('settings.profile.pin_label')}
		<input
			type="password"
			inputmode="numeric"
			bind:value={profilePinInput}
			placeholder={profileHasPin ? $_('common.password_set_hint') : $_('settings.profile.pin_not_set')}
			maxlength="8"
		/>
	</label>
	{#if $user?.role === 'admin' && !profileHasPin}
		<p class="hint error">{$_('settings.profile.admin_pin_required')}</p>
	{:else if profileHasPin && $user?.role !== 'admin'}
		<button class="clear" disabled={profileState.saving} onclick={clearPin}>{$_('settings.profile.clear_pin')}</button>
	{/if}
	{#if profileState.error}
		<p class="hint error">{profileState.error}</p>
	{/if}
	{#if profileState.saved}
		<p class="hint">{$_('common.saved')}</p>
	{/if}
	<button class="save" disabled={profileState.saving || !profileNameInput.trim()} onclick={saveProfile}>
		{profileState.saving ? $_('common.saving') : $_('settings.profile.save')}
	</button>

	{#if confirmingDeleteProfile}
		<p class="hint error">{$_('settings.profile.delete_confirm')}</p>
		<div class="confirm-actions">
			<button class="cancel" onclick={() => (confirmingDeleteProfile = false)} disabled={deletingProfile}>
				{$_('common.cancel')}
			</button>
			<button class="danger" onclick={deleteProfile} disabled={deletingProfile}>
				{deletingProfile ? $_('settings.profile.deleting') : $_('settings.profile.delete')}
			</button>
		</div>
	{:else}
		<button class="danger-link" onclick={() => (confirmingDeleteProfile = true)}
			>{$_('settings.profile.delete_link')}</button
		>
	{/if}
</section>
