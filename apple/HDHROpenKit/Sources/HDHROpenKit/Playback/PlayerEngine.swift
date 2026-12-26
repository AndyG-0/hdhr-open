import AVFoundation
import Combine
import Foundation
import GroupActivities
#if os(iOS)
    import AVKit
#endif

public enum PlaybackState: Equatable, Sendable {
    case idle
    case loading
    case playing
    case paused
    case buffering
    case failed(String)
}

@MainActor
public final class PlayerEngine: NSObject, ObservableObject {
    @Published public private(set) var state: PlaybackState = .idle
    @Published public private(set) var currentTime = 0.0
    @Published public private(set) var timeOffset = 0.0
    @Published public private(set) var duration = 0.0
    @Published public private(set) var isLive = false
    @Published public private(set) var isSeekable = false
    @Published public private(set) var currentAudioTrack: HDHomeRunRecordingAudioInfo?
    @Published public private(set) var availableAudioTracks: [HDHomeRunRecordingAudioInfo] = []
    @Published public private(set) var videoSpecs: HDHomeRunRecordingVideoInfo?
    @Published public private(set) var transcodeInfo: HDHomeRunTranscodeInfo?
    /// `internal(set)` (not `private(set)`) so `@testable import` test code can
    /// inject a fake value to drive `PlayerViewModel.sampleAutoQualityTick()`'s
    /// throughput branches, mirroring `StreamSessionCoordinator.activeHLSSessionId`'s
    /// existing pattern for the same reason.
    @Published public internal(set) var observedBitrate: Double?
    /// Timestamp of the most recent stall - an `AVPlayerItem.playbackStalledNotification`
    /// after playback has already started once since the last `loadMedia()`
    /// (mirrors the web player's `currentTime > 0` guard on `waiting` events
    /// and Android's `hasStartedPlaybackSinceLoad`, so the initial pre-roll
    /// buffering never counts as a stall). `PlayerViewModel`'s auto-quality
    /// poll collects this to drive its own rolling stall-window count.
    @Published public private(set) var stallPulse: Date?
    @Published public private(set) var commercialSegments: [HDHomeRunCommercialSegment] = []
    /// Whether AirPlay (or another external-playback route) is currently
    /// active - the app shell (`HDHROpeniOSApp`/`HDHROpenTVApp`) reads this
    /// to skip tearing the player down on `scenePhase == .background`, since
    /// backgrounding is the normal, expected state while AirPlaying.
    @Published public private(set) var isExternalPlaybackActive = false
    /// Whether this device/OS supports Picture in Picture at all - the
    /// player toolbar reads this to hide the PiP button entirely rather
    /// than show a control that can never work. Declared unconditionally
    /// (like `isExternalPlaybackActive`) so tvOS/macOS-test-host code never
    /// sees a missing symbol; it simply stays `false` off iOS.
    @Published public private(set) var isPictureInPictureSupported = false
    /// Whether a Picture in Picture session is currently active - read by
    /// the app shell (`HDHROpeniOSApp`) to skip tearing the player down on
    /// `scenePhase == .background`, mirroring `isExternalPlaybackActive`
    /// above, since backgrounding is the normal, expected state while PiP
    /// is showing the floating window.
    @Published public private(set) var isPictureInPictureActive = false
    @Published public private(set) var isMuted = false
    /// `AVPlayerItem.preferredPeakBitRate` applied to every item this engine
    /// loads - `0` means unlimited. Not reset by `reset()`, mirroring
    /// `isMuted`'s treatment, so a background multi-view slot that
    /// re-negotiates a new stream stays capped across the reload instead of
    /// silently reverting to unlimited.
    @Published public private(set) var preferredPeakBitRate: Double = 0

    public private(set) var avPlayer: AVPlayer?

    /// FairPlay key session and delegate for the current DRM channel. Retained
    /// for the lifetime of the current `AVPlayerItem` and expired on `reset()`.
    private var fairPlayKeySession: AVContentKeySession?
    private var fairPlayKeyDelegate: FairPlayContentKeyDelegate?

    #if os(iOS)
        private var pictureInPictureController: AVPictureInPictureController?
    #endif

