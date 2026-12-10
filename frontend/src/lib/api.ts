// Dynamic (not static) so the API base URL can be set as a runtime
// environment variable against the built Node server, rather than baked
// into the client bundle at Docker build time — lets frontend and backend
// run on different hosts without a rebuild.
import { PUBLIC_API_BASE_URL } from '$app/env/public';
import { logger } from '#lib/logger.ts';
import type { RuleSource } from '#lib/rule-source.ts';

export interface AppSettings {
	timezone: string;
	guide_provider_priority: string;
	dvr_server_priority: string;
	sports_extension_enabled: boolean;
	sports_extension_max_minutes: string;
	comskip_mode: string;
	commercial_cut_mode: 'none' | 'all' | 'per_rule';
	commercial_cut_risk_acknowledged: boolean;
	recording_original_retention_days: string;
	discovery_enabled: boolean;
	poster_backfill_enabled: boolean;
	allow_self_signup: boolean;
	sports_autorecord_enabled: boolean;
	sports_autorecord_top25_enabled: boolean;
	hdhomerun_free_series_workaround_enabled: boolean;
	default_start_padding_seconds: number;
	default_end_padding_seconds: number;
}

// GET /api/dvr/recording-rules/defaults — the padding a new rule gets when
// it leaves its own unset. Readable by every member.
export interface RecordingRuleDefaults {
	start_padding_seconds: number;
	end_padding_seconds: number;
}

// GET /api/discovery — see backend/app/api/discovery.py and
// app/dvr/builtin/discovery.py. `enabled` lets any household member (not
// just admins, who are the only ones who can read /api/settings) decide
// whether to show the Discovery nav link/tab.
export interface DiscoveryResponse {
	enabled: boolean;
	has_profile: boolean;
	items: HDHomeRunGuideEntry[];
}

// A Google Cast receiver device fetches this playlist directly over HTTP
// (it can't carry the session cookie a native fetch would) - `for_cast=true`
// session creation mints a per-session capability token embedded in
// playlist_url's path instead. See backend/app/hls_streaming.py's
// cast_token/cast_playlist_url and api/hls.py's verify_cast_token.
export interface HDHomeRunHLSSession {
	session_id: string;
	playlist_url: string;
}

export interface SyncPlayContent {
	type: string;
	id: string;
	title: string;
	channel_number?: string | null;
	play_url?: string | null;
}

export interface SyncPlayPlaybackState {
	is_playing: boolean;
	position: number;
	playback_rate: number;
	updated_at: number;
}

export interface SyncPlayParticipant {
	session_id: string;
	user_id?: string | null;
	user_name: string;
	avatar?: string | null;
	is_host: boolean;
	is_ready: boolean;
	ping_ms: number;
	position: number;
	last_seen: number;
}

export interface SyncPlayRoom {
	room_code: string;
	created_at: number;
	host_session_id?: string | null;
	content: SyncPlayContent;
	playback_state: SyncPlayPlaybackState;
	participants: SyncPlayParticipant[];
}

export interface CreateSyncPlayRoomResponse {
	room_code: string;
	room: SyncPlayRoom;
}

export interface ProgramArtworkSource {
	episode_title?: string | null;
	image_url?: string | null;
	// Of both teams of a game.
	matchup_logos?: [string, string] | null;
	// The backend's own copy, for when the others can't be loaded.
	league_logo_url?: string | null;
}

export interface HDHomeRunGuideEntry extends ProgramArtworkSource {
	series_id?: string | null;
	title: string;
	episode_title: string | null;
	episode_number?: string | null;
	season_number?: number | null;
	synopsis?: string | null;
	start: number | null;
	end: number | null;
	original_airdate?: number | string | null;
	channel_number?: string;
	category?: string | null;
	is_movie?: boolean;
	// Of a game.
	matchup_teams?: [string, string] | null;
	is_new?: boolean | null;
	audio?: string | null;
	has_cc?: boolean | null;
	is_hd?: boolean | null;
	bucket?: string | null;
	source?: string | null;
}

export interface InsightsCastMember {
	name: string;
	character: string | null;
	profile_url: string | null;
}

/** Mirrors backend/app/api/insights.py's ProgramInsights. */
export interface ProgramInsights {
	kind: 'movie' | 'tv';
	tmdb_id: number;
	title: string;
	overview: string | null;
	poster_url: string | null;
	backdrop_url: string | null;
	vote_average: number | null;
	genres: string[];
	release_date: string | null;
	first_air_date: string | null;
	runtime_minutes: number | null;
	number_of_seasons: number | null;
	status: string | null;
	tagline: string | null;
	cast: InsightsCastMember[];
	episode_name: string | null;
	episode_overview: string | null;
	episode_air_date: string | null;
	episode_number: number | null;
	episode_still_url: string | null;
}

/** Mirrors backend/app/api/insights.py's SportsEventInsights. */
export interface SportsEventInsights {
	status: 'scheduled' | 'live' | 'finished' | 'cancelled' | null;
	home_team: string | null;
	away_team: string | null;
	home_score: number | null;
	away_score: number | null;
	venue: string | null;
	league: string | null;
	date_event: string | null;
	time: string | null;
}

/** GET /api/insights/program — see backend/app/api/insights.py. */
export interface InsightsResponse {
	category: 'shows' | 'movies' | 'sports';
	tmdb_configured: boolean;
	tmdb: ProgramInsights | null;
	sports: SportsEventInsights | null;
}

export interface HDHomeRunRecordingRule {
	RecordingRuleID: string;
	SeriesID: string;
	Title: string;
	Synopsis?: string;
	ImageURL?: string;
	ChannelOnly?: string;
	DateTimeOnly?: number;
	Priority?: number;
	StartPadding?: number;
	EndPadding?: number;
	RecentOnly?: number | boolean;
	MaxEpisodesToKeep?: number | null;
	TitleMatchMode?: 'exact' | 'contains';
	KeywordQuery?: string | null;
	ComskipOverride?: 'default' | 'always' | 'never';
	CommercialCutOverride?: 'default' | 'always' | 'never';
	Provider?: 'builtin' | 'hdhomerun' | 'hdhomerun_series_watch';
	provider?: 'builtin' | 'hdhomerun' | 'hdhomerun_series_watch';
	FallbackReason?: string | null;
	fallback_reason?: string | null;
	// Set on hdhomerun_series_watch rules while the admin's free-account series
	// workaround opt-in is off: the watch is kept but no airings get scheduled.
	Paused?: boolean;
	paused?: boolean;
	// Sports auto-record: the game, where Title doesn't tell, and why it isn't scheduled (yet).
	DisplayTitle?: string;
	SportsGuideState?: 'waiting_for_guide' | 'not_on_channel';
	// The team (or "Top 25 · league") a sports game rule was made for.
	SportsTeam?: string;
}

