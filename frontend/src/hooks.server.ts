import { env } from '$env/dynamic/public';
import { applySecurityHeaders } from '$lib/server/security-headers';
import type { Handle } from '@sveltejs/kit';

export const handle: Handle = async ({ event, resolve }) => {
	const response = await resolve(event);
	applySecurityHeaders(response.headers, env.PUBLIC_API_BASE_URL);
	return response;
};