    private var timeObserverToken: Any?
    private var itemStatusObserver: AnyCancellable?
    private var itemAccessLogObserver: AnyCancellable?
    private var itemErrorLogObserver: AnyCancellable?
    private var itemStallObserver: AnyCancellable?
    /// Guards `stallPulse` against counting the initial pre-roll buffering
    /// (before the item has ever reached `.readyToPlay` once) as a stall -
    /// mirrors Android's identically-named flag. Set `true` on
    /// `.readyToPlay`, reset on every `reset()`.
    private var hasStartedPlaybackSinceLoad = false
    // Lives for the lifetime of `avPlayer` (a single instance reused across
    // `loadMedia` calls via `replaceCurrentItem`), not per-item - never torn
    // down in `reset()`. `timeControlStatus` reflects whether AVPlayer is
    // actually advancing playback at rate, unlike `AVPlayerItem.isPlaybackBufferEmpty`
    // (the previous signal here), which is unreliable for near-live-edge HLS:
    // a slim live buffer window reports "empty" between segment fetches even
    // while playback proceeds smoothly, which left `state` stuck at
    // `.buffering` indefinitely - freezing both the loading spinner and the
    // controls auto-hide timer (which only runs while state == .playing).
    private var timeControlStatusObserver: AnyCancellable?
    private var externalPlaybackObserver: AnyCancellable?
    private var cancellables = Set<AnyCancellable>()

    override public init() {
        let player = AVPlayer()
        super.init()
        avPlayer = player
        timeControlStatusObserver = player.publisher(for: \.timeControlStatus)
            .receive(on: DispatchQueue.main)
            .sink { [weak self] status in
                guard let self else { return }
                switch status {
                case .waitingToPlayAtSpecifiedRate:
                    if state == .playing {
                        state = .buffering
                    }
                case .playing:
                    if state == .buffering {
                        state = .playing
                    }
                case .paused:
                    if state == .buffering {
                        state = .paused
                    }
                @unknown default:
                    break
                }
            }

        #if canImport(UIKit)
            // Both default to true already, but set explicitly - this
            // is the entry point that lets AVPlayer route to an AirPlay device at
            // all, and the second flag keeps that route alive while showing a
            // mirrored/black local screen instead of dropping back to this
            // device the moment it isn't the visible screen.
            player.allowsExternalPlayback = true
            player.usesExternalPlaybackWhileExternalScreenIsActive = true

            // Configuring the audio session is otherwise entirely absent from
            // this codebase - without `.playback`, audio (and therefore AirPlay
            // audio routing) doesn't survive the app being backgrounded or the
            // silent switch. `.moviePlayback`/`.longFormVideo` mirror Apple's own
            // guidance for a video-playback app like this one - `.longFormVideo`
            // is iOS-only (unavailable on tvOS), so tvOS gets the same category/
            // mode without a route-sharing policy override.
            #if os(iOS)
                try? AVAudioSession.sharedInstance().setCategory(.playback, mode: .moviePlayback, policy: .longFormVideo)
            #else
                try? AVAudioSession.sharedInstance().setCategory(.playback, mode: .moviePlayback)
            #endif
            try? AVAudioSession.sharedInstance().setActive(true)

            externalPlaybackObserver = player.publisher(for: \.isExternalPlaybackActive)
                .receive(on: DispatchQueue.main)
                .sink { [weak self] isActive in
                    self?.isExternalPlaybackActive = isActive
                }

            #if os(iOS)
                isPictureInPictureSupported = AVPictureInPictureController.isPictureInPictureSupported()
            #endif
        #endif
    }

