import { render, screen, fireEvent, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { updateNetworkIntegration, getServicesHealth, testServiceConnection } = vi.hoisted(() => ({
	updateNetworkIntegration: vi.fn(),
	getServicesHealth: vi.fn(),
	testServiceConnection: vi.fn(),
}));

vi.mock('#lib/api.ts', () => ({
	api: { updateNetworkIntegration, getServicesHealth, testServiceConnection },
}));

import SportsDataSection from './SportsDataSection.svelte';

const LABEL = 'TheSportsDB API key (optional)';

beforeEach(() => {
	vi.clearAllMocks();
	getServicesHealth.mockResolvedValue({});
	testServiceConnection.mockResolvedValue({ ok: true, detail: null, error: null });
});

describe('SportsDataSection', () => {
	it('tests ESPN and TheSportsDB separately', async () => {
		render(SportsDataSection, { initialHasApiKey: false });
		const [espn, thesportsdb] = screen.getAllByRole('button', { name: 'Test connection' });
		await fireEvent.click(espn);
		await waitFor(() => expect(testServiceConnection).toHaveBeenLastCalledWith('espn', {}));
		await fireEvent.input(screen.getByLabelText(LABEL), { target: { value: ' abc ' } });
		await fireEvent.click(thesportsdb);
		await waitFor(() =>
			expect(testServiceConnection).toHaveBeenLastCalledWith('thesportsdb', { api_key: 'abc' }),
		);
	});

	it('saves a key and can go back to the free one', async () => {
		updateNetworkIntegration.mockResolvedValueOnce({ settings: { has_api_key: true } });
		updateNetworkIntegration.mockResolvedValueOnce({ settings: { has_api_key: false } });
		render(SportsDataSection, { initialHasApiKey: false });
		const input = screen.getByLabelText(LABEL);
		expect(input).toHaveAttribute('placeholder', 'Using the free key');

		await fireEvent.input(input, { target: { value: 'abc' } });
		await fireEvent.click(screen.getByRole('button', { name: 'Save' }));
		expect(updateNetworkIntegration).toHaveBeenCalledWith('thesportsdb', { api_key: 'abc' });

		await fireEvent.click(await screen.findByRole('button', { name: 'Use the free key' }));
		expect(updateNetworkIntegration).toHaveBeenLastCalledWith('thesportsdb', { api_key: '' });
		await waitFor(() => expect(input).toHaveAttribute('placeholder', 'Using the free key'));
	});
});
