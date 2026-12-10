import HDHROpenKit
import SwiftUI

/// Mirrors the web client's HDHomeRunRecordingOptionsDialog.svelte: keyword
/// query or "contains" title matching forces the rule onto the builtin DVR
/// server (enforced again server-side by dvr.py), and per-episode retention
/// is meaningless (and hidden) once the rule targets the official HDHomeRun
/// RECORD engine, which manages its own retention.
public struct iOSRecordingOptionsSheet: View {
    let channel: HDHomeRunChannel
    let airing: HDHomeRunGuideEntry
    let canRecordSeries: Bool
    let existingRule: HDHomeRunRecordingRule?
    let team: String?
    let onConfirm: (Bool, RecordingRuleOptions) -> Void
    let onCancelRule: (() -> Void)?

    @EnvironmentObject private var guideViewModel: GuideViewModel
    @EnvironmentObject private var recordingsViewModel: RecordingsViewModel
    @Environment(\.dismiss) private var dismiss

    @State private var server = "default"
    @State private var titleMatchMode = "exact"
    @State private var keywordQuery = ""
    @State private var channelMode = "current"
    @State private var customChannels: Set<String>
    @State private var startPaddingMinutes = 0
    @State private var endPaddingMinutes = 0
    @State private var recentOnly = false
    @State private var retentionMode = "unlimited"
    @State private var retentionCount = "3"

    public init(
        channel: HDHomeRunChannel,
        airing: HDHomeRunGuideEntry,
        canRecordSeries: Bool,
        existingRule: HDHomeRunRecordingRule?,
        team: String? = nil,
        onConfirm: @escaping (Bool, RecordingRuleOptions) -> Void,
        onCancelRule: (() -> Void)?
    ) {
        self.channel = channel
        self.airing = airing
        self.canRecordSeries = canRecordSeries
        self.existingRule = existingRule
        self.team = team
        self.onConfirm = onConfirm
        self.onCancelRule = onCancelRule

        let initialServer: String = if let provider = existingRule?.provider {
            provider == "hdhomerun" ? "hdhomerun" : (provider == "builtin" ? "builtin" : "default")
        } else {
            "default"
        }
        _server = State(initialValue: initialServer)
        _titleMatchMode = State(initialValue: existingRule?.titleMatchMode ?? "exact")
        _keywordQuery = State(initialValue: existingRule?.keywordQuery ?? team ?? "")

        let initialChannelMode: String
        let initialCustomChannels: Set<String>
        if let chOnly = existingRule?.channelOnly {
            if chOnly.contains("|") {
                initialChannelMode = "custom"
                initialCustomChannels = Set(chOnly.split(separator: "|").map(String.init).filter { !$0.isEmpty })
            } else if chOnly == channel.channelNumber {
                initialChannelMode = "current"
                initialCustomChannels = [channel.channelNumber]
            } else {
                initialChannelMode = "custom"
                initialCustomChannels = [chOnly]
            }
        } else if existingRule != nil {
            initialChannelMode = "any"
            initialCustomChannels = [channel.channelNumber]
        } else {
            initialChannelMode = team != nil ? "any" : "current"
            initialCustomChannels = [channel.channelNumber]
        }
        _channelMode = State(initialValue: initialChannelMode)
        _customChannels = State(initialValue: initialCustomChannels)

        _startPaddingMinutes = State(initialValue: (existingRule?.startPadding ?? 0) / 60)
        _endPaddingMinutes = State(initialValue: (existingRule?.endPadding ?? 0) / 60)
        _recentOnly = State(initialValue: (existingRule?.recentOnly ?? 0) != 0)

        if let maxKeep = existingRule?.maxEpisodesToKeep, maxKeep > 0 {
            _retentionMode = State(initialValue: "limited")
            _retentionCount = State(initialValue: String(maxKeep))
        } else {
            _retentionMode = State(initialValue: "unlimited")
            _retentionCount = State(initialValue: "3")
        }
    }

    private var officialDvrActive: Bool {
        recordingsViewModel.dvrInfo?.isBuiltin == false
    }

    /// A movie that already has a series rule can still be edited as one.
    private var showSeriesFields: Bool {
        airing.isMovie != true || existingRule?.isSeriesRule == true
    }

    private func addKeyword(_ term: String) {
        let trimmed = keywordQuery.trimmingCharacters(in: .whitespaces)
        keywordQuery = trimmed.isEmpty ? term : "\(trimmed), \(term)"
    }

    private func hasKeyword(_ term: String) -> Bool {
        keywordQuery.lowercased().contains(term.lowercased())
    }

    /// The teams of a game, else the episode title.
    private var keywordSuggestions: [String] {
        let suggestions = airing.isGame ? airing.matchupTeams ?? [] : [airing.episodeTitle ?? ""]
        return suggestions.filter { !$0.isEmpty && !hasKeyword($0) }
    }

    private var isKeywordActive: Bool {
        !keywordQuery.trimmingCharacters(in: .whitespaces).isEmpty || titleMatchMode == "contains"
    }

    private var isOfficialDvrTarget: Bool {
        !isKeywordActive && (server == "hdhomerun" || (server == "default" && officialDvrActive))
    }

    private func effectiveChannel() -> String? {
        switch channelMode {
        case "any":
            return nil
        case "custom":
            let filtered = customChannels.filter { !$0.isEmpty }
            return filtered.isEmpty ? nil : filtered.sorted().joined(separator: "|")
        default:
            return channel.channelNumber
        }
    }