    public func loadMedia(
        url: URL,
        isLive: Bool = false,
        isSeekable: Bool = true,
        initialStart: Double? = nil,
        initialDuration: Double? = nil,
        initialTimeOffset: Double = 0.0,
        headers: [String: String] = [:],
        autoplay: Bool = true,
        drm: DrmPlaybackConfig? = nil
    ) {
        reset()
        self.isLive = isLive
        self.isSeekable = isSeekable
        timeOffset = initialTimeOffset
        if let initDur = initialDuration, initDur > 0 {
            duration = initDur
        }
        currentTime = initialTimeOffset + (initialStart ?? 0.0)
        state = .loading

        Log.player.info("Loading media: \(url.absoluteString, privacy: .public) isLive=\(isLive) isSeekable=\(isSeekable)")

        let asset = if headers.isEmpty {
            AVURLAsset(url: url)
        } else {
            // "AVURLAssetHTTPHeaderFieldsKey" has no public Swift symbol in
            // current SDKs (Apple dropped the header declaration but the
            // framework still honors the raw string key) - this is the
            // standard workaround for authenticating AVPlayer's own HLS
            // playlist/segment requests, which never go through APIClient.
            AVURLAsset(url: url, options: ["AVURLAssetHTTPHeaderFieldsKey": headers])
        }
        if let drm, drm.scheme == .fairPlay {
            setupFairPlay(for: asset, config: drm)
        }

        let playerItem = AVPlayerItem(asset: asset)
        playerItem.preferredPeakBitRate = preferredPeakBitRate

        if let start = initialStart, start > 0 {
            playerItem.seek(to: CMTime(seconds: start, preferredTimescale: 600), completionHandler: nil)
        }

        setupItemObservers(for: playerItem)

        if avPlayer == nil {
            avPlayer = AVPlayer(playerItem: playerItem)
        } else {
            avPlayer?.replaceCurrentItem(with: playerItem)
        }
        avPlayer?.isMuted = isMuted

        setupTimeObserver()
        if autoplay {
            avPlayer?.play()
        } else {
            // `state` was set to `.loading` above; without this, skipping
            // autoplay would leave it stuck there forever since nothing else
            // drives it to `.paused` (the timeControlStatus observer only
            // transitions out of `.buffering`, not `.loading`).
            avPlayer?.pause()
            state = .paused
        }
    }

    public func setMuted(_ muted: Bool) {
        isMuted = muted
        avPlayer?.isMuted = muted
    }

    /// Sets the decode bitrate cap for the current and all future items this
    /// engine loads (`0` = unlimited). Used by multi-view to cap non-focused
    /// tiles' decode/bandwidth cost while keeping them visibly live.
    public func setPreferredPeakBitRate(_ bitRate: Double) {
        preferredPeakBitRate = bitRate
        avPlayer?.currentItem?.preferredPeakBitRate = bitRate
    }

    public func play() {
        // If this is a live stream and playback was paused long enough that
        // the current position has fallen behind the seekable window:
        if isLive, let ranges = avPlayer?.currentItem?.seekableTimeRanges, let lastRange = ranges.last?.timeRangeValue {
            let liveEdge = lastRange.start.seconds + lastRange.duration.seconds
            let currentRel = currentTime - timeOffset
            let earliestValid = ranges.first?.timeRangeValue.start.seconds ?? 0
            if currentRel < earliestValid {
                Log.player.info("Live stream fell behind rolling buffer, seeking to live edge (\(liveEdge)s)")
                let target = CMTime(seconds: max(0, liveEdge - 1.0), preferredTimescale: 600)
                avPlayer?.seek(to: target, toleranceBefore: .positiveInfinity, toleranceAfter: .positiveInfinity)
            }
        }
        avPlayer?.play()
        if state == .paused {
            state = .playing
        }
    }

    public func pause() {
        avPlayer?.pause()
        // Live HLS can flicker into `.buffering` (see `timeControlStatusObserver`
        // above) - pausing while buffering must still land on `.paused`, or
        // `state` gets stuck showing the loading spinner even though the
        // player has genuinely paused, and `togglePlayPause` below then has
        // no matching branch to recover from it.
        if state == .playing || state == .buffering {
            state = .paused
        }
    }

    public func togglePlayPause() {
        if state == .playing || state == .buffering {
            pause()
        } else if state == .paused {
            play()
        }
    }

    public func seek(to seconds: Double) {
        guard isSeekable else { return }
        let clamped = max(0, min(seconds, duration > 0 ? duration : seconds))
        // Set optimistically, before the AVPlayer seek completes, so
        // dependents that read `currentTime` right after calling `seek`
        // (e.g. caption resync) see the new position immediately.
        currentTime = clamped
        let relativeSeconds = max(0, clamped - timeOffset)
        let targetTime = CMTime(seconds: relativeSeconds, preferredTimescale: 600)
        let tolerance = CMTime(seconds: 1, preferredTimescale: 600)
        avPlayer?.seek(to: targetTime, toleranceBefore: tolerance, toleranceAfter: tolerance) { [weak self] finished in
            if finished {
                Task { @MainActor in
                    self?.currentTime = clamped
                }
            }
        }
    }

