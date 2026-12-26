// Client-side DRM negotiation shared by the web player.
//
// The HDHomeRun tuner does not decrypt broadcaster DRM: it hands an encrypted
// stream to the client, which acquires a license and decrypts inside its own
// platform CDM via Encrypted Media Extensions (EME). Every major desktop
// browser ships a CDM, but they don't all ship the same one:
//
//   Chrome / Chromium  -> Widevine (and ClearKey)
//   Edge               -> PlayReady + Widevine (and ClearKey)
//   Firefox            -> Widevine (and ClearKey)
//   Safari             -> FairPlay Streaming (and ClearKey)
//
// `detectDrmSupport()` probes the real `requestMediaKeySystemAccess` API rather
// than sniffing the UA string, so the answer reflects what this browser build
// can actually do (including when Widevine is missing from a Linux Chromium
// build or EME is disabled by policy).

export type DrmScheme = 'widevine' | 'playready' | 'fairplay' | 'clearkey';

export interface DrmInfo {
	scheme: DrmScheme | null;
	license_url: string | null;
	manifest_url: string | null;
	init_data: string | null;
	key_system: string | null;
	certificate?: string | null;
	certificate_url?: string | null;
	headers?: Record<string, string>;
}

export interface DrmKeySystemSupport {
	keySystem: string;
	scheme: DrmScheme;
	label: string;
}

export interface DrmSupport {
	supported: boolean;
	keySystems: DrmKeySystemSupport[];
	failureReason: string | null;
}

export interface DrmPlaybackPlan {
	playable: true;
	keySystem: string;
	scheme: DrmScheme;
	licenseUrl: string | null;
	manifestUrl: string;
	headers: Record<string, string>;
	certificate?: string | null;
	certificateUrl?: string | null;
}

export interface DrmPlaybackBlocked {
	playable: false;
	reason: string;
}

export type DrmPlaybackResolution = DrmPlaybackPlan | DrmPlaybackBlocked;

const KEY_SYSTEM_CANDIDATES: DrmKeySystemSupport[] = [
	{ keySystem: 'com.widevine.alpha', scheme: 'widevine', label: 'Widevine' },
	{ keySystem: 'com.microsoft.playready.recommendation', scheme: 'playready', label: 'PlayReady' },
	{ keySystem: 'com.microsoft.playready', scheme: 'playready', label: 'PlayReady' },
	{ keySystem: 'com.apple.fps.1_0', scheme: 'fairplay', label: 'FairPlay' },
	{ keySystem: 'com.apple.fps', scheme: 'fairplay', label: 'FairPlay' },
	{ keySystem: 'org.w3.clearkey', scheme: 'clearkey', label: 'ClearKey' },
];

const SCHEME_KEY_SYSTEMS: Record<DrmScheme, string[]> = {
	widevine: ['com.widevine.alpha'],
	playready: ['com.microsoft.playready.recommendation', 'com.microsoft.playready'],
	fairplay: ['com.apple.fps.1_0', 'com.apple.fps'],
	clearkey: ['org.w3.clearkey'],
};

function probeConfigs(candidate: DrmKeySystemSupport): MediaKeySystemConfiguration[] {
	const initDataTypes = candidate.scheme === 'fairplay' ? ['skd'] : ['cenc'];
	const common: MediaKeySystemConfiguration = {
		initDataTypes,
		videoCapabilities: [{ contentType: 'video/mp4; codecs="avc1.42E01E"' }],
		audioCapabilities: [{ contentType: 'audio/mp4; codecs="mp4a.40.2"' }],
	};
	if (candidate.scheme === 'widevine') {
		return [
			{
				...common,
				videoCapabilities: [{ contentType: 'video/mp4; codecs="avc1.42E01E"', robustness: 'SW_SECURE_CRYPTO' }],
				audioCapabilities: [{ contentType: 'audio/mp4; codecs="mp4a.40.2"', robustness: 'SW_SECURE_CRYPTO' }],
			},
			common,
		];
	}
	return [common];
}

