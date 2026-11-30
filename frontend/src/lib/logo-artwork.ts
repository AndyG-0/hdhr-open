// Team logos and league badges are square, so filling a poster's shape cuts them off.
export function isLogoArtwork(url: string | null | undefined): boolean {
	return !!url && /\/teamlogos\/|\/(team|league)\/badge\//.test(url);
}
