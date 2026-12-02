import HDHROpenKit
import SwiftUI

public struct TVProgramDetailModal: View {
    let channel: HDHomeRunChannel
    let airing: HDHomeRunGuideEntry
    let existingRule: HDHomeRunRecordingRule?
    let isFavorite: Bool

    let onWatch: () -> Void
    let onRecordEpisode: () -> Void
    let onRecordSeries: () -> Void
    let onCancelRule: (String) -> Void
    let onToggleFavorite: () -> Void
    let onDismiss: () -> Void
    let onAddToMultiView: (() -> Void)?

    @EnvironmentObject private var guideViewModel: GuideViewModel
    @EnvironmentObject private var recordingsViewModel: RecordingsViewModel

    @Namespace private var focusNamespace
    @State private var optionsRequest: RecordingOptionsRequest?

    public init(
        channel: HDHomeRunChannel,
        airing: HDHomeRunGuideEntry,
        existingRule: HDHomeRunRecordingRule?,
        isFavorite: Bool,
        onWatch: @escaping () -> Void,
        onRecordEpisode: @escaping () -> Void,
        onRecordSeries: @escaping () -> Void,
        onCancelRule: @escaping (String) -> Void,
        onToggleFavorite: @escaping () -> Void,
        onDismiss: @escaping () -> Void,
        onAddToMultiView: (() -> Void)? = nil
    ) {
        self.channel = channel
        self.airing = airing
        self.existingRule = existingRule
        self.isFavorite = isFavorite
        self.onWatch = onWatch
        self.onRecordEpisode = onRecordEpisode
        self.onRecordSeries = onRecordSeries
        self.onCancelRule = onCancelRule
        self.onToggleFavorite = onToggleFavorite
        self.onDismiss = onDismiss
        self.onAddToMultiView = onAddToMultiView
    }

