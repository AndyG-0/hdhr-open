import { render, screen, fireEvent } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { getServicesHealth, testServiceConnection } = vi.hoisted(() => ({
	getServicesHealth: vi.fn(),
	testServiceConnection: vi.fn(),
}));

vi.mock('#lib/api.ts', () => ({ api: { getServicesHealth, testServiceConnection } }));

import ConnectionTest from './ConnectionTest.svelte';

const FAILING = { failing: true, error: 'The key is not accepted (HTTP 403)', last_success: null, last_error: 1000 };

beforeEach(() => {
	vi.clearAllMocks();
	getServicesHealth.mockResolvedValue({});
});

describe('ConnectionTest', () => {
	it('says a service is failing before any test', async () => {
		getServicesHealth.mockResolvedValue({ thesportsdb: FAILING });
		render(ConnectionTest, { service: 'thesportsdb' });
		expect(await screen.findByText(/Failing: The key is not accepted \(HTTP 403\)/)).toBeInTheDocument();
	});

	it("does not show another service's failure", async () => {
		getServicesHealth.mockResolvedValue({ thesportsdb: FAILING });
		render(ConnectionTest, { service: 'tmdb' });
		await vi.waitFor(() => expect(getServicesHealth).toHaveBeenCalled());
		expect(screen.queryByRole('status')).toBeNull();
	});

	it('tests the unsaved values', async () => {
		testServiceConnection.mockResolvedValue({ ok: true, detail: 'TMDB', error: null });
		render(ConnectionTest, { service: 'tmdb', payload: () => ({ api_key: 'typed' }) });
		await fireEvent.click(screen.getByRole('button', { name: 'Test connection' }));
		expect(await screen.findByText('Connection works.')).toBeInTheDocument();
		expect(testServiceConnection).toHaveBeenCalledWith('tmdb', { api_key: 'typed' });
	});

	it('shows why a test failed', async () => {
		testServiceConnection.mockResolvedValue({ ok: false, detail: null, error: 'The service could not be reached' });
		render(ConnectionTest, { service: 'espn' });
		await fireEvent.click(screen.getByRole('button', { name: 'Test connection' }));
		expect(await screen.findByText('The service could not be reached')).toBeInTheDocument();
	});

	it('forgets a result once the settings are saved', async () => {
		testServiceConnection.mockResolvedValue({ ok: false, detail: null, error: 'Nope' });
		const { rerender } = render(ConnectionTest, { service: 'espn', version: 0 });
		await fireEvent.click(screen.getByRole('button', { name: 'Test connection' }));
		await screen.findByText('Nope');
		await rerender({ service: 'espn', version: 1 });
		expect(screen.queryByText('Nope')).toBeNull();
	});

	it('reports an unreachable backend', async () => {
		testServiceConnection.mockRejectedValue(new Error('down'));
		render(ConnectionTest, { service: 'espn' });
		await fireEvent.click(screen.getByRole('button', { name: 'Test connection' }));
		expect(await screen.findByText('Could not reach the backend.')).toBeInTheDocument();
	});
});
