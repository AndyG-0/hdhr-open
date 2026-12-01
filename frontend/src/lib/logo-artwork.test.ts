import { describe, expect, it } from 'vitest';
import { isLogoArtwork } from './logo-artwork';

describe('isLogoArtwork', () => {
	it.each([
		['https://a.espncdn.com/i/teamlogos/ncaa/500/142.png', true],
		['https://a.espncdn.com/i/teamlogos/leagues/500/nfl.png', true],
		['https://a.espncdn.com/i/leaguelogos/soccer/500/23.png', true],
		['https://a.espncdn.com/redesign/assets/img/icons/NCAASports_Football.png', true],
		['https://r2.thesportsdb.com/images/media/team/badge/abc.png', true],
		['https://r2.thesportsdb.com/images/media/league/badge/abc.png', true],
		['https://r2.thesportsdb.com/images/media/team/poster/abc.jpg', false],
		['https://image.tmdb.org/t/p/w500/abc.jpg', false],
		[null, false],
		[undefined, false],
	])('%s is %s', (url, expected) => {
		expect(isLogoArtwork(url)).toBe(expected);
	});
});
