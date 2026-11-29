import { defineEnvVars } from '@sveltejs/kit/env';

export const variables = defineEnvVars({
	// Not static: read from the server's environment at run time, so one build
	// works wherever the backend is. Optional because image builds don't set it.
	PUBLIC_API_BASE_URL: {
		public: true,
		description: 'Address of the backend, as the browser reaches it',
		schema: (value) => value ?? '',
	},
});
