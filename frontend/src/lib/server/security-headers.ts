const FIXED_HEADERS = {
	'X-Content-Type-Options': 'nosniff',
	'X-Frame-Options': 'DENY',
	'Referrer-Policy': 'same-origin',
};

/** The backend's origin and its WebSocket equivalent, or nothing when it shares the page's origin. */
function backendSources(apiBaseUrl: string | undefined): string[] {
	if (!apiBaseUrl || !URL.canParse(apiBaseUrl)) return [];
	const { origin } = new URL(apiBaseUrl);
	return [origin, origin.replace(/^http/, 'ws')];
}

export function applySecurityHeaders(headers: Headers, apiBaseUrl: string | undefined): void {
	for (const [name, value] of Object.entries(FIXED_HEADERS)) headers.set(name, value);

	const policy = headers.get('Content-Security-Policy');
	if (!policy) return;
	const connect = ["'self'", ...backendSources(apiBaseUrl)].join(' ');
	// Media may come from the backend under another name than the page uses for
	// it: AirPlay streams are addressed by the host the backend was reached on.
	headers.set('Content-Security-Policy', `${policy}; connect-src ${connect}; media-src 'self' blob: http: https:`);
}