/** An airing the built-in DVR's rules are going to record, or that was skipped. */
export interface ScheduledAiring {
	id: string;
	rule_id: string | null;
	title: string;
	episode_title: string | null;
	season_number: number | null;
	episode_number: number | null;
	channel_number: string;
	start: number;
	record_start: number;
	record_end: number;
	status: 'scheduled' | 'in_progress' | 'cancelled';
	rule_title?: string | null;
	rule_source?: RuleSource | null;
}

export interface RecordingRuleOptions {
	startPadding?: number;
	endPadding?: number;
	recentOnly?: boolean;
	maxEpisodesToKeep?: number | null;
	server?: 'builtin' | 'hdhomerun';
	title?: string;
	titleMatchMode?: 'exact' | 'contains';
	keywordQuery?: string | null;
	channel?: string | null;
	comskipOverride?: 'default' | 'always' | 'never';
	commercialCutOverride?: 'default' | 'always' | 'never';
}

export interface HDHomeRunFullGuideChannel {
	channel_number: string;
	channel_name: string;
	airings: HDHomeRunGuideEntry[];
}

export interface HDHomeRunTunerInfo {
	friendly_name: string;
	model_number: string | null;
	firmware_version: string | null;
	tuner_count: number | null;
}

export interface HDHomeRunDvrInfo {
	friendly_name: string;
	version: string | null;
	free_space_bytes: number | null;
	is_builtin?: boolean;
}

export interface HDHomeRunChannel {
	channel_number: string;
	name: string;
	is_hd: boolean;
	is_drm: boolean;
	stream_url: string;
	playback_url: string | null;
	now: HDHomeRunGuideEntry | null;
	next: HDHomeRunGuideEntry | null;
}

export interface TunerViewerInfo {
	user_name: string;
	client_ip: string | null;
}

export interface TunerClientInfo {
	type: 'scheduled_recording' | 'live_watch' | 'external' | 'direct_stream' | 'idle';
	name: string;
	ip: string | null;
	hostname: string | null;
	details: string;
	recording_id: string | null;
	scheduled_id: string | null;
	is_recording: boolean;
	viewers: TunerViewerInfo[];
}

export interface TunerWarningInfo {
	severity: 'warning' | 'danger' | 'info';
	message: string;
}

export interface HDHomeRunTuner {
	index: number;
	resource?: string;
	in_use: boolean;
	channel_number: string | null;
	channel_name: string | null;
	target_ip?: string | null;
	client?: TunerClientInfo | null;
	warning?: TunerWarningInfo | null;
	signal_strength_percent: number | null;
	signal_quality_percent: number | null;
	symbol_quality_percent: number | null;
	network_rate_bps: number | null;
}

/** GET /api/guide/channels — see backend/app/api/guide.py. */
export interface HDHomeRunChannelsResponse {
	channels: HDHomeRunChannel[];
	guide_available: boolean;
}

export interface HDHomeRunChannelSetting {
	id: string;
	channel_number: string;
	name: string;
	is_hd: boolean;
	is_favorite: boolean;
	hidden: boolean;
	is_drm: boolean;
	hidden_is_manual: boolean;
	/** From the tuner's lineup.json `Affiliate` field (e.g. "CBS", "NBC") - null if unknown. */
	affiliate: string | null;
	guide_provider: 'hdhomerun_cloud' | 'xmltv' | 'schedules_direct' | null;
	xmltv_channel_id: string | null;
	xmltv_display_name: string | null;
	sd_station_id: string | null;
	sd_lineup_id: string | null;
}

export interface XMLTVFeedChannel {
	xmltv_channel_id: string;
	display_names: string[];
}

// Sports auto-recording — see backend/app/api/sports.py and
// app/dvr/builtin/sports_autorecord.py.
export interface SportsTeam {
	id: string;
	display_name: string;
	abbreviation: string;
	logo_url: string | null;
}

export interface SportsFavorite {
	id: string;
	kind: string;
	league: string;
	espn_team_id: string | null;
	team_display_name: string | null;
	enabled: boolean;
	created_at: string;
}

export interface UnresolvedNetworkGame {
	espn_event_id: string;
	league: string;
	start_ts: number;
	matchup_title: string | null;
}

export interface UnresolvedNetwork {
	network_name: string;
	/** True for a recognized over-the-air network (CBS, NBC, ABC, FOX, CW, PBS)
	 * that still has no matching local affiliate channel - false for a
	 * cable/streaming-only network (ESPN, TNT, ...), which always needs a
	 * manual channel mapping. */
	is_ota: boolean;
	games: UnresolvedNetworkGame[];
	/** Effective watch URL to show next to the network name - the user's
	 * saved custom link if any, else the curated well-known-network default,
	 * else null. */
	watch_url: string | null;
	/** The user's saved custom link, raw (null if never set) - used to seed
	 * the edit control, distinct from the curated default in `watch_url`. */
	custom_watch_url: string | null;
}

export interface NetworkMapEntry {
	network_name: string;
	channel_id: string;
	channel_number: string | null;
	channel_name: string | null;
	source: 'manual' | 'auto';
}

export interface XMLTVStats {
	url: string | null;
	last_refreshed_at: string | null;
	channels_in_feed: number;
	mapped_channels_count: number;
	channels_with_programs: number;
	programs_count: number;
	days_count: number;
	start_date: string | null;
	end_date: string | null;
	start_ts: number | null;
	end_ts: number | null;
}

export interface SchedulesDirectLineup {
	lineup: string;
	name: string;
	transport?: string;
	location?: string;
	uri?: string;
}

export interface SchedulesDirectHeadend {
	headend: string;
	lineups: SchedulesDirectLineup[];
	transport?: string;
	location?: string;
}

export interface SchedulesDirectStation {
	station_id: string;
	lineup_id: string;
	lineup_name?: string;
	channel_number?: string;
	name: string;
	callsign?: string;
}

export interface SchedulesDirectTestResult {
	ok: boolean;
	detail: {
		expires?: string;
		max_lineups?: number;
		lineups?: SchedulesDirectLineup[];
	} | null;
	error: string | null;
}

export interface HDHomeRunRecording extends ProgramArtworkSource {
	recording_id?: string | null;
	// Only present in the response of POST /api/watch/{channel}/start —
	// identifies this viewer's watch-session lifecycle (heartbeat/stop/
	// promote), distinct from recording_id which identifies the shared
	// capture that other viewers/schedules may also be attached to.
	session_id?: string | null;
	series_id?: string | null;
	title: string;
	episode_title?: string | null;
	season_number?: number | null;
	episode_number?: string | null;
	synopsis?: string | null;
	channel_number?: string | null;
	channel_name: string | null;
	start: number | null;
	record_end: number | null;
	play_url?: string | null;
	duration_seconds?: number | null;
	file_size_bytes?: number | null;
	has_captions?: boolean;
	video_codec?: string | null;
	video_width?: number | null;
	video_height?: number | null;
	audio_codec?: string | null;
	audio_channels?: number | null;
	original_air_date?: string | null;
	category?: string | null;
	category_type?: 'shows' | 'movies' | 'sports';
	is_dvr_file?: boolean;
	provider?: 'builtin' | 'hdhomerun';
	status?: string;
	// Built-in DVR only: never deleted automatically.
	protected?: boolean;
	// Built-in DVR only: the rule that recorded it, kept after the rule is gone.
	rule_title?: string | null;
	rule_source?: RuleSource | null;
}

