import { describe, expect, it, vi } from 'vitest';
import { detectDrmSupport, resolveDrmPlayback, type DrmInfo, type DrmSupport } from './drm-capabilities.ts';

function mockKeySystemAccess(available: string[]) {
	return vi.fn(async (keySystem: string) => {
		if (!available.includes(keySystem)) throw new Error('Unsupported key system');
		return { keySystem, configuration: {}, createMediaKeys: vi.fn() };
	});
}

const widevineDrm: DrmInfo = {
	scheme: 'widevine',
	license_url: 'https://drm.example.com/license',
	manifest_url: 'https://hdhr.local:5004/auto/v7.1/manifest.mpd',
	init_data: null,
	key_system: null,
};

describe('detectDrmSupport', () => {
	it('reports no EME support when requestMediaKeySystemAccess is missing', async () => {
		vi.stubGlobal('navigator', {});
		const support = await detectDrmSupport();
		expect(support.supported).toBe(false);
		expect(support.failureReason).toMatch(/Encrypted Media Extensions/);
		vi.unstubAllGlobals();
	});

	it('probes Widevine for Chromium/Firefox-like browsers', async () => {
		const request = mockKeySystemAccess(['com.widevine.alpha']);
		vi.stubGlobal('navigator', { requestMediaKeySystemAccess: request });
		const support = await detectDrmSupport();
		expect(support.supported).toBe(true);
		expect(support.keySystems.map((k) => k.scheme)).toEqual(['widevine']);
		vi.unstubAllGlobals();
	});

	it('probes PlayReady + Widevine for Edge-like browsers', async () => {
		const request = mockKeySystemAccess(['com.microsoft.playready.recommendation', 'com.widevine.alpha']);
		vi.stubGlobal('navigator', { requestMediaKeySystemAccess: request });
		const support = await detectDrmSupport();
		expect(support.keySystems.map((k) => k.scheme)).toEqual(['widevine', 'playready']);
		vi.unstubAllGlobals();
	});

	it('probes FairPlay with skd initData for Safari-like browsers', async () => {
		const request = mockKeySystemAccess(['com.apple.fps.1_0', 'com.apple.fps']);
		vi.stubGlobal('navigator', { requestMediaKeySystemAccess: request });
		const support = await detectDrmSupport();
		expect(support.supported).toBe(true);
		expect(support.keySystems[0].scheme).toBe('fairplay');
		expect(request).toHaveBeenCalledWith(
			'com.apple.fps.1_0',
			expect.arrayContaining([expect.objectContaining({ initDataTypes: ['skd'] })]),
		);
		vi.unstubAllGlobals();
	});
});

describe('resolveDrmPlayback', () => {
	const widevineSupport: DrmSupport = {
		supported: true,
		keySystems: [{ keySystem: 'com.widevine.alpha', scheme: 'widevine', label: 'Widevine' }],
		failureReason: null,
	};
	const safariSupport: DrmSupport = {
		supported: true,
		keySystems: [{ keySystem: 'com.apple.fps', scheme: 'fairplay', label: 'FairPlay' }],
		failureReason: null,
	};

	it('returns the matching key system and manifest when everything is advertised', () => {
		const plan = resolveDrmPlayback(widevineDrm, widevineSupport);
		expect(plan).toEqual({
			playable: true,
			keySystem: 'com.widevine.alpha',
			scheme: 'widevine',
			licenseUrl: 'https://drm.example.com/license',
			manifestUrl: 'https://hdhr.local:5004/auto/v7.1/manifest.mpd',
			headers: {},
			certificate: undefined,
			certificateUrl: undefined,
		});
	});

	it('carries the FairPlay application certificate into the playback plan', () => {
		const plan = resolveDrmPlayback(
			{ ...widevineDrm, scheme: 'fairplay', certificate: 'Y2VydA==' },
			{
				supported: true,
				keySystems: [{ keySystem: 'com.apple.fps.1_0', scheme: 'fairplay', label: 'FairPlay' }],
				failureReason: null,
			},
		);
		expect(plan.playable).toBe(true);
		if (plan.playable) expect(plan.certificate).toBe('Y2VydA==');
	});

	it('blocks FairPlay when the tuner advertises no application certificate', () => {
		const plan = resolveDrmPlayback(
			{ ...widevineDrm, scheme: 'fairplay' },
			{
				supported: true,
				keySystems: [{ keySystem: 'com.apple.fps', scheme: 'fairplay', label: 'FairPlay' }],
				failureReason: null,
			},
		);
		expect(plan.playable).toBe(false);
		if (!plan.playable) expect(plan.reason).toMatch(/certificate/);
	});

	it('blocks Safari when only a Widevine descriptor is available', () => {
		const plan = resolveDrmPlayback(widevineDrm, safariSupport);
		expect(plan.playable).toBe(false);
		if (!plan.playable) expect(plan.reason).toMatch(/Widevine/);
	});

	it('blocks when no browser-decryptable manifest URL is advertised', () => {
		const plan = resolveDrmPlayback({ ...widevineDrm, manifest_url: null }, widevineSupport);
		expect(plan.playable).toBe(false);
		if (!plan.playable) expect(plan.reason).toMatch(/manifest/);
	});

	it('blocks when a non-ClearKey scheme has no license URL', () => {
		const plan = resolveDrmPlayback({ ...widevineDrm, license_url: null }, widevineSupport);
		expect(plan.playable).toBe(false);
		if (!plan.playable) expect(plan.reason).toMatch(/license/);
	});

	it('supports ClearKey test streams without a license URL', () => {
		const plan = resolveDrmPlayback(
			{
				scheme: 'clearkey',
				license_url: null,
				manifest_url: 'https://example.test/stream.mpd',
				init_data: null,
				key_system: null,
			},
			{
				supported: true,
				keySystems: [{ keySystem: 'org.w3.clearkey', scheme: 'clearkey', label: 'ClearKey' }],
				failureReason: null,
			},
		);
		expect(plan.playable).toBe(true);
	});
});
