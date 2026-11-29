import adapter from '@sveltejs/adapter-node';
import { sveltekit } from '@sveltejs/kit/vite';
import { svelteTesting } from '@testing-library/svelte/vite';
import { defineConfig } from 'vitest/config';

export default defineConfig({
	plugins: [
		sveltekit({
			compilerOptions: {
				// Force runes mode for the project, except for libraries. Can be removed in svelte 6.
				runes: ({ filename }) => (filename.split(/[/\\]/).includes('node_modules') ? undefined : true),
			},

			// adapter-node builds a standalone Node server.
			adapter: adapter(),

			// Scripts get a per-response nonce. src/lib/server/security-headers.ts adds
			// the directives that depend on where the backend is.
			csp: {
				mode: 'nonce',
				directives: {
					'default-src': ['self'],
					// The Google Cast sender SDK, which loads the rest of itself over the
					// page's own scheme.
					'script-src': ['self', 'www.gstatic.com/cv/', 'www.gstatic.com/cast/', 'www.gstatic.com/eureka/'],
					// The guide and recordings grids position rows with style attributes.
					'style-src': ['self', 'unsafe-inline'],
					// Artwork comes from whichever hosts the guide providers name.
					'img-src': ['self', 'data:', 'blob:', 'http:', 'https:'],
					'worker-src': ['self', 'blob:'],
					'object-src': ['none'],
					'base-uri': ['none'],
					'form-action': ['self'],
					'frame-ancestors': ['none'],
				},
			},
		}),
		svelteTesting(),
	],
	test: {
		environment: 'jsdom',
		include: ['src/**/*.{test,spec}.{js,ts}'],
		setupFiles: ['./src/vitest-setup.ts'],
	},
});