    public var body: some View {
        ZStack {
            Color.black.opacity(0.85).ignoresSafeArea()

            VStack(alignment: .leading, spacing: 20) {
                // Header
                HStack(alignment: .top) {
                    VStack(alignment: .leading, spacing: 6) {
                        HStack(spacing: 12) {
                            Text(channel.channelNumber)
                                .font(.title3.bold())
                                .foregroundColor(.blue)

                            Text(channel.name)
                                .font(.title3)
                                .foregroundColor(.secondary)

                            if isFavorite {
                                Image(systemName: "star.fill")
                                    .foregroundColor(.yellow)
                            }

                            if channel.isHD {
                                Text("HD")
                                    .font(.caption.bold())
                                    .padding(.horizontal, 6)
                                    .padding(.vertical, 2)
                                    .background(Color.blue)
                                    .foregroundColor(.white)
                                    .cornerRadius(4)
                            }
                        }

                        Text(airing.title)
                            .font(.system(size: 34, weight: .bold))
                            .foregroundColor(Theme.textPrimary)

                        if let epDesig = airing.formattedEpisodeDesignation {
                            if let ep = airing.episodeTitle, !ep.isEmpty {
                                Text("\(epDesig) • \(ep)")
                                    .font(.title2)
                                    .foregroundColor(Theme.textSecondary)
                            } else {
                                Text(epDesig)
                                    .font(.title2)
                                    .foregroundColor(Theme.textSecondary)
                            }
                        } else if let ep = airing.episodeTitle, !ep.isEmpty {
                            Text(ep)
                                .font(.title2)
                                .foregroundColor(Theme.textSecondary)
                        }

                        HStack(spacing: 12) {
                            if airing.hasCC != false {
                                Text("CC")
                                    .font(.caption.bold())
                                    .padding(.horizontal, 6)
                                    .padding(.vertical, 2)
                                    .background(Color.secondary.opacity(0.3))
                                    .foregroundColor(Theme.textPrimary)
                                    .cornerRadius(4)
                            }

                            if airing.isNew == true {
                                Text("NEW")
                                    .font(.caption.bold())
                                    .padding(.horizontal, 6)
                                    .padding(.vertical, 2)
                                    .background(Color.green.opacity(0.3))
                                    .foregroundColor(.green)
                                    .cornerRadius(4)
                            }

                            if let audio = airing.formattedAudio, !audio.isEmpty {
                                Text(audio)
                                    .font(.caption.bold())
                                    .padding(.horizontal, 6)
                                    .padding(.vertical, 2)
                                    .background(Color.secondary.opacity(0.3))
                                    .foregroundColor(Theme.textPrimary)
                                    .cornerRadius(4)
                            }

                            if let cat = airing.category, !cat.isEmpty {
                                Text(cat)
                                    .font(.caption)
                                    .padding(.horizontal, 6)
                                    .padding(.vertical, 2)
                                    .background(Color.secondary.opacity(0.2))
                                    .foregroundColor(Theme.textSecondary)
                                    .cornerRadius(4)
                            }
                        }

                        HStack(spacing: 16) {
                            Text(TimeFormatting.formatTimeRange(start: airing.start, end: airing.end))
                                .font(.headline)
                                .foregroundColor(Theme.textSecondary)

                            if let airDate = airing.originalAirdate, !airDate.isEmpty {
                                Text("Original Air Date: \(airDate)")
                                    .font(.subheadline)
                                    .foregroundColor(.secondary)
                            }
                        }
                    }

                    Spacer()

                    if let img = airing.imageUrl, let url = URL(string: img) {
                        AsyncImage(url: url) { image in
                            image.resizable().aspectRatio(contentMode: .fill)
                        } placeholder: {
                            Theme.appSurfaceVariant
                        }
                        .frame(width: 220, height: 130)
                        .cornerRadius(12)
                    }
                }

                // Synopsis
                if let syn = airing.synopsis, !syn.isEmpty {
                    Text(syn)
                        .font(.body)
                        .foregroundColor(Theme.textPrimary)
                        .lineLimit(4)
                }

                Spacer()

                // Actions Bar (a row more for a game)
                VStack(spacing: 16) {
                    // Row 1: Primary actions (playback and rule creation/cancellation)
                    HStack(spacing: 20) {
                        if airing.isCurrentlyAiring() {
                            Button(action: onWatch) {
                                Label("Watch Live", systemImage: "play.fill")
                                    .padding(.horizontal, 20)
                                    .padding(.vertical, 12)
                            }
                            .prefersDefaultFocus(true, in: focusNamespace)

                            if let onAddToMultiView {
                                Button(action: onAddToMultiView) {
                                    Label("Add to Multi-View", systemImage: "square.grid.2x2")
                                        .padding(.horizontal, 20)
                                        .padding(.vertical, 12)
                                }
                            }
                        }

                        if let rule = existingRule {
                            Button(role: .destructive, action: { onCancelRule(rule.recordingRuleId) }) {
                                Label("Cancel Recording", systemImage: "record.circle")
                                    .padding(.horizontal, 20)
                                    .padding(.vertical, 12)
                            }
                            .prefersDefaultFocus(!airing.isCurrentlyAiring(), in: focusNamespace)
                        } else {
                            Button(action: onRecordEpisode) {
                                Label(airing.recordOneLabel, systemImage: "record.circle")
                                    .padding(.horizontal, 20)
                                    .padding(.vertical, 12)
                            }
                            .prefersDefaultFocus(!airing.isCurrentlyAiring(), in: focusNamespace)

                            if airing.canRecordSeries {
                                Button(action: onRecordSeries) {
                                    Label(airing.recordSeriesLabel, systemImage: "recordingtape")
                                        .padding(.horizontal, 20)
                                        .padding(.vertical, 12)
                                }
                            }
                        }

                        Spacer()
                    }

                    if existingRule == nil, airing.canRecordSeries, airing.isGame {
                        HStack(spacing: 20) {
                            ForEach(airing.matchupTeams ?? [], id: \.self) { team in
                                Button(action: { optionsRequest = RecordingOptionsRequest(team: team) }) {
                                    Label("Record \(team)…", systemImage: "person.3")
                                        .padding(.horizontal, 20)
                                        .padding(.vertical, 12)
                                }
                            }

                            Spacer()
                        }
                    }

                    // Last row: Secondary options & dismiss
                    HStack(spacing: 20) {
                        Button(action: { optionsRequest = RecordingOptionsRequest() }) {
                            Label("Options…", systemImage: "slider.horizontal.3")
                                .padding(.horizontal, 20)
                                .padding(.vertical, 12)
                        }

                        Button(action: onToggleFavorite) {
                            Label(isFavorite ? "Unfavorite Channel" : "Favorite Channel", systemImage: isFavorite ? "star.slash" : "star")
                                .padding(.horizontal, 20)
                                .padding(.vertical, 12)
                        }

                        Spacer()

                        Button(action: onDismiss) {
                            Text("Close")
                                .padding(.horizontal, 24)
                                .padding(.vertical, 12)
                        }
                    }
                }
            }
            .padding(40)
            .frame(maxWidth: 1320, maxHeight: 760)
            .background(Theme.appSurface)
            .cornerRadius(24)
            .overlay(
                RoundedRectangle(cornerRadius: 24)
                    .stroke(Theme.appBorder, lineWidth: 1)
            )
        }
        .focusScope(focusNamespace)
        .task {
            if recordingsViewModel.dvrInfo == nil {
                await recordingsViewModel.loadDvrInfo()
            }
        }
        .fullScreenCover(item: $optionsRequest) { request in
            TVRecordingOptionsModal(
                channel: channel,
                airing: airing,
                canRecordSeries: airing.canRecordSeries,
                existingRule: existingRule,
                team: request.team,
                onConfirm: { recordSeries, options in
                    optionsRequest = nil
                    Task {
                        if let rule = existingRule {
                            try? await guideViewModel.updateRule(
                                ruleId: rule.recordingRuleId,
                                isSeries: recordSeries,
                                options: options,
                                seriesId: airing.seriesId,
                                start: airing.start,
                                channelNumber: channel.channelNumber
                            )
                        } else if recordSeries {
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
                        onDismiss()
                    }
                },
                onCancelRule: existingRule.map { rule in
                    {
                        optionsRequest = nil
                        Task {
                            try? await guideViewModel.cancelRule(ruleId: rule.recordingRuleId)
                            onDismiss()
                        }
                    }
                }
            )
        }
    }
}
