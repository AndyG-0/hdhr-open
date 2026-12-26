import HDHROpenKit
import SwiftUI

public struct iOSPlayerView: View {
    @EnvironmentObject private var playerViewModel: PlayerViewModel
    @EnvironmentObject private var guideViewModel: GuideViewModel
    @EnvironmentObject private var recordingsViewModel: RecordingsViewModel
    @EnvironmentObject private var multiPlayerViewModel: MultiPlayerViewModel
    @EnvironmentObject private var playbackPreferences: PlaybackPreferences
    @Environment(\.horizontalSizeClass) private var horizontalSizeClass
    @Environment(\.dismiss) private var dismiss

    private let isRegularSizeClassOverride: Bool?

    private var isRegularSizeClass: Bool {
        if let override = isRegularSizeClassOverride {
            return override
        }
        return horizontalSizeClass == .regular ||
            (horizontalSizeClass == nil && (UIDevice.current.userInterfaceIdiom == .pad || UIDevice.current.userInterfaceIdiom == .mac))
    }

    @State private var showControls = true
    @State private var controlsTimer: Task<Void, Never>?
    @State private var showPlaybackInfo = false
    @State private var optionsRequest: RecordingOptionsRequest?
    @State private var loadingQuip: String = LoadingQuips.random()
    @State private var showAutoSkipPill = false

    public init(isRegularSizeClassOverride: Bool? = nil) {
        self.isRegularSizeClassOverride = isRegularSizeClassOverride
    }