    /// Whether the given absolute target position falls within AVPlayer's
    /// currently buffered seekable ranges (accounting for timeOffset).
    public func isPositionInSeekableRange(_ seconds: Double) -> Bool {
        guard isSeekable, let ranges = avPlayer?.currentItem?.seekableTimeRanges, !ranges.isEmpty else { return false }
        let relativeSeconds = seconds - timeOffset
        guard relativeSeconds >= 0 else { return false }
        for value in ranges {
            let range = value.timeRangeValue
            let start = range.start.seconds
            let end = start + range.duration.seconds
            let effectiveEnd = max(start, end - 0.5)
            if relativeSeconds >= start, relativeSeconds <= effectiveEnd {
                return true
            }
        }
        return false
    }

    public func setCommercialSegments(_ segments: [HDHomeRunCommercialSegment]) {
        commercialSegments = segments
    }

    /// The commercial segment `currentTime` currently falls inside, if any -
    /// drives the "Skip Commercial" affordance on every playback surface.
    public var activeCommercialSegment: HDHomeRunCommercialSegment? {
        commercialSegments.first { currentTime >= $0.startSeconds && currentTime < $0.endSeconds }
    }

    public func skipForward(seconds: Double = 10.0) {
        seek(to: currentTime + seconds)
    }

    public func skipBackward(seconds: Double = 10.0) {
        seek(to: max(0, currentTime - seconds))
    }

    /// Hands the current `avPlayer` off to `AVPlayerPlaybackCoordinator` for
    /// a SharePlay `GroupSession` - from here on, `AVPlayer`
    /// itself synchronizes play/pause/seek/rate/buffering with every other
    /// participant. Safe to call once and forget: `avPlayer` is a single
    /// long-lived instance reused via `replaceCurrentItem` across every
    /// `loadMedia()` call, so coordination persists across content switches.
    public func coordinateWithGroupSession(_ session: GroupSession<WatchProgramActivity>) {
        avPlayer?.playbackCoordinator.coordinateWithSession(session)
    }

    public func setAudioTracks(_ tracks: [HDHomeRunRecordingAudioInfo], selectedTrack: HDHomeRunRecordingAudioInfo? = nil) {
        availableAudioTracks = tracks
        if let selected = selectedTrack {
            currentAudioTrack = selected
        } else if currentAudioTrack == nil, let first = tracks.first {
            currentAudioTrack = first
        }
    }

    public func selectAudioTrack(_ track: HDHomeRunRecordingAudioInfo) {
        currentAudioTrack = track
    }

    public func setVideoSpecs(_ specs: HDHomeRunRecordingVideoInfo?) {
        videoSpecs = specs
    }

    public func setTranscodeInfo(_ info: HDHomeRunTranscodeInfo?) {
        transcodeInfo = info
    }

    public func setDuration(_ dur: Double) {
        duration = dur
    }

    public func setFailed(_ message: String) {
        state = .failed(message)
    }

    /// Callers use this to show the loading spinner immediately, before
    /// `loadMedia` is reachable - session negotiation (HTTP round trip(s) to
    /// start a watch session / HLS packaging session, plus ffmpeg's own
    /// startup) can take several seconds on its own, and without this the
    /// screen sits at `.idle` (no spinner) showing nothing but black.
    public func setLoading() {
        state = .loading
    }

    /// Prepares engine state for an asynchronous server-side seek without
    /// attempting an out-of-range seek on the current AVPlayerItem.
    /// Locks `currentTime` to the target position so UI dependents (scrub bar,
    /// time labels, caption resync) update immediately, pauses playback on the
    /// current item so it does not snap back to 0:00 or advance from the wrong
    /// frame, and enters buffering state while the new stream session is started.
    public func prepareForServerSeek(to targetSeconds: Double) {
        let clamped = max(0, min(targetSeconds, duration > 0 ? duration : targetSeconds))
        currentTime = clamped
        avPlayer?.pause()
        state = .buffering
    }

