import { describe, expect, it, vi } from 'vitest';
import type { DrmPlaybackPlan } from './drm-capabilities.ts';

const attach = vi.fn(async () => undefined);
const configure = vi.fn();
const load = vi.fn(async () => undefined);
const destroy = vi.fn(async () => undefined);
const registerRequestFilter = vi.fn();
const addEventListener = vi.fn();
const installAll = vi.fn();
const isBrowserSupported = vi.fn(() => true);

vi.mock('shaka-player', () => ({
	Player: Object.assign(
		class {
			attach = attach;
			configure = configure;
			load = load;
			destroy = destroy;
			getNetworkingEngine = () => ({ registerRequestFilter });
			addEventListener = addEventListener;
		},
		{ isBrowserSupported },
	),
	polyfill: { installAll },
}));

import { createDrmPlayer, describeShakaError } from './drm-player.ts';

const plan: DrmPlaybackPlan = {
	playable: true,
	keySystem: 'com.widevine.alpha',
	scheme: 'widevine',
	licenseUrl: 'https://drm.example.com/license',
	manifestUrl: 'https://hdhr.local:5004/manifest.mpd',
	headers: { 'X-Region': 'US' },
};

describe('createDrmPlayer', () => {
	it('configures the license server, credentials, and custom headers', async () => {
		const errors: string[] = [];
		const details: string[] = [];
		const player = createDrmPlayer({
			getDestroyed: () => false,
			getCredentialOrigin: () => 'http://api.test',
			setErrorMessage: (m) => m && errors.push(m),
			setErrorDetail: (d) => d && details.push(d),
		});
		const video = { play: vi.fn(async () => undefined) } as unknown as HTMLVideoElement;
		const ok = await player.createPlayerAt(video, plan);

		expect({ ok, details }).toEqual({ ok: true, details: [] });
		expect(installAll).toHaveBeenCalled();
		expect(configure).toHaveBeenCalledWith(
			expect.objectContaining({
				drm: { servers: { 'com.widevine.alpha': 'https://drm.example.com/license' } },
			}),
		);
		expect(load).toHaveBeenCalledWith(plan.manifestUrl);
		const filter = registerRequestFilter.mock.calls[0][0] as (
			type: string,
			request: { url: string; headers: Record<string, string>; allowCrossSiteCredentials: boolean },
		) => void;
		const backendRequest = {
			url: 'http://api.test/api/streaming/stream/7.1',
			headers: {},
			allowCrossSiteCredentials: false,
		};
		filter('manifest', backendRequest);
		expect(backendRequest.allowCrossSiteCredentials).toBe(true);
		expect(backendRequest.headers).toEqual({ 'X-Region': 'US' });
		const licenseRequest = { url: 'https://drm.example.com/license', headers: {}, allowCrossSiteCredentials: false };
		filter('license', licenseRequest);
		expect(licenseRequest.allowCrossSiteCredentials).toBe(false);
		expect(errors).toEqual([]);
		player.teardownPlayer();
		expect(destroy).toHaveBeenCalled();
	});

	it('configures an inline FairPlay server certificate and keeps the default skd transform', async () => {
		configure.mockClear();
		const player = createDrmPlayer({
			getDestroyed: () => false,
			setErrorMessage: () => undefined,
			setErrorDetail: () => undefined,
		});
		const ok = await player.createPlayerAt({ play: vi.fn(async () => undefined) } as unknown as HTMLVideoElement, {
			...plan,
			scheme: 'fairplay',
			keySystem: 'com.apple.fps.1_0',
			certificate: 'Y2VydA==',
		});
		expect(ok).toBe(true);
		const drmConfig = configure.mock.calls[0][0].drm as {
			advanced: Record<string, { serverCertificate?: Uint8Array; serverCertificateUri?: string }>;
			initDataTransform?: unknown;
		};
		expect(Array.from(drmConfig.advanced['com.apple.fps.1_0'].serverCertificate ?? [])).toEqual([99, 101, 114, 116]);
		expect(drmConfig.initDataTransform).toBeUndefined();
		player.teardownPlayer();
	});

	it('points Shaka at the FairPlay certificate URL when no inline certificate is given', async () => {
		configure.mockClear();
		const player = createDrmPlayer({
			getDestroyed: () => false,
			setErrorMessage: () => undefined,
			setErrorDetail: () => undefined,
		});
		await player.createPlayerAt({ play: vi.fn(async () => undefined) } as unknown as HTMLVideoElement, {
			...plan,
			scheme: 'fairplay',
			keySystem: 'com.apple.fps',
			certificateUrl: 'https://drm.example.com/fairplay.der',
		});
		const drmConfig = configure.mock.calls[0][0].drm as {
			advanced: Record<string, { serverCertificateUri?: string }>;
		};
		expect(drmConfig.advanced['com.apple.fps']).toEqual({
			serverCertificateUri: 'https://drm.example.com/fairplay.der',
		});
		player.teardownPlayer();
	});

	it('reports load failures with the Shaka error code instead of [object Object]', async () => {
		load.mockRejectedValueOnce({ category: 6, code: 6007 });
		const details: string[] = [];
		const player = createDrmPlayer({
			getDestroyed: () => false,
			setErrorMessage: () => undefined,
			setErrorDetail: (d) => d && details.push(d),
		});
		const ok = await player.createPlayerAt({ play: vi.fn(async () => undefined) } as unknown as HTMLVideoElement, plan);
		expect(ok).toBe(false);
		expect(details).toEqual(['Shaka error 6007 (category 6)']);
	});

	it('reports an error when the browser has no MSE/EME support', async () => {
		isBrowserSupported.mockReturnValueOnce(false);
		const errors: string[] = [];
		const player = createDrmPlayer({
			getDestroyed: () => false,
			setErrorMessage: (m) => m && errors.push(m),
			setErrorDetail: () => undefined,
		});
		const ok = await player.createPlayerAt({} as HTMLVideoElement, plan);
		expect(ok).toBe(false);
		expect(errors).toContain('This browser cannot play DRM-protected streams.');
		expect(load).not.toHaveBeenCalled();
	});
});

describe('describeShakaError', () => {
	it('formats plain errors and missing details', () => {
		expect(describeShakaError(new Error('boom'))).toBe('boom');
		expect(describeShakaError({ code: 1001 })).toBe('Shaka error 1001');
		expect(describeShakaError(undefined)).toBe('Unknown DRM playback error');
	});
});