export interface HDHomeRunRecordingDuplicateGroup {
	key: string;
	title: string;
	episode_title: string | null;
	category_type: 'shows' | 'movies' | 'sports';
	suggested_keep_id: string;
	recordings: HDHomeRunRecording[];
}

export interface BulkDeleteRecordingsResult {
	deleted: string[];
	failed: { recording_id: string; detail: string }[];
}

export interface HDHomeRunRecordingVideoInfo {
	codec: string | null;
	width: number | null;
	height: number | null;
	fps: number | null;
}

export interface HDHomeRunRecordingAudioInfo {
	index: number;
	codec: string | null;
	channels: number | null;
	language: string | null;
	title?: string | null;
	is_descriptive?: boolean;
	is_hearing_impaired?: boolean;
	is_commentary?: boolean;
	is_default?: boolean;
}

/** What /recording-stream will actually do for playback, per current settings. */
export interface HDHomeRunTranscodeInfo {
	transcoding: boolean;
	preset: string | null;
	preset_label: string | null;
	hardware: boolean;
}

/** A comskip/EDL-derived commercial break, in recording-relative seconds. */
export interface CommercialSegment {
	start_seconds: number;
	end_seconds: number;
}

/** GET /api/dvr/recording-detail — see backend/app/api/dvr.py. */
export interface HDHomeRunRecordingDetail {
	is_in_progress: boolean;
	duration_seconds: number | null;
	video: HDHomeRunRecordingVideoInfo | null;
	audio: HDHomeRunRecordingAudioInfo[];
	has_captions: boolean;
	transcode: HDHomeRunTranscodeInfo;
	/** Secondary (CEA-608 channel 2) caption track status - "unknown"
	 * while still checking, "available"/"unavailable" once resolved, or null
	 * for a finished recording (only live recordings run the channel-2
	 * pipeline) or one where track 2 has never been requested. */
	secondary_captions: 'unknown' | 'available' | 'unavailable' | null;
	/** comskip/EDL-derived commercial breaks; [] while in progress or when
	 * no sidecar .edl file exists (yet) for a finished recording. */
	commercial_segments: CommercialSegment[];
}

export interface HDHomeRunTranscodePreset {
	id: string;
	label: string;
	description: string;
	input_args: string[];
	output_args: string[];
	hardware: boolean;
}

export interface HWAccelDevice {
	path: string;
	mode?: string;
	owner_uid?: number;
	owner_gid?: number;
	readable?: boolean;
	writable?: boolean;
	error?: string;
}

export interface HWAccelProbe {
	ok: boolean;
	command: string | null;
	exit_code: number | null;
	output: string;
}

/** Report from GET /api/streaming/hwaccel-diagnostics — see backend/app/hwaccel.py. */
export interface HWAccelDiagnostics {
	device: string;
	process: { uid: number; gid: number; groups: number[] };
	dri: { dir_exists: boolean; devices: HWAccelDevice[] };
	ffmpeg: {
		version: string;
		hwaccels: string[];
		hardware_encoders: string[];
		ffmpeg_available: boolean;
	};
	vainfo: {
		ok: boolean;
		output: string;
		driver: string | null;
		profiles: Record<string, string[]>;
		can_decode_mpeg2: boolean;
		can_encode_h264: boolean;
	} | null;
	probes: Record<string, HWAccelProbe>;
	sample_error: string | null;
	summary: string[];
}

// Network-level integration settings (HDHomeRun, Schedules Direct, XMLTV) —
// shared per-device connection config edited once, not per widget instance.
// See backend/app/api/network_settings.py.
export interface NetworkIntegration {
	id: string;
	type: string;
	name: string;
	settings: Record<string, unknown>;
}

export interface NetworkTestConnectionResult {
	ok: boolean;
	detail: string | null;
	error: string | null;
}

export interface RecordingTrimStatus {
	state: 'idle' | 'running' | 'failed';
	progress: number | null;
	error: string | null;
	has_original: boolean;
	original_size_bytes: number | null;
	file_size_bytes: number | null;
	duration_seconds: number | null;
	suggested_end_seconds: number | null;
	operation?: 'trim' | 'remove_commercials' | null;
	/** The commercials found can be removed (no original is kept yet). */
	has_commercials?: boolean;
	/** Epoch seconds the kept original is deleted at; null keeps it. */
	original_kept_until?: number | null;
	/** 0 keeps originals until they're discarded. */
	original_retention_days?: number;
}

export type TestableService = 'tmdb' | 'thesportsdb' | 'espn' | 'xmltv';

export interface ServiceHealth {
	failing: boolean;
	error: string | null;
	last_success: number | null;
	last_error: number | null;
}

export interface AIListModelsResult {
	ok: boolean;
	models: string[];
	error: string | null;
}

// AI assistant settings — stored as the "ai" network integration (see
// backend/app/api/network_settings.py's KNOWN_INTEGRATION_TYPES). api_key is
// write-only (never read back); has_api_key reflects whether one is saved.
export interface AISettings {
	provider: string;
	base_url: string;
	model: string;
	system_prompt_custom: string;
	temperature: number;
	enable_recording_tools: boolean;
	has_api_key: boolean;
}

export interface AIChatContext {
	now?: string;
	timezone?: string;
	selected_channel?: string;
}

export type AIToolCallArguments = Record<string, unknown>;
export type AIToolResultContent = Record<string, unknown>;

// Mirrors backend/app/api/ai.py's `WireMessage` shapes exactly — resending
// prior tool_calls/tool results (not just prose) is what lets the assistant
// resolve a later turn like "all of those games" against an earlier
// search_guide result instead of needing to re-search for it.
export type AIChatMessage =
	| { role: 'user'; content: string }
	| {
			role: 'assistant';
			content: string;
			tool_calls?: { id: string; name: string; arguments: AIToolCallArguments }[];
	  }
	| { role: 'tool'; tool_call_id: string; name: string; content: AIToolResultContent };

// Shape of an action_preview event's `preview` field varies per tool
// (schedule_recording/cancel_recording_rule/delete_recording each preview
// different fields) — kept loose rather than a per-tool union since the
// drawer only ever renders it generically (label: value rows).
export type AIActionPreview = Record<string, unknown>;

