// Team and league logos are square, so filling a poster's shape cuts them off.
export function isLogoArtwork(url: string | null | undefined): boolean {
	return (
		!!url && /\/(team|league)logos\/|\/(team|league)\/badge\/|espncdn\.com\/redesign\/assets\/img\/icons\//.test(url)
	);
}
