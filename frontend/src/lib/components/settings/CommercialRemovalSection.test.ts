import { render, screen, fireEvent, waitFor } from '@testing-library/svelte';
import { describe, expect, it, vi, beforeEach } from 'vitest';

const { updateSettings } = vi.hoisted(() => ({ updateSettings: vi.fn() }));

vi.mock('#lib/api.ts', () => ({ api: { updateSettings } }));

import CommercialRemovalSection from './CommercialRemovalSection.svelte';

const ACKNOWLEDGE = 'I understand that removing commercials can permanently lose part of a recording';
const ALWAYS = 'Always, unless a recording rule says never';
const SAVE = 'Save commercial removal';

function props(overrides = {}) {
	return { initialMode: 'none', initialAcknowledged: false, initialRetentionDays: '0', ...overrides };
}

beforeEach(() => {
	vi.clearAllMocks();
	updateSettings.mockResolvedValue({});
});

describe('CommercialRemovalSection', () => {
	it('shows the risk and keeps automatic removal off until it is acknowledged', async () => {
		render(CommercialRemovalSection, props());

		expect(screen.getByText(/can mistake part of the show for a commercial/)).toBeInTheDocument();
		await waitFor(() => expect(screen.getByLabelText(/Never \(only when asked/)).toBeChecked());
		expect(screen.getByLabelText(ALWAYS)).toBeDisabled();

		await fireEvent.click(screen.getByLabelText(ACKNOWLEDGE));
		await fireEvent.click(screen.getByLabelText(ALWAYS));
		await fireEvent.click(screen.getByLabelText(ACKNOWLEDGE));

		expect(screen.getByText(/Tick the acknowledgment/)).toBeInTheDocument();
		expect(screen.getByRole('button', { name: SAVE })).toBeDisabled();
	});

	it('saves the mode with the acknowledgment', async () => {
		render(CommercialRemovalSection, props());

		await fireEvent.click(screen.getByLabelText(ACKNOWLEDGE));
		await fireEvent.click(screen.getByLabelText('Only for recording rules set to always'));
		await fireEvent.click(screen.getByRole('button', { name: SAVE }));

		await waitFor(() =>
			expect(updateSettings).toHaveBeenCalledWith({
				commercial_cut_mode: 'per_rule',
				commercial_cut_risk_acknowledged: true,
				recording_original_retention_days: '0',
			}),
		);
		expect(await screen.findByText('Saved.')).toBeInTheDocument();
	});

	it('seeds and saves the days originals are kept', async () => {
		render(
			CommercialRemovalSection,
			props({ initialMode: 'all', initialAcknowledged: true, initialRetentionDays: '14' }),
		);

		const days = screen.getByLabelText('Days to keep originals');
		await waitFor(() => expect(days).toHaveValue(14));
		expect(screen.getByLabelText(ALWAYS)).toBeChecked();

		await fireEvent.input(days, { target: { value: '0' } });
		expect(screen.getByText(/whole number of days/)).toBeInTheDocument();
		expect(screen.getByRole('button', { name: SAVE })).toBeDisabled();

		await fireEvent.input(days, { target: { value: '7' } });
		await fireEvent.click(screen.getByRole('button', { name: SAVE }));

		await waitFor(() =>
			expect(updateSettings).toHaveBeenCalledWith({
				commercial_cut_mode: 'all',
				commercial_cut_risk_acknowledged: true,
				recording_original_retention_days: '7',
			}),
		);
	});

	it('keeps originals until discarded when chosen', async () => {
		render(CommercialRemovalSection, props({ initialRetentionDays: '14' }));
		await waitFor(() => expect(screen.getByLabelText('Days to keep originals')).toHaveValue(14));

		await fireEvent.click(screen.getByLabelText('Until someone discards or restores them'));
		await fireEvent.click(screen.getByRole('button', { name: SAVE }));

		await waitFor(() =>
			expect(updateSettings).toHaveBeenCalledWith(expect.objectContaining({ recording_original_retention_days: '0' })),
		);
	});
});
