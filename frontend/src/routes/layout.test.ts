import { render, screen } from '@testing-library/svelte';
import { createRawSnippet } from 'svelte';
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { get } from 'svelte/store';

const { goto, currentUser, setupStatus, getPreferences, pageState, getNetworkIntegration } = vi.hoisted(() => ({
	goto: vi.fn(),
	currentUser: vi.fn(),
	setupStatus: vi.fn(),
	getPreferences: vi.fn(),
	getNetworkIntegration: vi.fn(),
	pageState: { url: new URL('http://localhost/') },
}));
vi.mock('$app/navigation', () => ({ goto }));
vi.mock('$app/state', () => ({ page: pageState }));
vi.mock('#lib/api.ts', () => ({
	api: {
		currentUser,
		logoutUser: vi.fn(),
		setupStatus,
		getPreferences,
		getNetworkIntegration,
		getDiscovery: vi.fn().mockResolvedValue({ enabled: false, has_profile: false, items: [] }),
	},
	describeFetchError: (error: unknown) => (error instanceof TypeError ? 'network' : 'server'),
}));

import Layout from './+layout.svelte';
import { user, userLoaded } from '#lib/stores/user.ts';
import { needsSetup, setupStatusLoaded, setupStatusError } from '#lib/stores/setup.ts';

function emptyChildren() {
	return createRawSnippet(() => ({ render: () => '<div data-testid="app-content"></div>' }));
}

async function flush() {
	await new Promise((resolve) => setTimeout(resolve, 0));
	await new Promise((resolve) => setTimeout(resolve, 0));
}

describe('+layout.svelte', () => {
	beforeEach(() => {
		vi.clearAllMocks();
		pageState.url = new URL('http://localhost/');
		user.set(null);
		userLoaded.set(false);
		needsSetup.set(false);
		setupStatusLoaded.set(false);
		setupStatusError.set(null);
		getNetworkIntegration.mockResolvedValue({ settings: {} });
		getPreferences.mockReturnValue(new Promise(() => {}));
	});

	it('redirects to /setup on a fresh install with no admin yet', async () => {
		setupStatus.mockResolvedValue({ needs_setup: true });
		currentUser.mockRejectedValue(new Error('401'));

		render(Layout, { props: { children: emptyChildren() } });
		await flush();

		expect(goto).toHaveBeenCalledWith('/setup');
	});

	it('redirects away from /setup once setup has already been completed', async () => {
		pageState.url = new URL('http://localhost/setup');
		setupStatus.mockResolvedValue({ needs_setup: false });
		currentUser.mockRejectedValue(new Error('401'));

		render(Layout, { props: { children: emptyChildren() } });
		await flush();

		expect(goto).toHaveBeenCalledWith('/login');
	});

	it('redirects to /login when setup is complete and there is no session', async () => {
		setupStatus.mockResolvedValue({ needs_setup: false });
		currentUser.mockRejectedValue(new Error('401'));

		render(Layout, { props: { children: emptyChildren() } });
		await flush();

		expect(goto).toHaveBeenCalledWith('/login');
	});

	it('does not redirect once a session is present', async () => {
		setupStatus.mockResolvedValue({ needs_setup: false });
		currentUser.mockResolvedValue({ id: 'u1', name: 'Alice', avatar: null, role: 'admin' });

		render(Layout, { props: { children: emptyChildren() } });
		await flush();

		expect(goto).not.toHaveBeenCalled();
		expect(get(user)).toEqual({ id: 'u1', name: 'Alice', avatar: null, role: 'admin' });
	});

	it('shows an unreachable-backend message and does not redirect when the backend is unreachable', async () => {
		setupStatus.mockRejectedValue(new TypeError('Failed to fetch'));
		currentUser.mockRejectedValue(new TypeError('Failed to fetch'));

		render(Layout, { props: { children: emptyChildren() } });
		await flush();

		expect(screen.getByText('Could not reach the HDHR Open backend')).toBeInTheDocument();
		expect(screen.queryByTestId('app-content')).not.toBeInTheDocument();
		expect(goto).not.toHaveBeenCalled();
	});

	it('has a short label for Ask AI on narrow screens, under the full name', async () => {
		getNetworkIntegration.mockResolvedValue({ settings: { has_api_key: true, model: 'm' } });
		setupStatus.mockResolvedValue({ needs_setup: false });
		currentUser.mockResolvedValue({ id: 'u1', name: 'Alice', avatar: null, role: 'admin' });

		render(Layout, { props: { children: emptyChildren() } });

		const button = await screen.findByRole('button', { name: 'Ask AI' });
		expect(button.querySelector('.label-full')).toHaveTextContent('Ask AI');
		expect(button.querySelector('.label-short')).toHaveTextContent(/^AI$/);
	});

	it('suppresses top navigation on /player', async () => {
		pageState.url = new URL('http://localhost/player');
		setupStatus.mockResolvedValue({ needs_setup: false });
		currentUser.mockResolvedValue({ id: 'u1', name: 'Alice', avatar: null, role: 'admin' });

		render(Layout, { props: { children: emptyChildren() } });
		await flush();

		expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
		expect(screen.getByTestId('app-content')).toBeInTheDocument();
	});
});