// Mirrors backend/app/api/ai.py's `_sse()` payload shapes exactly, one
// variant per `type` discriminant.
export type AIStreamEvent =
	| { type: 'token'; text: string }
	| { type: 'tool_call'; id: string; tool: string; arguments: AIToolCallArguments }
	| { type: 'tool_status'; tool: string; status: 'running' | 'done' | 'error'; message?: string }
	| { type: 'tool_result'; id: string; tool: string; content: AIToolResultContent }
	| { type: 'action_preview'; action_id: string; tool: string; preview: AIActionPreview }
	| { type: 'error'; message: string }
	| { type: 'done' };

export interface AIStreamCallbacks {
	onToken?: (text: string) => void;
	onToolCall?: (id: string, tool: string, args: AIToolCallArguments) => void;
	onToolStatus?: (tool: string, status: 'running' | 'done' | 'error', message?: string) => void;
	onToolResult?: (id: string, tool: string, content: AIToolResultContent) => void;
	onActionPreview?: (actionId: string, tool: string, preview: AIActionPreview) => void;
	onError?: (message: string) => void;
	onDone?: () => void;
}

export interface UserProfile {
	id: string;
	name: string;
	avatar: string | null;
	has_pin: boolean;
}

export type UserRole = 'admin' | 'member';

export interface CurrentUser {
	id: string;
	name: string;
	avatar: string | null;
	role: UserRole;
	has_pin: boolean;
}

export interface UserPreferences {
	theme: string;
	voice_provider: string;
	voice_id: string;
	voice_name: string;
	locale: string;
}

export interface SetupStatus {
	needs_setup: boolean;
	allow_self_signup: boolean;
}

export interface HouseholdUser {
	id: string;
	name: string;
	avatar: string | null;
	has_pin: boolean;
	role: UserRole;
	created_at: string;
}

export interface JobRun {
	id: string;
	job_id: string;
	status: 'running' | 'success' | 'failed';
	started_at: string;
	finished_at: string | null;
	error: string | null;
}

export interface AdminJob {
	id: string;
	name: string;
	description: string;
	trigger: 'interval' | 'event';
	recent_runs: JobRun[];
}

// fetch() itself throws a TypeError before ever reaching a response — that's
// the one reliable signal that the request never made it to the server (CORS
// block, DNS failure, connection refused), as opposed to a server response
// that just wasn't `ok`. Used to tell "backend unreachable" apart from
// "backend responded with an error" in first-run/login error messaging.
export type FetchErrorKind = 'network' | 'server';

export function describeFetchError(error: unknown): FetchErrorKind {
	return error instanceof TypeError ? 'network' : 'server';
}

export class ApiError extends Error {
	constructor(
		message: string,
		readonly status: number,
	) {
		super(message);
	}
}

export const DEFAULT_FETCH_TIMEOUT_MS = 30_000;

export interface RequestOptions {
	timeoutMs?: number;
	signal?: AbortSignal;
}

function createRequestSignal(options?: RequestOptions): AbortSignal {
	const timeout = options?.timeoutMs ?? DEFAULT_FETCH_TIMEOUT_MS;
	const timeoutSignal = AbortSignal.timeout(timeout);
	if (!options?.signal) {
		return timeoutSignal;
	}
	if ('any' in AbortSignal && typeof AbortSignal.any === 'function') {
		return AbortSignal.any([options.signal, timeoutSignal]);
	}
	return options.signal;
}

// `credentials: 'include'` on every request so the session cookie
// (set by the backend as httponly, so JS can't attach it manually) round-trips
// even when the frontend and backend are on different ports/origins.
async function getJSON<T>(path: string, options?: RequestOptions): Promise<T> {
	const signal = createRequestSignal(options);
	const response = await fetch(`${PUBLIC_API_BASE_URL}${path}`, { credentials: 'include', signal });
	if (!response.ok) {
		const message = await _errorMessage(path, response);
		logger.warn(`Request to ${path} failed: ${response.status}`);
		throw new ApiError(message, response.status);
	}
	return _parseJsonBody<T>(response);
}

async function patchJSON<T>(path: string, body: Record<string, unknown>, options?: RequestOptions): Promise<T> {
	const signal = createRequestSignal(options);
	const response = await fetch(`${PUBLIC_API_BASE_URL}${path}`, {
		method: 'PATCH',
		credentials: 'include',
		headers: { 'Content-Type': 'application/json' },
		body: JSON.stringify(body),
		signal,
	});
	if (!response.ok) {
		const message = await _errorMessage(path, response);
		logger.warn(`Request to ${path} failed: ${response.status}`);
		throw new ApiError(message, response.status);
	}
	return _parseJsonBody<T>(response);
}

async function putJSON<T>(path: string, body?: Record<string, unknown>, options?: RequestOptions): Promise<T> {
	const signal = createRequestSignal(options);
	const response = await fetch(`${PUBLIC_API_BASE_URL}${path}`, {
		method: 'PUT',
		credentials: 'include',
		...(body !== undefined && {
			headers: { 'Content-Type': 'application/json' },
			body: JSON.stringify(body),
		}),
		signal,
	});
	if (!response.ok) {
		const message = await _errorMessage(path, response);
		logger.warn(`Request to ${path} failed: ${response.status}`);
		throw new ApiError(message, response.status);
	}
	return _parseJsonBody<T>(response);
}

// A 204 (or any other empty-bodied success response, e.g. heartbeat_watch's
// 204 No Content) has nothing for response.json() to parse - calling it
// anyway throws a SyntaxError ("Unexpected end of JSON input") as an
// unhandled rejection at whatever interval the caller polls on. Treating
// that specific failure as "nothing to parse" lets a `Promise<void>`-typed
// call just resolve with undefined instead.
async function _parseJsonBody<T>(response: Response): Promise<T> {
	try {
		return (await response.json()) as T;
	} catch (err) {
		if (err instanceof SyntaxError) return undefined as T;
		throw err;
	}
}

// Reads a failed response's `{detail: string}` body (FastAPI's HTTPException
// shape), if present, so callers can surface the server's actual reason
// (e.g. why an HDHomeRun DVR recording rule was rejected) instead of just a
// bare status code. Falls back to the status-only message when the body
// isn't JSON or has no `detail`.
async function _errorMessage(path: string, response: Response): Promise<string> {
	try {
		const body = await response.json();
		if (body && typeof body.detail === 'string' && body.detail) {
			return body.detail;
		}
	} catch {
		// Not JSON, or already consumed — fall through to the generic message.
	}
	return `Request to ${path} failed: ${response.status}`;
}

async function postJSON<T>(path: string, body?: Record<string, unknown>, options?: RequestOptions): Promise<T> {
	const signal = createRequestSignal(options);
	const response = await fetch(`${PUBLIC_API_BASE_URL}${path}`, {
		method: 'POST',
		credentials: 'include',
		...(body !== undefined && {
			headers: { 'Content-Type': 'application/json' },
			body: JSON.stringify(body),
		}),
		signal,
	});
	if (!response.ok) {
		const message = await _errorMessage(path, response);
		logger.warn(`Request to ${path} failed: ${response.status}`);
		throw new ApiError(message, response.status);
	}
	return _parseJsonBody<T>(response);
}

