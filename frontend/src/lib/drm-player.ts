import type { DrmPlaybackPlan } from './drm-capabilities.ts';

interface DrmPlayerOptions {
	getDestroyed: () => boolean;
	setErrorMessage: (message: string | null) => void;
	setErrorDetail: (detail: string | null) => void;
	/** Origin of this app's backend; cookies are only sent to this origin. */
	getCredentialOrigin?: () => string | undefined;
}

// Minimal surface of Shaka Player's runtime API used here. The published
// typings declare a global `shaka` namespace from a UMD script rather than
// ES module exports, so typing the import explicitly keeps svelte-check happy
// without leaking globals into the rest of the app.
interface ShakaRequest {
	url: string;
	headers: Record<string, string>;
	allowCrossSiteCredentials: boolean;
}

interface ShakaPlayerInstance {
	attach(video: HTMLVideoElement): Promise<void>;
	configure(config: unknown): void;
	getNetworkingEngine(): {
		registerRequestFilter(filter: (type: string, request: ShakaRequest) => void): void;
	} | null;
	addEventListener(type: string, listener: (event: Event) => void): void;
	load(uri: string): Promise<void>;
	destroy(): Promise<void>;
}

interface ShakaLib {
	polyfill: { installAll(): void };
	Player: {
		isBrowserSupported(): boolean;
		new (): ShakaPlayerInstance;
	};
}

function decodeBase64Certificate(certificate: string): Uint8Array | null {
	try {
		const binary = atob(certificate.replace(/\s+/g, ''));
		return Uint8Array.from(binary, (char) => char.charCodeAt(0));
	} catch {
		return null;
	}
}

// shaka.util.Error isn't an `Error` subclass and stringifies to
// "[object Object]"; surface its numeric category/code (documented at
// shaka-player's shaka.util.Error.Code) so failures are diagnosable.
export function describeShakaError(detail: unknown): string {
	if (detail && typeof detail === 'object' && 'code' in detail) {
		const { code, category } = detail as { code?: unknown; category?: unknown };
		return category !== undefined
			? `Shaka error ${String(code)} (category ${String(category)})`
			: `Shaka error ${String(code)}`;
	}
	if (detail instanceof Error) return detail.message;
	return detail === undefined || detail === null ? 'Unknown DRM playback error' : String(detail);
}

function isBackendRequest(url: string, credentialOrigin: string | undefined): boolean {
	if (!credentialOrigin) return false;
	try {
		return new URL(url, credentialOrigin).origin === credentialOrigin;
	} catch {
		return false;
	}
}

// Owns the Shaka Player instance used for client-side EME decryption.
//
// mpegts.js cannot decrypt CENC: MSE only accepts ISO BMFF (fMP4/DASH or
// fMP4 HLS), and key acquisition has to go through EME. Shaka handles the
// DASH/HLS manifest, ISO BMFF init/segment parsing, and CDM negotiation for
// Widevine (Chrome/Edge/Firefox), PlayReady (Edge), and FairPlay (Safari), so
// one library covers the major desktop browsers.
//
// Like createMpegtsPlayer(), the library is dynamically imported so it only
// loads in the browser (never during SvelteKit SSR), and a generation counter
// guards against fast channel switches resolving imports out of order.
export function createDrmPlayer(options: DrmPlayerOptions) {
	let player: ShakaPlayerInstance | undefined;
	let generation = 0;

	function destroyPlayerInstance(instance: ShakaPlayerInstance) {
		void instance.destroy().catch(() => undefined);
	}

	function teardownPlayer() {
		generation++;
		if (player) destroyPlayerInstance(player);
		player = undefined;
	}

	function isActive(): boolean {
		return player !== undefined;
	}

	async function createPlayerAt(node: HTMLVideoElement, plan: DrmPlaybackPlan): Promise<boolean> {
		const myGeneration = ++generation;
		options.setErrorMessage(null);
		options.setErrorDetail(null);

		try {
			const mod = await import('shaka-player');
			const shakaLib = ('default' in mod && mod.default ? mod.default : mod) as unknown as ShakaLib;
			if (options.getDestroyed() || myGeneration !== generation) return false;

			shakaLib.polyfill.installAll();
			if (!shakaLib.Player.isBrowserSupported()) {
				options.setErrorMessage('This browser cannot play DRM-protected streams.');
				options.setErrorDetail('Shaka Player reports that MSE/EME playback is unsupported here.');
				return false;
			}

			const instance = new shakaLib.Player();
			await instance.attach(node);
			if (options.getDestroyed() || myGeneration !== generation) {
				await instance.destroy();
				return false;
			}

			const servers: Record<string, string> = {};
			if (plan.licenseUrl) servers[plan.keySystem] = plan.licenseUrl;
			const drmConfig: Record<string, unknown> = { servers };
			// FairPlay needs the deployment's application certificate to
			// generate an SPC. Shaka's default drm.initDataTransform already
			// handles `skd://` init data, so only the certificate is set here.
			if (plan.scheme === 'fairplay') {
				const advanced: Record<string, unknown> = {};
				const cert = plan.certificate ? decodeBase64Certificate(plan.certificate) : null;
				if (cert) advanced.serverCertificate = cert;
				else if (plan.certificateUrl) advanced.serverCertificateUri = plan.certificateUrl;
				drmConfig.advanced = { [plan.keySystem]: advanced };
			}
			instance.configure({
				drm: drmConfig,
				streaming: {
					// Live OTA: stay near the edge without excessive rebuffering.
					bufferingGoal: 12,
					rebufferingGoal: 1,
					lowLatencyMode: true,
				},
			});

			instance.getNetworkingEngine()?.registerRequestFilter((_type, request) => {
				// Match mpegts.js's `withCredentials: true` for our backend
				// proxy, but never leak the session cookie to an external
				// license server or CDN advertised by the tuner.
				request.allowCrossSiteCredentials = isBackendRequest(request.url, options.getCredentialOrigin?.());
				for (const [name, value] of Object.entries(plan.headers)) {
					request.headers[name] = value;
				}
			});

			instance.addEventListener('error', (event) => {
				if (options.getDestroyed() || myGeneration !== generation) return;
				options.setErrorMessage('DRM playback failed');
				options.setErrorDetail(describeShakaError((event as unknown as { detail?: unknown }).detail));
			});

			player = instance;
			await instance.load(plan.manifestUrl);
			if (options.getDestroyed() || myGeneration !== generation) {
				destroyPlayerInstance(instance);
				if (player === instance) player = undefined;
				return false;
			}
			await node.play().catch(() => undefined);
			return true;
		} catch (err) {
			if (options.getDestroyed() || myGeneration !== generation) return false;
			options.setErrorMessage('DRM playback failed');
			options.setErrorDetail(describeShakaError(err));
			return false;
		}
	}

	return { createPlayerAt, teardownPlayer, isActive };
}
