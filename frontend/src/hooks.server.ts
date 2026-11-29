import { PUBLIC_API_BASE_URL } from '$app/env/public';
import { applySecurityHeaders } from '#lib/server/security-headers.ts';
import type { Handle } from '@sveltejs/kit/hooks';

export const handle: Handle = async ({ event, resolve }) => {
	const response = await resolve(event);
	applySecurityHeaders(response.headers, PUBLIC_API_BASE_URL);
	return response;
};