async function deleteJSON<T>(path: string, options?: RequestOptions): Promise<T> {
	const signal = createRequestSignal(options);
	const response = await fetch(`${PUBLIC_API_BASE_URL}${path}`, {
		method: 'DELETE',
		credentials: 'include',
		signal,
	});
	if (!response.ok) {
		const message = await _errorMessage(path, response);
		logger.warn(`Request to ${path} failed: ${response.status}`);
		throw new ApiError(message, response.status);
	}
	return _parseJsonBody<T>(response);
}

// No EventSource here — it can't send POST bodies or credentials, and the
// chat request needs both. Reads the response body manually instead,
// buffering by the SSE `\n\n` record delimiter (a chunk boundary can land
// mid-record) and dispatching each `data: {...}` line to the matching
// callback. Network/HTTP failures (never thrown past this function) are
// reported through onError, same as an in-stream `{"type":"error"}` event,
// so callers only need one failure path.
async function streamAIChat(
	body: { messages: AIChatMessage[]; context?: AIChatContext },
	callbacks: AIStreamCallbacks,
	options?: RequestOptions,
): Promise<void> {
	const signal = createRequestSignal(options);
	let response: Response;
	try {
		response = await fetch(`${PUBLIC_API_BASE_URL}/api/ai/chat`, {
			method: 'POST',
			credentials: 'include',
			headers: { 'Content-Type': 'application/json' },
			body: JSON.stringify(body),
			signal,
		});
	} catch {
		callbacks.onError?.('Could not reach the server.');
		callbacks.onDone?.();
		return;
	}

	if (!response.ok || !response.body) {
		const message = await _errorMessage('/api/ai/chat', response);
		callbacks.onError?.(message);
		callbacks.onDone?.();
		return;
	}

	const reader = response.body.getReader();
	const decoder = new TextDecoder();
	let buffer = '';

	function handleEvent(raw: string) {
		const line = raw.split('\n').find((l) => l.startsWith('data: '));
		if (!line) return;
		const event = JSON.parse(line.slice('data: '.length)) as AIStreamEvent;
		switch (event.type) {
			case 'token':
				callbacks.onToken?.(event.text);
				break;
			case 'tool_call':
				callbacks.onToolCall?.(event.id, event.tool, event.arguments);
				break;
			case 'tool_status':
				callbacks.onToolStatus?.(event.tool, event.status, event.message);
				break;
			case 'tool_result':
				callbacks.onToolResult?.(event.id, event.tool, event.content);
				break;
			case 'action_preview':
				callbacks.onActionPreview?.(event.action_id, event.tool, event.preview);
				break;
			case 'error':
				callbacks.onError?.(event.message);
				break;
			case 'done':
				callbacks.onDone?.();
				break;
		}
	}

	while (true) {
		const { done, value } = await reader.read();
		if (done) break;
		buffer += decoder.decode(value, { stream: true });
		let boundary = buffer.indexOf('\n\n');
		while (boundary !== -1) {
			handleEvent(buffer.slice(0, boundary));
			buffer = buffer.slice(boundary + 2);
			boundary = buffer.indexOf('\n\n');
		}
	}
}