    public func reset() {
        if let token = timeObserverToken {
            avPlayer?.removeTimeObserver(token)
            timeObserverToken = nil
        }
        itemStatusObserver?.cancel()
        itemStatusObserver = nil
        itemAccessLogObserver?.cancel()
        itemAccessLogObserver = nil
        itemErrorLogObserver?.cancel()
        itemErrorLogObserver = nil
        itemStallObserver?.cancel()
        itemStallObserver = nil

        avPlayer?.pause()
        avPlayer?.replaceCurrentItem(with: nil)
        // Expire the previous FairPlay session before its recipient asset is
        // released, so AVFoundation records a normal (not abnormal) expiry.
        fairPlayKeySession?.expire()
        fairPlayKeySession = nil
        fairPlayKeyDelegate = nil

        state = .idle
        currentTime = 0.0
        timeOffset = 0.0
        duration = 0.0
        isLive = false
        isSeekable = false
        availableAudioTracks = []
        currentAudioTrack = nil
        videoSpecs = nil
        transcodeInfo = nil
        observedBitrate = nil
        commercialSegments = []
        hasStartedPlaybackSinceLoad = false
    }

    /// Seconds between the playhead and the end of the buffered range that
    /// contains it - `nil` while there's no current item (mirrors Android's
    /// `bufferedAheadSeconds()` and the web player's `getBufferedAheadSeconds`).
    /// `PlayerViewModel`'s auto-quality poll uses this as its proactive
    /// buffer-drain signal.
    public func bufferedAheadSeconds() -> Double? {
        guard let item = avPlayer?.currentItem else { return nil }
        let position = item.currentTime().seconds
        guard position.isFinite else { return nil }
        for value in item.loadedTimeRanges {
            let range = value.timeRangeValue
            let start = range.start.seconds
            let end = range.end.seconds
            guard start.isFinite, end.isFinite else { continue }
            if position >= start, position <= end {
                return max(0, end - position)
            }
        }
        return 0
    }

    #if os(iOS)
        /// Called once by `PlayerLayerView.makeUIView` after it constructs the
        /// `AVPlayerLayer`-bound `AVPictureInPictureController` for the current
        /// playback session's container view - `PlayerEngine` has no
        /// `AVPlayerLayer` of its own (only `AVPlayer`), so the controller must
        /// be built where the layer lives, but engine-wide PiP state belongs
        /// alongside every other `@Published` playback flag here, not buried in
        /// a UIKit view. Each new playback session's container view calls this
        /// again, overwriting the previous controller - safe because a
        /// `PlayerLayerContainerView` (and therefore any controller bound to
        /// it) is only ever deallocated once `closePlayer()` has run, which
        /// can't happen while PiP is active (see `HDHROpeniOSApp`'s scenePhase
        /// exception).
        public func attachPictureInPictureController(_ controller: AVPictureInPictureController) {
            controller.delegate = self
            controller.canStartPictureInPictureAutomaticallyFromInline = true
            pictureInPictureController = controller
            isPictureInPictureActive = controller.isPictureInPictureActive
        }

        public func togglePictureInPicture() {
            guard let controller = pictureInPictureController else { return }
            if controller.isPictureInPictureActive {
                controller.stopPictureInPicture()
            } else {
                controller.startPictureInPicture()
            }
        }
    #endif

    /// Creates an `AVContentKeySession` for FairPlay Streaming and attaches
    /// `asset` as a recipient *before* the player starts loading media (required
    /// by AVFoundation - adding a recipient after key loading starts throws).
    private func setupFairPlay(for asset: AVURLAsset, config: DrmPlaybackConfig) {
        let delegate = FairPlayContentKeyDelegate(config: config) { [weak self] message in
            self?.state = .failed(message)
        }
        let keySession = AVContentKeySession(keySystem: .fairPlayStreaming)
        keySession.setDelegate(delegate, queue: DispatchQueue.global())
        keySession.addContentKeyRecipient(asset)
        fairPlayKeyDelegate = delegate
        fairPlayKeySession = keySession
        Log.player.info("Attached FairPlay content key session")
    }

