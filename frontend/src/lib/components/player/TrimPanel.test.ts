import { render, screen, fireEvent } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const {
	getRecordingTrim,
	startRecordingTrim,
	restoreRecordingOriginal,
	discardRecordingOriginal,
	removeRecordingCommercials,
} = vi.hoisted(() => ({
	getRecordingTrim: vi.fn(),
	startRecordingTrim: vi.fn(),
	restoreRecordingOriginal: vi.fn(),
	discardRecordingOriginal: vi.fn(),
	removeRecordingCommercials: vi.fn(),
}));

vi.mock('#lib/api.ts', () => ({
	api: {
		getRecordingTrim,
		startRecordingTrim,
		restoreRecordingOriginal,
		discardRecordingOriginal,
		removeRecordingCommercials,
	},
}));

import TrimPanel from './TrimPanel.svelte';

const IDLE = {
	state: 'idle',
	progress: null,
	error: null,
	has_original: false,
	original_size_bytes: null,
	file_size_bytes: 35_800_000_000,
	duration_seconds: 28803,
	suggested_end_seconds: null,
	operation: null,
	has_commercials: false,
	original_kept_until: null,
	original_retention_days: 0,
};
const RUNNING = { ...IDLE, state: 'running', progress: 0.42 };
const TRIMMED = { ...IDLE, has_original: true, original_size_bytes: 35_800_000_000, file_size_bytes: 16_000_000_000 };

function props(overrides = {}) {
	return { recordingId: 'rec', position: 0, duration: 28803, onReplaced: vi.fn(), onClose: vi.fn(), ...overrides };
}

beforeEach(() => {
	vi.clearAllMocks();
	getRecordingTrim.mockResolvedValue(IDLE);
});

afterEach(() => vi.useRealTimers());

