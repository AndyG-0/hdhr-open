import { render, screen, fireEvent } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';
import DeleteRecordingConfirmModal from './DeleteRecordingConfirmModal.svelte';

describe('DeleteRecordingConfirmModal.svelte', () => {
	it('names the recording, with its episode', () => {
		render(DeleteRecordingConfirmModal, {
			props: { title: 'Doctor Who', episodeTitle: 'Blink', onConfirm: vi.fn(), onClose: vi.fn() },
		});

		expect(screen.getByRole('alertdialog')).toBeInTheDocument();
		expect(screen.getByText(/Doctor Who: Blink/)).toBeInTheDocument();
		expect(screen.queryByText(/protected/i)).not.toBeInTheDocument();
	});

	it('warns when the recording is protected', () => {
		render(DeleteRecordingConfirmModal, {
			props: { title: 'Doctor Who', isProtected: true, onConfirm: vi.fn(), onClose: vi.fn() },
		});

		expect(screen.getByText(/protected/i)).toBeInTheDocument();
	});

	it('deletes only on the Delete button', async () => {
		const onConfirm = vi.fn();
		const onClose = vi.fn();
		render(DeleteRecordingConfirmModal, { props: { title: 'Doctor Who', onConfirm, onClose } });

		await fireEvent.click(screen.getByRole('button', { name: 'Keep' }));
		expect(onClose).toHaveBeenCalled();
		expect(onConfirm).not.toHaveBeenCalled();

		await fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
		expect(onConfirm).toHaveBeenCalled();
	});

	it('closes on Escape', async () => {
		const onClose = vi.fn();
		render(DeleteRecordingConfirmModal, { props: { title: 'Doctor Who', onConfirm: vi.fn(), onClose } });

		await fireEvent.keyDown(window, { key: 'Escape' });
		expect(onClose).toHaveBeenCalled();
	});
});
