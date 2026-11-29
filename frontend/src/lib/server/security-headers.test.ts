import { describe, expect, it } from 'vitest';
import { applySecurityHeaders } from './security-headers';

function connectSrc(apiBaseUrl: string | undefined): string | undefined {
	const headers = new Headers({ 'Content-Security-Policy': "default-src 'self'" });
	applySecurityHeaders(headers, apiBaseUrl);
	return headers
		.get('Content-Security-Policy')
		?.split('; ')
		.find((directive) => directive.startsWith('connect-src'));
}

describe('applySecurityHeaders', () => {
	it('lets the page reach the backend over HTTP and WebSocket', () => {
		expect(connectSrc('http://192.168.1.5:8000')).toBe(
			"connect-src 'self' http://192.168.1.5:8000 ws://192.168.1.5:8000",
		);
		expect(connectSrc('https://tv.example/backend')).toBe("connect-src 'self' https://tv.example wss://tv.example");
	});

	it.each([undefined, '', '/backend'])('allows only its own origin for %j', (apiBaseUrl) => {
		expect(connectSrc(apiBaseUrl)).toBe("connect-src 'self'");
	});

	it('keeps the policy it extends', () => {
		const headers = new Headers({ 'Content-Security-Policy': "default-src 'self'" });
		applySecurityHeaders(headers, undefined);
		expect(headers.get('Content-Security-Policy')).toMatch(/^default-src 'self'; /);
	});

	it('sets the fixed headers, and no policy on responses without one', () => {
		const headers = new Headers();
		applySecurityHeaders(headers, 'http://localhost:8000');
		expect(headers.get('X-Frame-Options')).toBe('DENY');
		expect(headers.get('X-Content-Type-Options')).toBe('nosniff');
		expect(headers.get('Referrer-Policy')).toBe('same-origin');
		expect(headers.has('Content-Security-Policy')).toBe(false);
	});
});