    public var body: some View {
        ZStack {
            Color.black.ignoresSafeArea()

            // Video Player
            if let avPlayer = playerViewModel.playerEngine.avPlayer {
                PlayerLayerView(player: avPlayer, pictureInPictureEngine: playerViewModel.playerEngine)
                    .ignoresSafeArea()
            }

            // Captions
            if let caption = playerViewModel.captionController.activeCueText {
                VStack {
                    Spacer()
                    Text(caption)
                        .font(.body.bold())
                        .foregroundColor(.yellow)
                        .multilineTextAlignment(.center)
                        .padding(.horizontal, 16)
                        .padding(.vertical, 6)
                        .background(Color.black.opacity(0.75))
                        .cornerRadius(6)
                        .padding(.bottom, showControls ? 140 : 40)
                }
            }

            // Status / Error Overlay
            if case let .failed(message) = playerViewModel.playerEngine.state {
                VStack(spacing: 16) {
                    Image(systemName: "exclamationmark.triangle.fill")
                        .font(.system(size: 48))
                        .foregroundColor(.yellow)
                    Text("Playback Error")
                        .font(.title3.bold())
                        .foregroundColor(.white)
                    Text(message)
                        .font(.callout)
                        .foregroundColor(.secondary)
                        .multilineTextAlignment(.center)
                    Button(action: {
                        playerViewModel.closePlayer()
                        dismiss()
                    }) {
                        Text("Close")
                            .font(.callout.bold())
                            .padding(.horizontal, 20)
                            .padding(.vertical, 8)
                            .background(Color.white.opacity(0.2))
                            .cornerRadius(8)
                            .foregroundColor(.white)
                    }
                }
                .padding(32)
                .background(Color.black.opacity(0.85))
                .cornerRadius(16)
                .padding(.horizontal, 32)
            } else if playerViewModel.playerEngine.state == .loading || playerViewModel.playerEngine.state == .buffering {
                VStack(spacing: 16) {
                    ProgressView()
                        .scaleEffect(1.5)
                        .tint(.white)
                    Text(loadingQuip)
                        .font(.subheadline)
                        .foregroundColor(.white.opacity(0.9))
                        .multilineTextAlignment(.center)
                        .padding(.horizontal, 32)
                        .id(loadingQuip)
                }
                .padding(24)
            }

            // Controls Overlay
            if showControls {
                VStack {
                    // Top Navigation Bar
                    HStack(alignment: .top) {
                        Button(action: {
                            playerViewModel.closePlayer()
                            dismiss()
                        }) {
                            Image(systemName: "chevron.backward.circle.fill")
                                .font(.title)
                                .foregroundColor(.white)
                        }
                        .frame(minWidth: 44, minHeight: 44)
                        .accessibilityLabel("Close player")

                        VStack(alignment: .leading, spacing: 2) {
                            Text(playerViewModel.mediaTitle)
                                .font(.headline.bold())
                                .foregroundColor(.white)
                                .lineLimit(1)

                            if let sub = playerViewModel.mediaSubtitle {
                                Text(sub)
                                    .font(.caption)
                                    .foregroundColor(.white.opacity(0.8))
                                    .lineLimit(1)
                            }
                        }
                        .padding(.leading, 8)

                        Spacer()

                        // SyncPlay Watch Party Button
                        if !playerViewModel.sharePlayCoordinator.isSessionActive {
                            Button(action: {
                                playerViewModel.showSyncPlaySheet = true
                            }) {
                                ZStack(alignment: .topTrailing) {
                                    Image(systemName: "person.2.fill")
                                        .font(.title3)
                                        .foregroundColor(playerViewModel.syncPlayClient.room != nil ? .accentColor : .white)
                                    if playerViewModel.syncPlayClient.room != nil, !playerViewModel.syncPlayClient.participants.isEmpty {
                                        Text("\(playerViewModel.syncPlayClient.participants.count)")
                                            .font(.system(size: 9, weight: .bold))
                                            .foregroundColor(.white)
                                            .padding(.horizontal, 4)
                                            .padding(.vertical, 2)
                                            .background(Capsule().fill(Color.blue))
                                            .offset(x: 10, y: -8)
                                    }
                                }
                            }
                            .frame(minWidth: 44, minHeight: 44)
                            .accessibilityLabel(playerViewModel.syncPlayClient
                                .room != nil ? "SyncPlay watch party, \(playerViewModel.syncPlayClient.participants.count) participants" :
                                "Start SyncPlay watch party")
                            .padding(.trailing, 8)
                        }

                        // SharePlay Button
                        if !playerViewModel.syncPlayClient.isConnected, playerViewModel.currentSyncPlayContent() != nil {
                            Button(action: {
                                if playerViewModel.sharePlayCoordinator.isSessionActive {
                                    playerViewModel.leaveSharePlaySession()
                                } else {
                                    playerViewModel.showSharePlaySheet = true
                                }
                            }) {
                                ZStack(alignment: .topTrailing) {
                                    Image(systemName: "shareplay")
                                        .font(.title3)
                                        .foregroundColor(playerViewModel.sharePlayCoordinator.isSessionActive ? .accentColor : .white)
                                    if playerViewModel.sharePlayCoordinator.isSessionActive, playerViewModel.sharePlayCoordinator.participantCount > 0 {
                                        Text("\(playerViewModel.sharePlayCoordinator.participantCount)")
                                            .font(.system(size: 9, weight: .bold))
                                            .foregroundColor(.white)
                                            .padding(.horizontal, 4)
                                            .padding(.vertical, 2)
                                            .background(Capsule().fill(Color.blue))
                                            .offset(x: 10, y: -8)
                                    }
                                }
                            }
                            .frame(minWidth: 44, minHeight: 44)
                            .accessibilityLabel(playerViewModel.sharePlayCoordinator.isSessionActive ? "Leave SharePlay session" : "Start SharePlay session")
                            .padding(.trailing, 8)
                        }

                        // Multi-View Button (iPad / Mac regular size class)
                        if isRegularSizeClass, let channel = playerViewModel.activeChannel {
                            Button(action: {
                                let airing = playerViewModel.activeAiring
                                playerViewModel.closePlayer()
                                Task {
                                    try? await multiPlayerViewModel.addFeed(channel: channel, airing: airing)
                                }
                            }) {
                                Image(systemName: "square.grid.2x2")
                                    .font(.title3)
                                    .foregroundColor(.white)
                            }
                            .frame(minWidth: 44, minHeight: 44)
                            .accessibilityLabel("Add to multi-view")
                            .padding(.trailing, 8)
                        }

                        // Playback Info Button
                        Button(action: {
                            showPlaybackInfo = true
                        }) {
                            Image(systemName: "info.circle")
                                .font(.title3)
                                .foregroundColor(.white)
                        }
                        .frame(minWidth: 44, minHeight: 44)
                        .accessibilityLabel("Playback info")
                        .padding(.trailing, 8)

                        // Captions Button
                        Button(action: {
                            playerViewModel.captionController.isEnabled.toggle()
                        }) {
                            Image(systemName: playerViewModel.captionController.isEnabled ? "captions.bubble.fill" : "captions.bubble")
                                .font(.title3)
                                .foregroundColor(playerViewModel.captionController.isEnabled ? .yellow : .white)
                        }
                        .frame(minWidth: 44, minHeight: 44)
                        .accessibilityLabel(playerViewModel.captionController.isEnabled ? "Turn off captions" : "Turn on captions")

                        // Picture in Picture Button
                        if playerViewModel.playerEngine.isPictureInPictureSupported {
                            Button(action: {
                                playerViewModel.playerEngine.togglePictureInPicture()
                            }) {
                                Image(systemName: playerViewModel.playerEngine.isPictureInPictureActive ? "pip.exit" : "pip.enter")
                                    .font(.title3)
                                    .foregroundColor(.white)
                            }
                            .frame(minWidth: 44, minHeight: 44)
                            .accessibilityLabel(playerViewModel.playerEngine.isPictureInPictureActive ? "Exit Picture in Picture" : "Enter Picture in Picture")
                            .padding(.trailing, 8)
                        }

                        // AirPlay Route Picker
                        AirPlayRoutePickerView()
                            .frame(width: 24, height: 24)
                    }
                    .padding(.horizontal, 20)
                    .padding(.top, 16)

                    Spacer()

                    // Center Play / Skip Controls
                    HStack(spacing: 48) {
                        if playerViewModel.playerEngine.isSeekable {
                            Button(action: { playerViewModel.skipBackward(seconds: 10) }) {
                                Image(systemName: "gobackward.10")
                                    .font(.system(size: 32))
                                    .foregroundColor(.white)
                            }
                            .frame(minWidth: 44, minHeight: 44)
                            .accessibilityLabel("Skip back 10 seconds")
                        }

                        Button(action: { playerViewModel.togglePlayPause() }) {
                            Image(systemName: playerViewModel.isPlaying ? "pause.circle.fill" : "play.circle.fill")
                                .font(.system(size: 64))
                                .foregroundColor(.white)
                        }
                        .accessibilityLabel(playerViewModel.isPlaying ? "Pause" : "Play")

                        if playerViewModel.playerEngine.isSeekable {
                            Button(action: { playerViewModel.skipForward(seconds: 10) }) {
                                Image(systemName: "goforward.10")
                                    .font(.system(size: 32))
                                    .foregroundColor(.white)
                            }
                            .frame(minWidth: 44, minHeight: 44)
                            .accessibilityLabel("Skip forward 10 seconds")
                        }
                    }

                    Spacer()

                    // Bottom Timeline & Actions
                    VStack(spacing: 12) {
                        if playbackPreferences.autoSkipCommercialsEnabled {
                            if showAutoSkipPill {
                                Label("Commercial skipped", systemImage: "forward.fill")
                                    .font(.caption.bold())
                                    .foregroundColor(.black)
                                    .padding(.horizontal, 12)
                                    .padding(.vertical, 8)
                                    .background(Color.orange)
                                    .cornerRadius(8)
                            }
                        } else if let segment = playerViewModel.playerEngine.activeCommercialSegment {
                            Button(action: { playerViewModel.skipActiveCommercial() }) {
                                Label("Skip Commercial", systemImage: "forward.fill")
                                    .font(.caption.bold())
                                    .foregroundColor(.black)
                                    .padding(.horizontal, 12)
                                    .padding(.vertical, 8)
                                    .background(Color.orange)
                                    .cornerRadius(8)
                            }
                            .accessibilityLabel("Skip Commercial")
                            .id(segment.endSeconds)
                        }

                        iOSScrubBarView(
                            currentTime: playerViewModel.playerEngine.currentTime,
                            duration: playerViewModel.playerEngine.duration,
                            isLive: playerViewModel.playerEngine.isLive,
                            isSeekable: playerViewModel.playerEngine.isSeekable,
                            thumbnailCues: playerViewModel.thumbnailCues,
                            spriteURL: playerViewModel.thumbnailSpriteURL,
                            commercialSegments: playerViewModel.playerEngine.commercialSegments,
                            onScrubbingChanged: { isScrubbing in
                                if isScrubbing {
                                    controlsTimer?.cancel()
                                } else {
                                    resetTimer()
                                }
                            },
                            onSeek: { target in
                                playerViewModel.seek(to: target)
                            }
                        )

                        HStack {
                            if playerViewModel.isWatchSession {
                                let existingRule = guideViewModel.findRule(
                                    for: playerViewModel.activeChannel?.channelNumber,
                                    airing: playerViewModel.activeAiring
                                )
                                let airing = playerViewModel.activeAiring

                                Menu {
                                    if let rule = existingRule {
                                        Button(role: .destructive) {
                                            Task { try? await guideViewModel.cancelRule(ruleId: rule.recordingRuleId) }
                                        } label: {
                                            Label("Cancel Recording", systemImage: "record.circle")
                                        }
                                    } else {
                                        Button {
                                            Task { await playerViewModel.promoteToRecording() }
                                        } label: {
                                            Label(playerViewModel.isPromoted ? "Recording Saved" : "Save Current Recording", systemImage: "checkmark.circle")
                                        }
                                        .disabled(playerViewModel.isPromoting || playerViewModel.isPromoted)

                                        Button {
                                            Task {
                                                try? await guideViewModel.recordEpisode(
                                                    seriesId: playerViewModel.activeAiring?.seriesId,
                                                    channelNumber: playerViewModel.activeChannel?.channelNumber,
                                                    start: playerViewModel.activeAiring?.start
                                                )
                                            }
                                        } label: {
                                            Label(airing?.recordOneLabel ?? "Record Episode", systemImage: "record.circle")
                                        }

                                        if let airing, airing.canRecordSeries {
                                            ForEach(airing.matchupTeams ?? [], id: \.self) { team in
                                                Button {
                                                    optionsRequest = RecordingOptionsRequest(team: team)
                                                } label: {
                                                    Label("Record \(team)…", systemImage: "person.3")
                                                }
                                            }

                                            Button {
                                                Task {
                                                    try? await guideViewModel.recordSeries(
                                                        seriesId: playerViewModel.activeAiring?.seriesId ?? "",
                                                        channelNumber: playerViewModel.activeChannel?.channelNumber
                                                    )
                                                }
                                            } label: {
                                                Label(airing.recordSeriesLabel, systemImage: "recordingtape")
                                            }
                                        }

                                        Button {
                                            optionsRequest = RecordingOptionsRequest()
                                        } label: {
                                            Label("Recording Options…", systemImage: "slider.horizontal.3")
                                        }
                                    }
                                } label: {
                                    HStack(spacing: 6) {
                                        Image(systemName: (existingRule != nil || playerViewModel.isPromoted) ? "checkmark.circle.fill" : "record.circle")
                                            .foregroundColor((existingRule != nil || playerViewModel.isPromoted) ? .green : .red)
                                        Text(existingRule != nil ? "Recording Scheduled" : (playerViewModel.isPromoted ? "Recording Saved" : "Record"))
                                            .font(.caption.bold())
                                    }
                                    .padding(.horizontal, 12)
                                    .padding(.vertical, 6)
                                    .background(Color.white.opacity(0.2))
                                    .cornerRadius(8)
                                    .foregroundColor(.white)
                                }
                                .disabled(playerViewModel.isPromoting)
                            }

                            Spacer()

                            if !playerViewModel.playerEngine.availableAudioTracks.isEmpty {
                                Menu {
                                    ForEach(playerViewModel.playerEngine.availableAudioTracks) { track in
                                        let isSelected = playerViewModel.playerEngine.currentAudioTrack?.index == track.index
                                        Button {
                                            Task { await playerViewModel.selectAudioTrack(track) }
                                        } label: {
                                            if isSelected {
                                                Label(track.displayLabel, systemImage: "checkmark")
                                            } else {
                                                Text(track.displayLabel)
                                            }
                                        }
                                    }
                                } label: {
                                    Image(systemName: "waveform.circle")
                                        .font(.title3)
                                        .foregroundColor(.white)
                                }
                            }

                            if playerViewModel.canSwitchQuality {
                                Menu {
                                    ForEach(VideoQuality.allCases, id: \.self) { quality in
                                        let isSelected = playerViewModel.quality == quality
                                        Button {
                                            Task { await playerViewModel.selectQuality(quality) }
                                        } label: {
                                            if isSelected {
                                                Label(quality.label, systemImage: "checkmark")
                                            } else {
                                                Text(quality.label)
                                            }
                                        }
                                    }
                                } label: {
                                    Image(systemName: "slider.horizontal.below.rectangle")
                                        .font(.title3)
                                        .foregroundColor(.white)
                                }
                            }
                        }
                    }
                    .padding(.horizontal, 20)
                    .padding(.bottom, 24)
                    .onTapGesture {
                        resetTimer()
                    }
                }
                .background(
                    LinearGradient(
                        colors: [Color.black.opacity(0.7), Color.clear, Color.black.opacity(0.8)],
                        startPoint: .top,
                        endPoint: .bottom
                    )
                    .ignoresSafeArea()
                )
            }

            if showPlaybackInfo {
                iOSPlaybackInfoOverlay(playerViewModel: playerViewModel, onDismiss: { showPlaybackInfo = false })
            }
        }
        .task {
            if recordingsViewModel.dvrInfo == nil {
                await recordingsViewModel.loadDvrInfo()
            }
        }
        .task(id: playerViewModel.playerEngine.state) {
            if playerViewModel.playerEngine.state == .loading || playerViewModel.playerEngine.state == .buffering {
                loadingQuip = LoadingQuips.random(excluding: loadingQuip)
                while !Task.isCancelled {
                    try? await Task.sleep(nanoseconds: 2_800_000_000)
                    if !Task.isCancelled {
                        withAnimation(.easeInOut(duration: 0.35)) {
                            loadingQuip = LoadingQuips.random(excluding: loadingQuip)
                        }
                    }
                }
            }
        }
        .sheet(item: $optionsRequest) { request in
            if let channel = playerViewModel.activeChannel, let airing = playerViewModel.activeAiring {
                let existingRule = guideViewModel.findRule(for: channel.channelNumber, airing: airing)
                iOSRecordingOptionsSheet(
                    channel: channel,
                    airing: airing,
                    canRecordSeries: airing.canRecordSeries,
                    existingRule: existingRule,
                    team: request.team,
                    onConfirm: { recordSeries, options in
                        Task {
                            if recordSeries {
                                try? await guideViewModel.recordSeries(
                                    seriesId: airing.seriesId ?? "",
                                    channelNumber: channel.channelNumber,
                                    options: options
                                )
                            } else {
                                try? await guideViewModel.recordEpisode(
                                    seriesId: airing.seriesId,
                                    channelNumber: channel.channelNumber,
                                    start: airing.start,
                                    options: options
                                )
                            }
                            optionsRequest = nil
                        }
                    },
                    onCancelRule: existingRule.map { rule in
                        {
                            Task {
                                try? await guideViewModel.cancelRule(ruleId: rule.recordingRuleId)
                                optionsRequest = nil
                            }
                        }
                    }
                )
            }
        }
        .sheet(isPresented: $playerViewModel.showSyncPlaySheet) {
            iOSSyncPlaySheet()
                .environmentObject(playerViewModel)
        }
        .sheet(isPresented: $playerViewModel.showSharePlaySheet) {
            if let content = playerViewModel.currentSyncPlayContent() {
                SharePlayActivitySheet(
                    activity: WatchProgramActivity(content: content),
                    onDismiss: { playerViewModel.showSharePlaySheet = false }
                )
            }
        }
        .onChange(of: playerViewModel.playerEngine.state) { _, newState in
            // The auto-hide countdown must only run once there's actually
            // something playing to hide controls over. Starting it on
            // `onAppear` (as before) meant it was already ticking during
            // session negotiation + startup, which can take longer than the
            // 5s countdown - controls were auto-hidden before playback ever
            // began, leaving nothing but a black/loading screen with no way
            // to reopen them. Mirrors the same fix on TVPlayerView.
            if newState == .playing {
                resetTimer()
            } else {
                controlsTimer?.cancel()
            }
        }
        .onTapGesture {
            withAnimation {
                showControls.toggle()
                if showControls {
                    resetTimer()
                }
            }
        }
        .onChange(of: playerViewModel.autoSkipPulse) { _, newValue in
            guard newValue != nil else { return }
            showAutoSkipPill = true
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) {
                showAutoSkipPill = false
            }
        }
        .alert("Error", isPresented: Binding(
            get: { guideViewModel.error != nil },
            set: {
                if !$0 {
                    guideViewModel.dismissError()
                }
            }
        )) {
            Button("OK", role: .cancel) {}
        } message: {
            Text(guideViewModel.error ?? "")
        }
        .alert("Error", isPresented: Binding(
            get: { playerViewModel.error != nil },
            set: {
                if !$0 {
                    playerViewModel.dismissError()
                }
            }
        )) {
            Button("OK", role: .cancel) {}
        } message: {
            Text(playerViewModel.error ?? "")
        }
    }

    private func resetTimer() {
        controlsTimer?.cancel()
        controlsTimer = Task {
            try? await Task.sleep(nanoseconds: 5_000_000_000)
            if !Task.isCancelled {
                withAnimation { showControls = false }
            }
        }
    }
}