describe('TrimPanel', () => {
	it('saves the marked ends', async () => {
		startRecordingTrim.mockResolvedValue(RUNNING);
		const view = render(TrimPanel, props({ position: 600 }));
		const save = await screen.findByRole('button', { name: 'Save' });
		expect(save).toBeDisabled();

		await fireEvent.click(screen.getByRole('button', { name: 'Start here' }));
		await view.rerender({ position: 13200 });
		await fireEvent.click(screen.getByRole('button', { name: 'End here' }));
		expect(screen.getByText(/New length: 3:30:00/)).toBeInTheDocument();

		await fireEvent.click(save);
		expect(startRecordingTrim).toHaveBeenCalledWith('rec', { start_seconds: 600, end_seconds: 13200 });
		expect(await screen.findByText('Trimming… 42%')).toBeInTheDocument();
	});

	it('does not save an end before the start', async () => {
		const view = render(TrimPanel, props({ position: 900 }));
		await fireEvent.click(await screen.findByRole('button', { name: 'Start here' }));
		await view.rerender({ position: 60 });
		await fireEvent.click(screen.getByRole('button', { name: 'End here' }));
		expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
		expect(screen.getByText('The end must be after the start.')).toBeInTheDocument();
	});

	it('fills in the suggested end', async () => {
		getRecordingTrim.mockResolvedValue({ ...IDLE, suggested_end_seconds: 13200 });
		startRecordingTrim.mockResolvedValue(RUNNING);
		render(TrimPanel, props());
		await fireEvent.click(await screen.findByRole('button', { name: 'Save' }));
		expect(startRecordingTrim).toHaveBeenCalledWith('rec', { start_seconds: 0, end_seconds: 13200 });
	});

	it('has the recording loaded again once it is trimmed, even while hidden', async () => {
		vi.useFakeTimers();
		getRecordingTrim.mockResolvedValueOnce(RUNNING).mockResolvedValue(TRIMMED);
		const onReplaced = vi.fn();
		const view = render(TrimPanel, props({ onReplaced }));
		await vi.advanceTimersByTimeAsync(0);
		await view.rerender({ visible: false });
		expect(onReplaced).not.toHaveBeenCalled();
		await vi.advanceTimersByTimeAsync(2000);
		expect(onReplaced).toHaveBeenCalledOnce();
		await view.rerender({ visible: true });
		expect(screen.getByText(/35\.8 GB/)).toBeInTheDocument();
	});

	it('keeps checking when one check fails', async () => {
		vi.useFakeTimers();
		getRecordingTrim.mockResolvedValueOnce(RUNNING).mockRejectedValueOnce(new Error('offline'));
		getRecordingTrim.mockResolvedValue(TRIMMED);
		const onReplaced = vi.fn();
		render(TrimPanel, props({ onReplaced }));
		await vi.advanceTimersByTimeAsync(2000);
		expect(screen.getByText('offline')).toBeInTheDocument();
		await vi.advanceTimersByTimeAsync(2000);
		expect(onReplaced).toHaveBeenCalledOnce();
		expect(screen.queryByText('offline')).toBeNull();
	});

	it('shows why a trim failed, and does not reload', async () => {
		vi.useFakeTimers();
		getRecordingTrim.mockResolvedValueOnce(RUNNING);
		getRecordingTrim.mockResolvedValue({ ...IDLE, state: 'failed', error: 'The recording could not be cut' });
		const onReplaced = vi.fn();
		render(TrimPanel, props({ onReplaced }));
		await vi.advanceTimersByTimeAsync(2000);
		expect(screen.getByRole('alert')).toHaveTextContent('The recording could not be cut');
		expect(onReplaced).not.toHaveBeenCalled();
	});

	it('asks before discarding the original', async () => {
		getRecordingTrim.mockResolvedValue(TRIMMED);
		discardRecordingOriginal.mockResolvedValue(IDLE);
		const onReplaced = vi.fn();
		render(TrimPanel, props({ onReplaced }));
		await fireEvent.click(await screen.findByRole('button', { name: 'Discard original' }));
		expect(discardRecordingOriginal).not.toHaveBeenCalled();
		await fireEvent.click(screen.getByRole('button', { name: 'Discard original' }));
		expect(discardRecordingOriginal).toHaveBeenCalledWith('rec');
		expect(await screen.findByRole('button', { name: 'Start here' })).toBeInTheDocument();
		expect(onReplaced).not.toHaveBeenCalled();
	});

	it('restores the original and reloads', async () => {
		getRecordingTrim.mockResolvedValue(TRIMMED);
		restoreRecordingOriginal.mockResolvedValue(IDLE);
		const onReplaced = vi.fn();
		render(TrimPanel, props({ onReplaced }));
		await fireEvent.click(await screen.findByRole('button', { name: 'Restore original' }));
		await vi.waitFor(() => expect(onReplaced).toHaveBeenCalledOnce());
	});

	it('keeps the original when asked to', async () => {
		getRecordingTrim.mockResolvedValue(TRIMMED);
		const onClose = vi.fn();
		render(TrimPanel, props({ onClose }));
		await fireEvent.click(await screen.findByRole('button', { name: 'Keep original for now' }));
		expect(onClose).toHaveBeenCalledOnce();
		expect(discardRecordingOriginal).not.toHaveBeenCalled();
	});

	it('offers commercial removal only when commercials were found', async () => {
		render(TrimPanel, props());
		await screen.findByRole('button', { name: 'Start here' });
		expect(screen.queryByRole('button', { name: /Remove commercials/ })).toBeNull();
	});

	it('removes commercials only once the risk is acknowledged', async () => {
		getRecordingTrim.mockResolvedValue({ ...IDLE, has_commercials: true, original_retention_days: 14 });
		removeRecordingCommercials.mockResolvedValue({ ...RUNNING, operation: 'remove_commercials' });
		render(TrimPanel, props());
		await fireEvent.click(await screen.findByRole('button', { name: /Remove commercials/ }));

		expect(screen.getByText(/14/)).toBeInTheDocument();
		const confirm = screen.getByRole('button', { name: 'Remove commercials' });
		expect(confirm).toBeDisabled();
		await fireEvent.click(screen.getByRole('checkbox'));
		await fireEvent.click(confirm);

		expect(removeRecordingCommercials).toHaveBeenCalledWith('rec');
		expect(await screen.findByText('Removing commercials… 42%')).toBeInTheDocument();
	});

	it('cancels commercial removal', async () => {
		getRecordingTrim.mockResolvedValue({ ...IDLE, has_commercials: true });
		render(TrimPanel, props());
		await fireEvent.click(await screen.findByRole('button', { name: /Remove commercials/ }));
		await fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
		expect(removeRecordingCommercials).not.toHaveBeenCalled();
		expect(screen.getByRole('button', { name: 'Start here' })).toBeInTheDocument();
	});

	it('says when a kept original is deleted', async () => {
		getRecordingTrim.mockResolvedValue({ ...TRIMMED, original_kept_until: 1_800_000_000 });
		render(TrimPanel, props());
		const date = new Date(1_800_000_000 * 1000).toLocaleDateString();
		expect(await screen.findByText(new RegExp(date.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')))).toBeInTheDocument();
	});
});
