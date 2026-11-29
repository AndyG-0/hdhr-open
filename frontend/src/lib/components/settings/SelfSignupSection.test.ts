import { render, screen, fireEvent, waitFor } from '@testing-library/svelte';
import { describe, expect, it, vi, beforeEach } from 'vitest';

const { updateSettings } = vi.hoisted(() => ({ updateSettings: vi.fn() }));

vi.mock('#lib/api.ts', () => ({ api: { updateSettings } }));

import SelfSignupSection from './SelfSignupSection.svelte';

const LABEL = 'Let people add their own profile';

beforeEach(() => {
	vi.clearAllMocks();
	updateSettings.mockResolvedValue({});
});

describe('SelfSignupSection', () => {
	it('is off by default', () => {
		render(SelfSignupSection, { initialEnabled: null });

		expect(screen.getByLabelText(LABEL)).not.toBeChecked();
	});

	it('seeds from the saved setting', async () => {
		render(SelfSignupSection, { initialEnabled: 'true' });

		await waitFor(() => expect(screen.getByLabelText(LABEL)).toBeChecked());
	});

	it('saves the setting', async () => {
		render(SelfSignupSection, { initialEnabled: 'false' });

		await fireEvent.click(screen.getByLabelText(LABEL));
		await fireEvent.click(screen.getByRole('button', { name: 'Save self-signup' }));

		await waitFor(() =>
			expect(updateSettings).toHaveBeenCalledWith({ allow_self_signup: 'true' }),
		);
		expect(await screen.findByText('Saved.')).toBeInTheDocument();
	});
});
