import HDHROpenKit
import SwiftUI

public struct iOSRecordingDetailSheet: View {
    let recording: HDHomeRunRecording

    @EnvironmentObject private var recordingsViewModel: RecordingsViewModel
    @EnvironmentObject private var playerViewModel: PlayerViewModel
    @Environment(\.dismiss) private var dismiss

    @State private var isSavingProtection = false
    @State private var protectionError: String?
    @State private var recordingToDelete: HDHomeRunRecording?

    public init(recording: HDHomeRunRecording) {
        self.recording = recording
    }

    /// `recording` is as it was when the sheet opened.
    private var isProtected: Bool {
        let current = recordingsViewModel.recordings.first { $0.id == recording.id } ?? recording
        return current.isProtected == true
    }

    private func toggleProtection() {
        isSavingProtection = true
        protectionError = nil
        Task {
            do {
                try await recordingsViewModel.setRecordingProtected(recording, isProtected: !isProtected)
            } catch {
                protectionError = error.localizedDescription
            }
            isSavingProtection = false
        }
    }

    private var protectionControls: some View {
        VStack(alignment: .leading, spacing: 6) {
            Button(action: toggleProtection) {
                Label(isProtected ? "Unprotect" : "Protect", systemImage: isProtected ? "lock.open" : "lock")
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 12)
            }
            .buttonStyle(.bordered)
            .disabled(isSavingProtection)

            Text("Protected recordings are never deleted automatically. You can still delete them yourself.")
                .font(.caption)
                .foregroundColor(.secondary)

            if let protectionError {
                Text(protectionError)
                    .font(.caption)
                    .foregroundColor(.red)
            }
        }
    }

    public var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    if let img = recording.imageUrl, let url = URL(string: img) {
                        AsyncImage(url: url) { image in
                            image.resizable().aspectRatio(16 / 9, contentMode: .fill)
                        } placeholder: {
                            Color.gray.opacity(0.2)
                        }
                        .frame(maxWidth: .infinity, maxHeight: 220)
                        .cornerRadius(12)
                        .clipped()
                    }

                    VStack(alignment: .leading, spacing: 4) {
                        Text(recording.title)
                            .font(.title2.bold())

                        if let ep = recording.episodeTitle {
                            Text(ep)
                                .font(.headline)
                                .foregroundColor(.secondary)
                        }

                        if let airDate = recording.airDateLabel() {
                            Text(airDate)
                                .font(.caption)
                                .foregroundColor(.secondary)
                        }

                        if let ruleLabel = recording.ruleLabel {
                            Text(ruleLabel)
                                .font(.caption)
                                .foregroundColor(.secondary)
                        }

                        HStack(spacing: 12) {
                            if let des = recording.episodeDesignation {
                                Text(des)
                                    .font(.subheadline.bold())
                                    .foregroundColor(.blue)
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

                    if let syn = recording.synopsis, !syn.isEmpty {
                        Text(syn)
                            .font(.body)
                    }

                    Divider().padding(.vertical, 8)

                    VStack(spacing: 12) {
                        Button(action: {
                            dismiss()
                            Task { await playerViewModel.playRecording(recording) }
                        }) {
                            Label(recording.isInProgress ? "Watch In-Progress" : "Play Recording", systemImage: "play.fill")
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 12)
                        }
                        .buttonStyle(.borderedProminent)

                        if recording.canProtect {
                            protectionControls
                        }

                        if !recording.isHDHomeRunNative {
                            Button(role: .destructive, action: {
                                recordingToDelete = recording
                            }) {
                                Label("Delete Recording", systemImage: "trash")
                                    .frame(maxWidth: .infinity)
                                    .padding(.vertical, 12)
                            }
                            .buttonStyle(.bordered)
                        }
                    }
                }
                .padding(20)
            }
            .deleteRecordingConfirmation(for: $recordingToDelete) { recording in
                dismiss()
                Task { try? await recordingsViewModel.deleteRecording(recording) }
            }
            .navigationTitle("Recording Info")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button("Done") { dismiss() }
                }
            }
        }
    }
}