export const api = {
	themes: () => getJSON<{ themes: { id: string; name: string }[]; default: string }>('/api/theme'),
	settings: () => getJSON<AppSettings>('/api/settings'),
	updateSettings: (partial: Record<string, string | number | boolean>) =>
		patchJSON<AppSettings>('/api/settings', partial),
	hdhomerunTranscodePresets: () => getJSON<HDHomeRunTranscodePreset[]>('/api/streaming/transcode-presets'),
	// Channel playback_url is a backend-relative proxy path — resolve it
	// against the API base the same way other stream URLs do.
	artworkUrl: (path: string) => `${PUBLIC_API_BASE_URL}${path}`,
	hdhomerunPlaybackUrl: (url: string) => (url.startsWith('/') ? `${PUBLIC_API_BASE_URL}${url}` : url),
	hdhomerunRecordingStreamUrl: (
		playUrl: string,
		options?: {
			start?: number;
			audioIndex?: number;
			recordingId?: string | null;
			quality?: string | null;
			provider?: 'builtin' | 'hdhomerun' | null;
		},
	) => {
		const params = new URLSearchParams({ url: playUrl });
		if (options?.start !== undefined) params.set('start', String(options.start));
		if (options?.audioIndex !== undefined) params.set('audio_index', String(options.audioIndex));
		if (options?.recordingId) params.set('recording_id', options.recordingId);
		if (options?.quality) params.set('quality', options.quality);
		if (options?.provider) params.set('provider', options.provider);
		return `${PUBLIC_API_BASE_URL}/api/dvr/recording-stream?${params.toString()}`;
	},
	getProgramInsights: (options: {
		title: string;
		episodeTitle?: string | null;
		seasonNumber?: number | null;
		category?: string | null;
		startTs?: number | null;
	}) => {
		const params = new URLSearchParams({ title: options.title });
		if (options.episodeTitle) params.set('episode_title', options.episodeTitle);
		if (options.seasonNumber !== undefined && options.seasonNumber !== null) {
			params.set('season_number', String(options.seasonNumber));
		}
		if (options.category) params.set('category', options.category);
		if (options.startTs !== undefined && options.startTs !== null) {
			params.set('start_ts', String(options.startTs));
		}
		return getJSON<InsightsResponse>(`/api/insights/program?${params.toString()}`);
	},
	hdhomerunRecordingDetail: (options: {
		url: string;
		recordingId: string;
		start?: number | null;
		recordEnd?: number | null;
		provider?: 'builtin' | 'hdhomerun' | null;
	}) => {
		const params = new URLSearchParams({ url: options.url, recording_id: options.recordingId });
		if (options.start !== undefined && options.start !== null) params.set('start', String(options.start));
		if (options.recordEnd !== undefined && options.recordEnd !== null) {
			params.set('record_end', String(options.recordEnd));
		}
		if (options.provider) params.set('provider', options.provider);
		return getJSON<HDHomeRunRecordingDetail>(`/api/dvr/recording-detail?${params.toString()}`);
	},
	hdhomerunRecordingCaptionsUrl: (options: {
		url: string;
		recordingId: string;
		recordEnd?: number | null;
		track?: 1 | 2;
		provider?: 'builtin' | 'hdhomerun' | null;
	}) => {
		const params = new URLSearchParams({ url: options.url, recording_id: options.recordingId });
		if (options.recordEnd !== undefined && options.recordEnd !== null) {
			params.set('record_end', String(options.recordEnd));
		}
		if (options.track !== undefined && options.track !== 1) {
			params.set('track', String(options.track));
		}
		if (options.provider) params.set('provider', options.provider);
		return `${PUBLIC_API_BASE_URL}/api/dvr/recording-captions.vtt?${params.toString()}`;
	},
	hdhomerunRecordingThumbnailSpriteUrl: (options: { url: string; recordingId: string; recordEnd?: number | null }) => {
		const params = new URLSearchParams({ url: options.url });
		if (options.recordEnd !== undefined && options.recordEnd !== null) {
			params.set('record_end', String(options.recordEnd));
		}
		return `${PUBLIC_API_BASE_URL}/api/dvr/recording-thumbnails/${options.recordingId}.jpg?${params.toString()}`;
	},
	hdhomerunRecordingThumbnailVttUrl: (options: { url: string; recordingId: string; recordEnd?: number | null }) => {
		const params = new URLSearchParams({ url: options.url });
		if (options.recordEnd !== undefined && options.recordEnd !== null) {
			params.set('record_end', String(options.recordEnd));
		}
		return `${PUBLIC_API_BASE_URL}/api/dvr/recording-thumbnails/${options.recordingId}.vtt?${params.toString()}`;
	},
	hdhomerunPlaylistUrl: (channelNumber: string) => `${PUBLIC_API_BASE_URL}/api/streaming/playlist/${channelNumber}`,
	// Google Cast entry points - both mirror a native (Apple) HLS session
	// creation call, but with for_cast=true so the returned playlist_url is
	// scoped to a cast token the receiver device can fetch without a cookie.
	// The backend normally returns playlist_url as an API-relative path (it
	// has no notion of this browser's origin) - a Cast receiver fetches it
	// directly over the LAN, not through this page, so it's resolved to an
	// absolute URL here before any caller sees it. When the backend itself
	// was reached via "localhost" (single-machine dev setups), it already
	// returns a *fully absolute* URL rewritten to its own LAN IP instead -
	// "localhost" in a URL handed to a receiver device means the receiver
	// itself, not this server (see hls_streaming.cast_playlist_url_for_request)
	// - so this only prefixes when the backend left it relative, same
	// already-absolute-or-not check as hdhomerunPlaybackUrl above.
	createChannelHlsSessionForCast: async (channelNumber: string) => {
		const session = await postJSON<HDHomeRunHLSSession>(
			`/api/streaming/hls/${encodeURIComponent(channelNumber)}?for_cast=true`,
		);
		return { ...session, playlist_url: api.hdhomerunPlaybackUrl(session.playlist_url) };
	},
	createRecordingHlsSessionForCast: async (options: {
		url: string;
		recordingId?: string | null;
		start?: number;
		audioIndex?: number;
		provider?: string;
	}) => {
		const session = await postJSON<HDHomeRunHLSSession>('/api/dvr/recording-stream-hls', {
			url: options.url,
			recording_id: options.recordingId ?? undefined,
			start: options.start,
			audio_index: options.audioIndex,
			provider: options.provider,
			for_cast: true,
		});
		return { ...session, playlist_url: api.hdhomerunPlaybackUrl(session.playlist_url) };
	},
	// Raw fetch with keepalive, same rationale as stopWatch above - this must
	// still reach the backend even if it's fired from a page-unload/close
	// path, and the response body (204, no content) isn't needed.
	stopHlsSession: (sessionId: string) => {
		fetch(`${PUBLIC_API_BASE_URL}/api/hls/${sessionId}/stop`, {
			method: 'POST',
			credentials: 'include',
			keepalive: true,
			signal: AbortSignal.timeout(5_000),
		}).catch(() => {
			// Best-effort: the idle-timeout reaper on the backend is the backstop.
		});
	},
	// Admin-only, and slow by design: it test-encodes a short clip through
	// each plausible preset, so budget several seconds.
	hdhomerunHwaccelDiagnostics: (device?: string) =>
		getJSON<HWAccelDiagnostics>(
			`/api/streaming/hwaccel-diagnostics${device ? `?device=${encodeURIComponent(device)}` : ''}`,
		),
	addHDHomeRunRecordingRule: (rule: {
		series_id?: string;
		date_time?: number;
		channel?: string | null;
		recent_only?: boolean;
		start_padding?: number;
		end_padding?: number;
		max_episodes_to_keep?: number | null;
		server?: 'builtin' | 'hdhomerun';
		title?: string;
		title_match_mode?: 'exact' | 'contains';
		keyword_query?: string | null;
		comskip_override?: 'default' | 'always' | 'never';
		commercial_cut_override?: 'default' | 'always' | 'never';
	}) => postJSON<HDHomeRunRecordingRule[]>('/api/dvr/recording-rules', rule),
	updateHDHomeRunRecordingRule: (
		ruleId: string,
		rule: {
			series_id?: string;
			date_time?: number;
			channel?: string | null;
			recent_only?: boolean;
			start_padding?: number;
			end_padding?: number;
			max_episodes_to_keep?: number | null;
			server?: 'builtin' | 'hdhomerun';
			title?: string;
			title_match_mode?: 'exact' | 'contains';
			keyword_query?: string | null;
			comskip_override?: 'default' | 'always' | 'never';
			commercial_cut_override?: 'default' | 'always' | 'never';
		},
	) => putJSON<HDHomeRunRecordingRule[]>(`/api/dvr/recording-rules/${ruleId}`, rule),
	deleteHDHomeRunRecordingRule: (ruleId: string) =>
		deleteJSON<HDHomeRunRecordingRule[]>(`/api/dvr/recording-rules/${ruleId}`),
	findDuplicateRecordings: () => getJSON<HDHomeRunRecordingDuplicateGroup[]>('/api/dvr/recordings/duplicates'),
	bulkDeleteRecordings: (recordingIds: string[]) =>
		postJSON<BulkDeleteRecordingsResult>('/api/dvr/recordings/bulk-delete', { recording_ids: recordingIds }),
	setRecordingProtected: (recordingId: string, isProtected: boolean) =>
		patchJSON<{ recording_ids: string[]; protected: boolean }>(`/api/dvr/recordings/${recordingId}`, {
			protected: isProtected,
		}),
	deleteRecording: (recordingId: string) => deleteJSON<{ status: string }>(`/api/dvr/recordings/${recordingId}`),
	getHDHomeRunGuide: (start?: number, end?: number) => {
		const params = new URLSearchParams();
		if (start !== undefined) params.set('start', String(start));
		if (end !== undefined) params.set('end', String(end));
		const query = params.toString();
		return getJSON<HDHomeRunFullGuideChannel[]>(`/api/guide${query ? `?${query}` : ''}`);
	},
	getHDHomeRunChannels: () => getJSON<HDHomeRunChannelsResponse>('/api/guide/channels'),
	getDiscovery: () => getJSON<DiscoveryResponse>('/api/discovery'),
	getDvrInfo: () => getJSON<HDHomeRunDvrInfo>('/api/dvr/info'),
	listRecordings: (params?: { search?: string; limit?: number; offset?: number }) => {
		const query = new URLSearchParams();
		if (params?.search) query.set('search', params.search);
		if (params?.limit !== undefined) query.set('limit', String(params.limit));
		if (params?.offset !== undefined) query.set('offset', String(params.offset));
		const qs = query.toString();
		return getJSON<HDHomeRunRecording[]>(`/api/dvr/recordings${qs ? `?${qs}` : ''}`);
	},
	listScheduledAirings: () => getJSON<ScheduledAiring[]>('/api/dvr/scheduled'),
	setAiringSkipped: (scheduledId: string, cancelled: boolean) =>
		patchJSON<ScheduledAiring[]>(`/api/dvr/scheduled/${encodeURIComponent(scheduledId)}`, { cancelled }),
	listRecordingRules: () => getJSON<HDHomeRunRecordingRule[]>('/api/dvr/recording-rules'),
	recordingRuleDefaults: () => getJSON<RecordingRuleDefaults>('/api/dvr/recording-rules/defaults'),
	getTunerStatus: () => getJSON<HDHomeRunTuner[]>('/api/tuner/status'),
	getTunerInfo: () => getJSON<HDHomeRunTunerInfo>('/api/tuner/info'),
	terminateTuner: (index: number) =>
		postJSON<{ ok: boolean; message: string; tuners: HDHomeRunTuner[] }>(`/api/tuner/${index}/terminate`),
	listNetworkIntegrations: () => getJSON<NetworkIntegration[]>('/api/network-settings'),
	getNetworkIntegration: (type: string) => getJSON<NetworkIntegration>(`/api/network-settings/${type}`),
	updateNetworkIntegration: (type: string, settings: Record<string, unknown>) =>
		patchJSON<NetworkIntegration>(`/api/network-settings/${type}`, settings),
	getRecordingTrim: (recordingId: string) =>
		getJSON<RecordingTrimStatus>(`/api/dvr/recordings/${encodeURIComponent(recordingId)}/trim`),
	startRecordingTrim: (recordingId: string, range: { start_seconds: number; end_seconds: number }) =>
		postJSON<RecordingTrimStatus>(`/api/dvr/recordings/${encodeURIComponent(recordingId)}/trim`, range),
	restoreRecordingOriginal: (recordingId: string) =>
		postJSON<RecordingTrimStatus>(`/api/dvr/recordings/${encodeURIComponent(recordingId)}/trim/restore`),
	discardRecordingOriginal: (recordingId: string) =>
		postJSON<RecordingTrimStatus>(`/api/dvr/recordings/${encodeURIComponent(recordingId)}/trim/discard`),
	removeRecordingCommercials: (recordingId: string) =>
		postJSON<RecordingTrimStatus>(`/api/dvr/recordings/${encodeURIComponent(recordingId)}/remove-commercials`, {
			acknowledge_risk: true,
		}),
	getServicesHealth: () => getJSON<Record<string, ServiceHealth>>('/api/network-settings/health'),
	testServiceConnection: (service: TestableService, settings: Record<string, unknown>) =>
		postJSON<NetworkTestConnectionResult>(`/api/network-settings/${service}/test-connection`, settings),
	testHDHomeRunTunerConnection: (settings: Record<string, unknown>) =>
		postJSON<NetworkTestConnectionResult>('/api/network-settings/hdhomerun/test-tuner-connection', settings),
	testHDHomeRunDvrConnection: (settings: Record<string, unknown>) =>
		postJSON<NetworkTestConnectionResult>('/api/network-settings/hdhomerun/test-dvr-connection', settings),
	testHDHomeRunRecordingsMount: (settings: Record<string, unknown>) =>
		postJSON<NetworkTestConnectionResult>('/api/network-settings/hdhomerun/test-recordings-mount', settings),
	testHDHomeRunSshConnection: (settings: Record<string, unknown>) =>
		postJSON<NetworkTestConnectionResult>('/api/network-settings/hdhomerun/test-ssh-connection', settings),
	testSchedulesDirectConnection: (settings: Record<string, unknown>) =>
		postJSON<SchedulesDirectTestResult>('/api/network-settings/schedules-direct/test-connection', settings),
	getSchedulesDirectLineups: () => getJSON<SchedulesDirectLineup[]>('/api/network-settings/schedules-direct/lineups'),
	getSchedulesDirectHeadends: (postalCode: string, country = 'USA') =>
		getJSON<SchedulesDirectHeadend[]>(
			`/api/network-settings/schedules-direct/headends?postal_code=${encodeURIComponent(postalCode)}&country=${encodeURIComponent(country)}`,
		),
	addSchedulesDirectLineup: (lineupId: string) =>
		postJSON<{ code?: number; message?: string }>(
			`/api/network-settings/schedules-direct/lineups/${encodeURIComponent(lineupId)}`,
		),
	deleteSchedulesDirectLineup: (lineupId: string) =>
		deleteJSON<{ code?: number; message?: string }>(
			`/api/network-settings/schedules-direct/lineups/${encodeURIComponent(lineupId)}`,
		),
	testAIConnection: (settings: Record<string, unknown>) =>
		postJSON<NetworkTestConnectionResult>('/api/ai/test-connection', settings),
	listAIModels: (settings: Record<string, unknown>) => postJSON<AIListModelsResult>('/api/ai/list-models', settings),
	streamAIChat,
	confirmAIAction: (actionId: string) => postJSON<{ result: unknown }>(`/api/ai/actions/${actionId}/confirm`),
	cancelAIAction: (actionId: string) => postJSON<{ ok: boolean }>(`/api/ai/actions/${actionId}/cancel`),
	listUsers: () => getJSON<UserProfile[]>('/api/users'),
	createUser: (name: string, avatar?: string, pin?: string) =>
		postJSON<CurrentUser>('/api/users', {
			name,
			...(avatar !== undefined && { avatar }),
			...(pin !== undefined && { pin }),
		}),
	loginUser: (id: string, pin?: string) => postJSON<CurrentUser>(`/api/users/${id}/login`, { pin }),
	logoutUser: () => postJSON<{ status: string }>('/api/users/logout'),
	currentUser: () => getJSON<CurrentUser>('/api/users/me'),
	updateUser: (partial: { name?: string; avatar?: string; pin?: string; current_pin?: string }) =>
		patchJSON<CurrentUser>('/api/users/me', partial),
	deleteUser: () => deleteJSON<{ status: string }>('/api/users/me'),
	getPreferences: () => getJSON<UserPreferences>('/api/users/me/preferences'),
	updatePreferences: (partial: Partial<UserPreferences>) =>
		patchJSON<UserPreferences>('/api/users/me/preferences', partial),
	setupStatus: () => getJSON<SetupStatus>('/api/setup/status'),
	createSetupAdmin: (name: string, avatar?: string, pin?: string) =>
		postJSON<CurrentUser>('/api/setup/admin', {
			name,
			...(avatar !== undefined && { avatar }),
			...(pin !== undefined && { pin }),
		}),
	listHouseholdUsers: () => getJSON<HouseholdUser[]>('/api/admin/users'),
	createHouseholdUser: (payload: { name: string; avatar?: string | null; pin?: string | null; role?: UserRole }) =>
		postJSON<HouseholdUser>('/api/admin/users', payload),
	updateHouseholdUser: (
		id: string,
		payload: {
			name?: string;
			avatar?: string | null;
			pin?: string | null;
			role?: UserRole;
		},
	) => patchJSON<HouseholdUser>(`/api/admin/users/${id}`, payload),
	updateUserRole: (id: string, role: UserRole) => patchJSON<HouseholdUser>(`/api/admin/users/${id}/role`, { role }),
	removeHouseholdUser: (id: string) => deleteJSON<{ status: string }>(`/api/admin/users/${id}`),
	listJobs: () => getJSON<AdminJob[]>('/api/admin/jobs'),
	triggerJob: (id: string) => postJSON<{ status: string }>(`/api/admin/jobs/${id}/run`),
	getChannelSettings: () => getJSON<HDHomeRunChannelSetting[]>('/api/guide/channels/settings'),
	updateChannelSetting: (
		channelId: string,
		payload: {
			guide_provider?: 'hdhomerun_cloud' | 'xmltv' | 'schedules_direct' | null;
			xmltv_channel_id?: string | null;
			xmltv_display_name?: string | null;
			sd_station_id?: string | null;
			sd_lineup_id?: string | null;
			is_favorite?: boolean;
			hidden?: boolean;
		},
	) => patchJSON<HDHomeRunChannelSetting>(`/api/guide/channels/${channelId}`, payload as Record<string, unknown>),
	getXmltvFeedChannels: () => getJSON<XMLTVFeedChannel[]>('/api/guide/xmltv-feed-channels'),
	getXmltvStats: () => getJSON<XMLTVStats>('/api/guide/xmltv/stats'),
	reloadXmltvGuide: () => postJSON<{ ok: boolean; stats: XMLTVStats; message: string }>('/api/guide/xmltv/reload'),

	getSportsLeagues: () => getJSON<{ leagues: string[] }>('/api/sports/leagues'),
	getSportsLeagueTeams: (league: string) =>
		getJSON<{ teams: SportsTeam[] }>(`/api/sports/leagues/${encodeURIComponent(league)}/teams`),
	getSportsFavorites: () => getJSON<{ favorites: SportsFavorite[] }>('/api/sports/favorites'),
	addSportsFavorite: (payload: { league: string; espn_team_id: string; team_display_name?: string | null }) =>
		postJSON<SportsFavorite>('/api/sports/favorites', payload as Record<string, unknown>),
	updateSportsFavorite: (favoriteId: string, enabled: boolean) =>
		patchJSON<SportsFavorite>(`/api/sports/favorites/${favoriteId}`, { enabled }),
	deleteSportsFavorite: (favoriteId: string) => deleteJSON<void>(`/api/sports/favorites/${favoriteId}`),
	getUnresolvedSportsNetworks: () =>
		getJSON<{ unresolved_networks: UnresolvedNetwork[] }>('/api/sports/unresolved-networks'),
	getSportsNetworkMap: () => getJSON<{ network_map: NetworkMapEntry[] }>('/api/sports/network-map'),
	saveSportsNetworkMapEntry: (networkName: string, channelId: string) =>
		putJSON<NetworkMapEntry>(`/api/sports/network-map/${encodeURIComponent(networkName)}`, {
			channel_id: channelId,
		}),
	deleteSportsNetworkMapEntry: (networkName: string) =>
		deleteJSON<void>(`/api/sports/network-map/${encodeURIComponent(networkName)}`),
	saveSportsNetworkWatchLink: (networkName: string, url: string) =>
		putJSON<{ network_name: string; url: string }>(
			`/api/sports/network-watch-link/${encodeURIComponent(networkName)}`,
			{ url },
		),
	deleteSportsNetworkWatchLink: (networkName: string) =>
		deleteJSON<void>(`/api/sports/network-watch-link/${encodeURIComponent(networkName)}`),
	getSchedulesDirectStations: () => getJSON<SchedulesDirectStation[]>('/api/guide/schedules-direct-stations'),
	refreshGuide: () => postJSON<{ status: string; message: string }>('/api/guide/refresh'),
	// Auto-starts (or attaches to an already-running) hidden recording behind
	// a live channel so the player can reuse the in-progress-recording
	// playback path (pause/rewind). Returns recording_id: null when no tuner
	// is free and no capture already exists — caller falls back to plain live
	// streaming. session_id identifies this viewer's own lifecycle for
	// heartbeat/stop/promote, distinct from the shared recording_id. See
	// backend/app/api/watch.py.
	startWatch: (channelNumber: string, quality?: string | null) => {
		const params = quality ? `?${new URLSearchParams({ quality }).toString()}` : '';
		return postJSON<HDHomeRunRecording | { recording_id: null; session_id: null }>(
			`/api/watch/${channelNumber}/start${params}`,
		);
	},
	heartbeatWatch: (sessionId: string) => postJSON<void>(`/api/watch/${sessionId}/heartbeat`),
	promoteWatch: (
		sessionId: string,
		options?: {
			title?: string;
			episode_title?: string;
			season_number?: number;
			episode_number?: number;
			synopsis?: string;
			image_url?: string;
			original_air_date?: string;
			category?: string;
			end_ts?: number;
		},
	) => postJSON<HDHomeRunRecording>(`/api/watch/${sessionId}/promote`, options ?? {}),
	// Raw fetch with keepalive (not postJSON) so this survives a tab close/
	// navigation that would otherwise cancel an in-flight request.
	stopWatch: (sessionId: string) => {
		fetch(`${PUBLIC_API_BASE_URL}/api/watch/${sessionId}/stop`, {
			method: 'POST',
			credentials: 'include',
			keepalive: true,
			signal: AbortSignal.timeout(5_000),
		}).catch(() => {
			// Best-effort: reap_stale_watches on the backend is the backstop.
		});
	},
	createSyncPlayRoom: (content: SyncPlayContent, userName?: string) =>
		postJSON<CreateSyncPlayRoomResponse>('/api/syncplay/rooms', {
			content,
			...(userName !== undefined && { user_name: userName }),
		}),
	getSyncPlayRoom: (roomCode: string) => getJSON<SyncPlayRoom>(`/api/syncplay/rooms/${encodeURIComponent(roomCode)}`),
	syncPlayWsUrl: (roomCode: string, token?: string, userName?: string) => {
		const base =
			PUBLIC_API_BASE_URL || (typeof window !== 'undefined' ? window.location.origin : 'http://localhost:8000');
		const wsBase = base.replace(/^http/, 'ws');
		const params = new URLSearchParams();
		if (token) params.set('token', token);
		if (userName) params.set('user_name', userName);
		const qs = params.toString();
		return `${wsBase}/api/syncplay/ws/${encodeURIComponent(roomCode)}${qs ? `?${qs}` : ''}`;
	},
};