export async function detectDrmSupport(): Promise<DrmSupport> {
	const request = typeof navigator !== 'undefined' ? navigator.requestMediaKeySystemAccess : undefined;
	if (typeof request !== 'function') {
		return {
			supported: false,
			keySystems: [],
			failureReason: 'This browser does not support Encrypted Media Extensions (EME).',
		};
	}

	const keySystems: DrmKeySystemSupport[] = [];
	for (const candidate of KEY_SYSTEM_CANDIDATES) {
		for (const config of probeConfigs(candidate)) {
			try {
				const access = await request.call(navigator, candidate.keySystem, [config]);
				if (access) {
					keySystems.push(candidate);
					break;
				}
			} catch {
				// Key system unavailable in this browser/build - try the next one.
			}
		}
	}

	// Prefer real content CDMs over ClearKey in the reported list (ClearKey
	// is handy for conformance tests but cannot play broadcaster streams).
	keySystems.sort((a, b) => (a.scheme === 'clearkey' ? 1 : 0) - (b.scheme === 'clearkey' ? 1 : 0));

	return {
		supported: keySystems.some((entry) => entry.scheme !== 'clearkey'),
		keySystems,
		failureReason: keySystems.length
			? null
			: 'No DRM key system (Widevine, PlayReady, or FairPlay) is available in this browser.',
	};
}

export function resolveDrmPlayback(drm: DrmInfo | null | undefined, support: DrmSupport): DrmPlaybackResolution {
	if (!drm) {
		return { playable: false, reason: 'No DRM descriptor was provided by the tuner.' };
	}
	if (!support.supported) {
		return {
			playable: false,
			reason:
				support.failureReason ??
				'This browser cannot decrypt this channel. Try Chrome, Edge, Firefox, or Safari with DRM enabled.',
		};
	}

	const available = new Map(support.keySystems.map((entry) => [entry.keySystem, entry]));
	const preferred = drm.key_system
		? [drm.key_system]
		: drm.scheme
			? SCHEME_KEY_SYSTEMS[drm.scheme]
			: support.keySystems.map((entry) => entry.keySystem);

	const selected = preferred.map((keySystem) => available.get(keySystem)).find((entry) => entry !== undefined);
	if (!selected) {
		const needed = drm.scheme ? drm.scheme.charAt(0).toUpperCase() + drm.scheme.slice(1) : 'the advertised DRM scheme';
		return {
			playable: false,
			reason: `This browser does not provide the ${needed} CDM required for this channel.`,
		};
	}

	// MSE + EME can only decrypt ISO BMFF (DASH/fMP4 or fMP4 HLS), never raw
	// MPEG-TS. If the firmware doesn't give us a manifest URL, there is no
	// browser-decryptable stream to hand to Shaka.
	if (!drm.manifest_url) {
		return {
			playable: false,
			reason: 'The tuner did not advertise a DASH/HLS manifest for this encrypted channel.',
		};
	}
	if (selected.scheme !== 'clearkey' && !drm.license_url) {
		return {
			playable: false,
			reason: 'The tuner did not advertise a license server URL for this encrypted channel.',
		};
	}

	// FairPlay can't build an SPC without the deployment's application
	// certificate; fail early with a clear reason instead of a CDM error.
	if (selected.scheme === 'fairplay' && !drm.certificate && !drm.certificate_url) {
		return {
			playable: false,
			reason: 'The tuner did not advertise a FairPlay application certificate for this channel.',
		};
	}

	return {
		playable: true,
		keySystem: selected.keySystem,
		scheme: selected.scheme,
		licenseUrl: drm.license_url,
		manifestUrl: drm.manifest_url,
		headers: drm.headers ?? {},
		certificate: drm.certificate,
		certificateUrl: drm.certificate_url,
	};
}