    private func buildOptions() -> RecordingRuleOptions {
        let trimmedKeyword = keywordQuery.trimmingCharacters(in: .whitespaces)
        let hasKeywords = !trimmedKeyword.isEmpty
        let hasContains = titleMatchMode == "contains"
        let serverToUse: String? = (hasKeywords || hasContains) ? "builtin" : (server != "default" ? server : nil)
        return RecordingRuleOptions(
            title: airing.title,
            titleMatchMode: hasContains ? "contains" : "exact",
            keywordQuery: hasKeywords ? trimmedKeyword : nil,
            channel: effectiveChannel(),
            startPadding: startPaddingMinutes != 0 ? startPaddingMinutes * 60 : nil,
            endPadding: endPaddingMinutes != 0 ? endPaddingMinutes * 60 : nil,
            recentOnly: recentOnly ? true : nil,
            maxEpisodesToKeep: (!isOfficialDvrTarget && retentionMode == "limited")
                ? Int(retentionCount).flatMap { $0 > 0 ? $0 : nil }
                : nil,
            server: serverToUse
        )
    }

    public var body: some View {
        NavigationStack {
            Form {
                Section {
                    Text(airing.title).font(.headline)
                }

                Section(header: Text("DVR Server")) {
                    Picker("Server", selection: $server) {
                        Text("Default").tag("default")
                        Text("Built-in DVR").tag("builtin")
                        Text("HDHomeRun RECORD").tag("hdhomerun")
                    }
                }

                if showSeriesFields {
                    Section(header: Text("Title Match")) {
                        Picker("Match", selection: $titleMatchMode) {
                            Text("Exact title").tag("exact")
                            Text("Title contains").tag("contains")
                        }
                        .pickerStyle(.segmented)
                    }

                    Section {
                        TextField("Keywords (optional)", text: $keywordQuery)
                        ForEach(keywordSuggestions, id: \.self) { term in
                            Button("+ Use \"\(term)\" as keyword") {
                                addKeyword(term)
                                if airing.isGame {
                                    channelMode = "any"
                                }
                            }
                        }
                    } footer: {
                        if isKeywordActive {
                            Text("Keyword and contains-match rules always record via the built-in DVR.")
                        }
                    }
                }

                Section(header: Text("Channel")) {
                    Picker("Channel", selection: $channelMode) {
                        Text("Channel \(channel.channelNumber)").tag("current")
                        Text("Any channel").tag("any")
                        if !guideViewModel.channels.isEmpty {
                            Text("Select channels…").tag("custom")
                        }
                    }
                    .pickerStyle(.segmented)
                }

                if channelMode == "custom", !guideViewModel.channels.isEmpty {
                    Section(header: Text("Channels")) {
                        ForEach(guideViewModel.channels) { ch in
                            Button {
                                if customChannels.contains(ch.channelNumber) {
                                    customChannels.remove(ch.channelNumber)
                                } else {
                                    customChannels.insert(ch.channelNumber)
                                }
                            } label: {
                                HStack {
                                    Text("\(ch.channelNumber) \(ch.name)")
                                        .foregroundColor(.primary)
                                    Spacer()
                                    if customChannels.contains(ch.channelNumber) {
                                        Image(systemName: "checkmark")
                                            .foregroundColor(.blue)
                                    }
                                }
                            }
                        }
                    }
                }

                Section(
                    header: Text("Padding"),
                    footer: (existingRule == nil ? recordingsViewModel.paddingDefaults?.newRuleHint : nil).map { Text($0) }
                ) {
                    Stepper("Start: \(startPaddingMinutes) min", value: $startPaddingMinutes, in: 0...60)
                    Stepper("End: \(endPaddingMinutes) min", value: $endPaddingMinutes, in: 0...60)
                }
                .task { await recordingsViewModel.loadPaddingDefaults() }

                if showSeriesFields {
                    Section {
                        Toggle("New episodes only", isOn: $recentOnly)
                    }

                    Section(footer: isOfficialDvrTarget ? Text("Retention is managed by the official HDHomeRun DVR.") : nil) {
                        if !isOfficialDvrTarget {
                            Picker("Keep episodes", selection: $retentionMode) {
                                Text("Unlimited").tag("unlimited")
                                Text("Keep last N").tag("limited")
                            }
                            .pickerStyle(.segmented)
                            if retentionMode == "limited" {
                                TextField("Episodes to keep", text: $retentionCount)
                                    .keyboardType(.numberPad)
                            }
                        }
                    }
                }

                Section {
                    if let rule = existingRule {
                        Button {
                            onConfirm(rule.isSeriesRule, buildOptions())
                            dismiss()
                        } label: {
                            Text(rule.isSeriesRule ? "Update Series Recording" : "Update Episode Recording")
                                .frame(maxWidth: .infinity)
                        }
                        if let onCancelRule {
                            Button(role: .destructive) {
                                onCancelRule()
                                dismiss()
                            } label: {
                                Text("Cancel Recording").frame(maxWidth: .infinity)
                            }
                            .id(rule.recordingRuleId)
                        }
                    } else {
                        if team == nil {
                            Button {
                                onConfirm(false, buildOptions())
                                dismiss()
                            } label: {
                                Text(airing.recordOneLabel).frame(maxWidth: .infinity)
                            }
                        }
                        if canRecordSeries {
                            Button {
                                onConfirm(true, buildOptions())
                                dismiss()
                            } label: {
                                Text(isKeywordActive ? airing.recordKeywordSeriesLabel : airing.recordSeriesLabel)
                                    .frame(maxWidth: .infinity)
                            }
                        }
                    }
                }
            }
            .navigationTitle("Recording Options")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Button("Cancel") { dismiss() }
                }
            }
        }
    }
}
