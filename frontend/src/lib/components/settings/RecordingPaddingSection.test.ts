import { render, screen, fireEvent, waitFor } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';

const { updateSettings } = vi.hoisted(() => ({ updateSettings: vi.fn() }));

vi.mock('#lib/api.ts', () => ({ api: { updateSettings } }));

import RecordingPaddingSection from './RecordingPaddingSection.svelte';

describe('RecordingPaddingSection', () => {
	it('shows the current defaults in seconds', () => {
		render(RecordingPaddingSection, { initialStartSeconds: 30, initialEndSeconds: 120 });
		expect(screen.getByLabelText('Start early (seconds)')).toHaveValue(30);
		expect(screen.getByLabelText('End late (seconds)')).toHaveValue(120);
	});

	it('saves both values as whole, clamped seconds', async () => {
		updateSettings.mockResolvedValue({});
		render(RecordingPaddingSection, { initialStartSeconds: 0, initialEndSeconds: 0 });

		await fireEvent.input(screen.getByLabelText('Start early (seconds)'), { target: { value: '45' } });
		await fireEvent.input(screen.getByLabelText('End late (seconds)'), { target: { value: '-5' } });
		await fireEvent.click(screen.getByRole('button', { name: 'Save default padding' }));

		await waitFor(() =>
			expect(updateSettings).toHaveBeenCalledWith({
				default_start_padding_seconds: 45,
				default_end_padding_seconds: 0,
			}),
		);
		expect(await screen.findByText('Saved.')).toBeInTheDocument();
	});

	it('shows an error when saving fails', async () => {
		updateSettings.mockRejectedValue(new Error('nope'));
		render(RecordingPaddingSection, { initialStartSeconds: 0, initialEndSeconds: 0 });

		await fireEvent.click(screen.getByRole('button', { name: 'Save default padding' }));

		expect(await screen.findByText('Could not save default recording padding.')).toBeInTheDocument();
	});
});
