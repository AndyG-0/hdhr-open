import HDHROpenKit
import SwiftUI

/// Mirrors the web client's rules-management list and Android's
/// RecordingRulesDialog.kt badge set.
public struct iOSRecordingRulesSheet: View {
    @EnvironmentObject private var recordingsViewModel: RecordingsViewModel
    @Environment(\.dismiss) private var dismiss

    @State private var showKeywordRuleSheet = false

    public init() {}

    private func badges(for rule: HDHomeRunRecordingRule) -> [String] {
        var badges: [String] = []
        if let keyword = rule.keywordQuery, !keyword.isEmpty {
            badges.append("Keyword: \(keyword)")
        }
        if rule.titleMatchMode == "contains" {
            badges.append("Contains match")
        }
        if rule.recentOnly == 1 {
            badges.append("New only")
        }
        if let keep = rule.maxEpisodesToKeep {
            badges.append("Keep last \(keep)")
        }
        if let start = rule.startPadding, start != 0 {
            badges.append("Start +\(start / 60)m")
        }
        if let end = rule.endPadding, end != 0 {
            badges.append("End +\(end / 60)m")
        }
        if let provider = rule.provider {
            badges.append(provider)
        }
        return badges
    }

    private func deleteRules(at offsets: IndexSet) {
        let rules = recordingsViewModel.recordingRules
        let idsToDelete = offsets.map { rules[$0].recordingRuleId }
        Task {
            for id in idsToDelete {
                try? await recordingsViewModel.deleteRule(ruleId: id)
            }
            await recordingsViewModel.loadRules()
        }
    }

    public var body: some View {
        NavigationStack {
            List {
                if recordingsViewModel.recordingRules.isEmpty {
                    Text("No scheduled rules.")
                        .foregroundColor(.secondary)
                } else {
                    ForEach(recordingsViewModel.recordingRules) { rule in
                        VStack(alignment: .leading, spacing: 4) {
                            Text(rule.displayTitle ?? rule.title)
                                .font(.headline)

                            HStack(spacing: 4) {
                                Text(rule.kindLabel)
                                if let channel = rule.channelOnly {
                                    Text("• Ch \(channel)")
                                }
                            }
                            .font(.caption)
                            .foregroundColor(.secondary)

                            let ruleBadges = badges(for: rule)
                            if !ruleBadges.isEmpty {
                                ScrollView(.horizontal, showsIndicators: false) {
                                    HStack(spacing: 4) {
                                        ForEach(ruleBadges, id: \.self) { badge in
                                            Text(badge)
                                                .font(.caption2)
                                                .padding(.horizontal, 6)
                                                .padding(.vertical, 2)
                                                .background(Color.secondary.opacity(0.15))
                                                .cornerRadius(4)
                                        }
                                    }
                                }
                            }
                        }
                        .padding(.vertical, 2)
                    }
                    .onDelete(perform: deleteRules)
                }

                if !recordingsViewModel.scheduledAirings.isEmpty {
                    Section("Upcoming airings (\(recordingsViewModel.scheduledAirings.count))") {
                        ForEach(recordingsViewModel.scheduledAirings) { airing in
                            iOSUpcomingAiringRow(airing: airing)
                        }
                    }
                }
            }
            .navigationTitle("Scheduled Rules")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Button("Done") { dismiss() }
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Button {
                        showKeywordRuleSheet = true
                    } label: {
                        Label("Add Keyword Rule", systemImage: "plus")
                    }
                }
            }
            .task {
                if recordingsViewModel.recordingRules.isEmpty {
                    await recordingsViewModel.loadRules()
                }
            }
            .task(id: recordingsViewModel.recordingRules) {
                await recordingsViewModel.refreshScheduledAirings()
            }
            .sheet(isPresented: $showKeywordRuleSheet) {
                iOSKeywordRuleSheet(onCreated: {})
            }
        }
    }
}

private struct iOSUpcomingAiringRow: View {
    let airing: ScheduledAiring

    @EnvironmentObject private var recordingsViewModel: RecordingsViewModel

    @State private var isSaving = false
    @State private var error: String?

    private func toggle() {
        isSaving = true
        error = nil
        Task {
            do {
                try await recordingsViewModel.setAiringCancelled(id: airing.id, cancelled: !airing.isSkipped)
            } catch {
                self.error = error.localizedDescription
            }
            isSaving = false
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(airing.title)
                .font(.headline)
                .strikethrough(airing.isSkipped)

            if let episode = airing.episodeDescription {
                Text(episode)
                    .font(.caption)
                    .foregroundColor(.secondary)
            }

            Text(airing.formattedStart)
                .font(.caption)
                .foregroundColor(.secondary)

            if let ruleLabel = airing.ruleLabel {
                Text(ruleLabel)
                    .font(.caption)
                    .foregroundColor(.secondary)
            }

            if airing.isSkipped {
                Text("This airing won't be recorded. The rule still records the others.")
                    .font(.caption)
                    .foregroundColor(.secondary)
            }

            if let error {
                Text(error)
                    .font(.caption)
                    .foregroundColor(.red)
            }

            if airing.isInProgress {
                Text("Recording")
                    .font(.caption.bold())
                    .foregroundColor(.red)
            } else {
                Button(airing.isSkipped ? "Record after all" : "Skip this airing", action: toggle)
                    .font(.subheadline)
                    .buttonStyle(.borderless)
                    .disabled(isSaving)
            }
        }
        .padding(.vertical, 2)
    }
}
