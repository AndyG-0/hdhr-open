import { render, screen, fireEvent, waitFor } from '@testing-library/svelte';
import { describe, expect, it, vi, beforeEach } from 'vitest';

const { updateSettings } = vi.hoisted(() => ({ updateSettings: vi.fn() }));

vi.mock('#lib/api.ts', () => ({ api: { updateSettings } }));

import FreeSeriesWorkaroundSection from './FreeSeriesWorkaroundSection.svelte';

const LABEL = 'Schedule recurring recordings on the HDHomeRun DVR for free accounts';

beforeEach(() => {
	vi.clearAllMocks();
	updateSettings.mockResolvedValue({});
});

describe('FreeSeriesWorkaroundSection', () => {
	it('is off by default and shows the unofficial disclaimer', () => {
		render(FreeSeriesWorkaroundSection, { initialEnabled: null });

		expect(screen.getByLabelText(LABEL)).not.toBeChecked();
		expect(screen.getByText(/isn't supported or endorsed by SiliconDust/)).toBeInTheDocument();
	});

	it('seeds from the saved setting', async () => {
		render(FreeSeriesWorkaroundSection, { initialEnabled: 'true' });

		await waitFor(() => expect(screen.getByLabelText(LABEL)).toBeChecked());
	});

	it('saves the opt-in', async () => {
		render(FreeSeriesWorkaroundSection, { initialEnabled: 'false' });

		await fireEvent.click(screen.getByLabelText(LABEL));
		await fireEvent.click(screen.getByRole('button', { name: 'Save Series Workaround' }));

		await waitFor(() =>
			expect(updateSettings).toHaveBeenCalledWith({ hdhomerun_free_series_workaround_enabled: 'true' }),
		);
		expect(await screen.findByText('Saved.')).toBeInTheDocument();
	});
});
