import { render, screen, fireEvent, waitFor } from '@testing-library/svelte';
import { describe, expect, it, vi, beforeEach } from 'vitest';

const { updateUser, deleteUser, listUsers } = vi.hoisted(() => ({
	updateUser: vi.fn(),
	deleteUser: vi.fn(),
	listUsers: vi.fn(),
}));

vi.mock('#lib/api.ts', () => ({
	api: { updateUser, deleteUser, listUsers },
	ApiError: class extends Error {
		constructor(
			message: string,
			readonly status: number,
		) {
			super(message);
		}
	},
}));

const { goto } = vi.hoisted(() => ({ goto: vi.fn() }));
vi.mock('$app/navigation', () => ({ goto }));

const { logout } = vi.hoisted(() => ({ logout: vi.fn() }));
vi.mock('#lib/stores/user.ts', async () => {
	const actual = await vi.importActual<typeof import('#lib/stores/user.ts')>('#lib/stores/user.ts');
	return { ...actual, logout };
});

import { ApiError } from '#lib/api.ts';
import { user } from '#lib/stores/user.ts';
import ProfileSection from './ProfileSection.svelte';

beforeEach(() => {
	vi.clearAllMocks();
	user.set({ id: 'u1', name: 'Alice', avatar: '🐱', role: 'member', has_pin: false });
});

describe('ProfileSection', () => {
	it('seeds the name/avatar inputs from the current user', async () => {
		render(ProfileSection);
		expect(await screen.findByDisplayValue('Alice')).toBeInTheDocument();
		expect(screen.getByDisplayValue('🐱')).toBeInTheDocument();
	});

	it('saves profile changes', async () => {
		updateUser.mockResolvedValue({ id: 'u1', name: 'Bob', avatar: '🐱', role: 'member', has_pin: false });
		render(ProfileSection);

		const nameInput = await screen.findByDisplayValue('Alice');
		await fireEvent.input(nameInput, { target: { value: 'Bob' } });
		await fireEvent.click(screen.getByRole('button', { name: 'Save profile' }));

		await waitFor(() => expect(updateUser).toHaveBeenCalledWith({ name: 'Bob', avatar: '🐱' }));
	});

	it('rejects an invalid PIN before saving', async () => {
		render(ProfileSection);
		const pinInput = await screen.findByLabelText('PIN');
		await fireEvent.input(pinInput, { target: { value: '12' } });
		await fireEvent.click(screen.getByRole('button', { name: 'Save profile' }));

		expect(await screen.findByText('PIN must be 4-8 digits.')).toBeInTheDocument();
		expect(updateUser).not.toHaveBeenCalled();
	});

	it('offers to clear a PIN only to members', async () => {
		user.set({ id: 'u1', name: 'Alice', avatar: null, role: 'member', has_pin: true });
		const { unmount } = render(ProfileSection);
		expect(screen.getByRole('button', { name: 'Clear PIN' })).toBeInTheDocument();
		unmount();

		user.set({ id: 'u1', name: 'Alice', avatar: null, role: 'admin', has_pin: true });
		render(ProfileSection);
		expect(screen.queryByRole('button', { name: 'Clear PIN' })).not.toBeInTheDocument();
	});

	describe('with a PIN already set', () => {
		beforeEach(() => {
			user.set({ id: 'u1', name: 'Alice', avatar: '🐱', role: 'member', has_pin: true });
		});

		async function fill(label: string, value: string) {
			await fireEvent.input(await screen.findByLabelText(label), { target: { value } });
		}

		it('sends the current PIN with a new one', async () => {
			updateUser.mockResolvedValue({ id: 'u1', name: 'Alice', avatar: '🐱', role: 'member', has_pin: true });
			render(ProfileSection);
			await fill('Current PIN', '1234');
			await fill('PIN', '4321');
			await fireEvent.click(screen.getByRole('button', { name: 'Save profile' }));

			await waitFor(() =>
				expect(updateUser).toHaveBeenCalledWith({ name: 'Alice', avatar: '🐱', pin: '4321', current_pin: '1234' }),
			);
			await waitFor(() => expect(screen.getByLabelText('Current PIN')).toHaveValue(''));
		});

		it('leaves the current PIN out of other changes', async () => {
			updateUser.mockResolvedValue({ id: 'u1', name: 'Alice', avatar: '🐱', role: 'member', has_pin: true });
			render(ProfileSection);
			await fireEvent.click(screen.getByRole('button', { name: 'Save profile' }));

			await waitFor(() => expect(updateUser).toHaveBeenCalledWith({ name: 'Alice', avatar: '🐱' }));
		});

		it('asks for the current PIN before clearing it', async () => {
			render(ProfileSection);
			await fireEvent.click(screen.getByRole('button', { name: 'Clear PIN' }));

			expect(await screen.findByText(/Enter your current PIN/)).toBeInTheDocument();
			expect(updateUser).not.toHaveBeenCalled();
		});

		it('says so when the current PIN is wrong', async () => {
			updateUser.mockRejectedValue(new ApiError('Incorrect PIN', 403));
			render(ProfileSection);
			await fill('Current PIN', '0000');
			await fireEvent.click(screen.getByRole('button', { name: 'Clear PIN' }));

			expect(await screen.findByText('Current PIN is incorrect.')).toBeInTheDocument();
			expect(updateUser).toHaveBeenCalledWith({ pin: '', current_pin: '0000' });
		});
	});

	it('prompts an admin without a PIN to set one', async () => {
		user.set({ id: 'u1', name: 'Alice', avatar: null, role: 'admin', has_pin: false });
		render(ProfileSection);

		expect(screen.getByText(/Admins need a PIN/)).toBeInTheDocument();
	});

	it('deletes the profile after confirming', async () => {
		deleteUser.mockResolvedValue(undefined);
		logout.mockResolvedValue(undefined);
		render(ProfileSection);

		await screen.findByDisplayValue('Alice');
		await fireEvent.click(screen.getByRole('button', { name: 'Delete this profile' }));
		await fireEvent.click(screen.getByRole('button', { name: 'Delete profile' }));

		await waitFor(() => expect(deleteUser).toHaveBeenCalled());
		expect(logout).toHaveBeenCalled();
		expect(goto).toHaveBeenCalledWith('/login');
	});
});
