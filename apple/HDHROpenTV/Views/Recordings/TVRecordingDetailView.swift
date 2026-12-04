import HDHROpenKit
import SwiftUI

public struct TVRecordingDetailView: View {
    let recording: HDHomeRunRecording
    let onPlay: () -> Void
    let onDelete: () -> Void
    let onDismiss: () -> Void
    let onSetProtected: ((Bool) async throws -> Void)?

    @Namespace private var focusNamespace
    @State private var isSavingProtection = false
    @State private var protectionError: String?
    @State private var recordingToDelete: HDHomeRunRecording?

    public init(
        recording: HDHomeRunRecording,
        onPlay: @escaping () -> Void,
        onDelete: @escaping () -> Void,
        onDismiss: @escaping () -> Void,
        onSetProtected: ((Bool) async throws -> Void)? = nil
    ) {
        self.recording = recording
        self.onPlay = onPlay
        self.onDelete = onDelete
        self.onDismiss = onDismiss
        self.onSetProtected = onSetProtected
    }

    private func toggleProtection() {
        guard let onSetProtected else { return }
        let protect = recording.isProtected != true
        isSavingProtection = true
        protectionError = nil
        Task {
            do {
                try await onSetProtected(protect)
            } catch {
                protectionError = error.localizedDescription
            }
            isSavingProtection = false
        }
    }

    public var body: some View {
        ZStack {
            Color.black.opacity(0.85).ignoresSafeArea()

            VStack(alignment: .leading, spacing: 24) {
                HStack(alignment: .top, spacing: 32) {
                    if let img = recording.imageUrl, let url = URL(string: img) {
                        AsyncImage(url: url) { image in
                            image.resizable().aspectRatio(contentMode: .fill)
                        } placeholder: {
                            Theme.appSurfaceVariant
                        }
                        .frame(width: 360, height: 200)
                        .cornerRadius(12)
                    }

                    VStack(alignment: .leading, spacing: 8) {
                        Text(recording.title)
                            .font(.system(size: 38, weight: .bold))
                            .foregroundColor(Theme.textPrimary)

                        if let ep = recording.episodeTitle, !ep.isEmpty {
                            Text(ep)
                                .font(.title2)
                                .foregroundColor(Theme.textSecondary)
                        }

                        if let airDate = recording.airDateLabel() {
                            Text(airDate)
                                .font(.headline)
                                .foregroundColor(.secondary)
                        }

                        if let ruleLabel = recording.ruleLabel {
                            Text(ruleLabel)
                                .font(.headline)
                                .foregroundColor(.secondary)
                        }

                        HStack(spacing: 16) {
                            if let des = recording.episodeDesignation {
                                Text(des)
                                    .font(.headline)
                                    .foregroundColor(.blue)
                            }
                            if let ch = recording.channelName {
                                Text(ch)
                                    .font(.headline)
                                    .foregroundColor(.secondary)
                            }
                            if !recording.formattedDuration.isEmpty {
                                Text(recording.formattedDuration)
                                    .font(.subheadline)
                                    .foregroundColor(.secondary)
                            }
                            if !recording.formattedFileSize.isEmpty {
                                Text(recording.formattedFileSize)
                                    .font(.subheadline)
                                    .foregroundColor(.secondary)
                            }
                            Text(recording.isHDHomeRunNative ? "HDHomeRun DVR" : "Built-in")
                                .font(.subheadline)
                                .foregroundColor(.secondary)
                        }
                    }
                }

                if let syn = recording.synopsis, !syn.isEmpty {
                    Text(syn)
                        .font(.body)
                        .foregroundColor(Theme.textPrimary)
                        .lineLimit(4)
                }

                Spacer()

                if recording.canProtect {
                    Text(protectionError ?? "Protected recordings are never deleted automatically. You can still delete them yourself.")
                        .font(.caption)
                        .foregroundColor(protectionError == nil ? .secondary : .red)
                }

                HStack(spacing: 24) {
                    Button(action: onPlay) {
                        Label(recording.isInProgress ? "Watch In-Progress" : "Play Recording", systemImage: "play.fill")
                            .padding(.horizontal, 24)
                            .padding(.vertical, 12)
                    }
                    .prefersDefaultFocus(true, in: focusNamespace)

                    if recording.canProtect {
                        let isProtected = recording.isProtected == true
                        Button(action: toggleProtection) {
                            Label(isProtected ? "Unprotect" : "Protect", systemImage: isProtected ? "lock.open" : "lock")
                                .padding(.horizontal, 20)
                                .padding(.vertical, 12)
                        }
                        .disabled(isSavingProtection)
                    }

                    if !recording.isInProgress, !recording.isHDHomeRunNative {
                        Button(role: .destructive, action: { recordingToDelete = recording }) {
                            Label("Delete Recording", systemImage: "trash")
                                .padding(.horizontal, 20)
                                .padding(.vertical, 12)
                        }
                    }

                    Spacer()

                    Button("Close", action: onDismiss)
                        .padding(.horizontal, 20)
                        .padding(.vertical, 12)
                }
            }
            .padding(48)
            .frame(maxWidth: 1100, maxHeight: 560)
            .background(Theme.appSurface)
            .cornerRadius(24)
        }
        .focusScope(focusNamespace)
        .deleteRecordingConfirmation(for: $recordingToDelete) { _ in onDelete() }
    }
}