    private func setupTimeObserver() {
        let interval = CMTime(seconds: 0.5, preferredTimescale: 600)
        timeObserverToken = avPlayer?.addPeriodicTimeObserver(forInterval: interval, queue: .main) { [weak self] time in
            guard let self else { return }
            let secs = time.seconds
            if secs.isFinite, !secs.isNaN {
                Task { @MainActor in
                    self.currentTime = self.timeOffset + secs
                }
            }
        }
    }

    private func setupItemObservers(for item: AVPlayerItem) {
        itemStatusObserver = item.publisher(for: \.status)
            .receive(on: DispatchQueue.main)
            .sink { [weak self] status in
                guard let self else { return }
                switch status {
                case .readyToPlay:
                    state = .playing
                    hasStartedPlaybackSinceLoad = true
                    if let dur = avPlayer?.currentItem?.duration.seconds, dur.isFinite, !dur.isNaN, dur > 0 {
                        let total = timeOffset + dur
                        if duration == 0 || total > duration {
                            duration = total
                        }
                    }
                case .failed:
                    let msg = item.error?.localizedDescription ?? "Playback failed."
                    state = .failed(msg)
                    Log.player.error("Player Item Failed: \(msg)")
                case .unknown:
                    break
                @unknown default:
                    break
                }
            }

        itemAccessLogObserver = NotificationCenter.default
            .publisher(for: AVPlayerItem.newAccessLogEntryNotification, object: item)
            .receive(on: DispatchQueue.main)
            .sink { [weak self] _ in
                guard let event = item.accessLog()?.events.last else { return }
                Log.player.debug("""
                Access log: uri=\(event.uri ?? "nil", privacy: .public) \
                indicatedBitrate=\(event.indicatedBitrate) \
                observedBitrate=\(event.observedBitrate) \
                bytesTransferred=\(event.numberOfBytesTransferred) \
                serverAddressChanges=\(event.numberOfServerAddressChanges) \
                transferDuration=\(event.transferDuration)
                """)
                if event.observedBitrate > 0 {
                    self?.observedBitrate = event.observedBitrate
                }
            }

        itemErrorLogObserver = NotificationCenter.default
            .publisher(for: AVPlayerItem.newErrorLogEntryNotification, object: item)
            .receive(on: DispatchQueue.main)
            .sink { _ in
                guard let event = item.errorLog()?.events.last else { return }
                Log.player.error("""
                Error log: uri=\(event.uri ?? "nil", privacy: .public) \
                statusCode=\(event.errorStatusCode) \
                domain=\(event.errorDomain, privacy: .public) \
                comment=\(event.errorComment ?? "nil", privacy: .public)
                """)
            }

        itemStallObserver = NotificationCenter.default
            .publisher(for: AVPlayerItem.playbackStalledNotification, object: item)
            .receive(on: DispatchQueue.main)
            .sink { [weak self] _ in
                Log.player.warning("Playback stalled")
                guard let self, hasStartedPlaybackSinceLoad else { return }
                stallPulse = Date()
            }
    }
}

#if os(iOS)
    extension PlayerEngine: AVPictureInPictureControllerDelegate {
        public func pictureInPictureControllerDidStartPictureInPicture(_: AVPictureInPictureController) {
            isPictureInPictureActive = true
        }

        public func pictureInPictureControllerDidStopPictureInPicture(_: AVPictureInPictureController) {
            isPictureInPictureActive = false
        }

        public func pictureInPictureController(
            _: AVPictureInPictureController,
            failedToStartPictureInPictureWithError error: Error
        ) {
            Log.player.error("PiP failed to start: \(error.localizedDescription, privacy: .public)")
            isPictureInPictureActive = false
        }

        /// `iOSPlayerView`'s visibility is driven entirely by
        /// `PlayerViewModel.activeChannel`/`activeRecording` (see `RootiOSView`),
        /// not a `.sheet`/`.fullScreenCover` presentation - and that state is
        /// guaranteed to still be set here, since the scenePhase background
        /// exception in `HDHROpeniOSApp` keeps `closePlayer()` from running while
        /// PiP is active. The player UI is therefore already showing by the time
        /// this fires; there is nothing to re-present.
        public func pictureInPictureController(
            _: AVPictureInPictureController,
            restoreUserInterfaceForPictureInPictureStop completionHandler: @escaping (Bool) -> Void
        ) {
            completionHandler(true)
        }
    }
#endif
