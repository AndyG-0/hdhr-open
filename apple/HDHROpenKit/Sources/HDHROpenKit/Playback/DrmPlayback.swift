import Foundation

/// Optional client-side DRM descriptor advertised by newer HDHomeRun firmware.
///
/// The tuner does not decrypt broadcaster DRM: it emits an encrypted stream and
/// (when supported by the firmware) tells the client which CDM, license server,
/// and (for FairPlay) application certificate to use. All fields are optional so
/// older firmware's lineup responses continue to decode to `nil`.
public struct DrmInfo: Codable, Sendable, Hashable {
    public let scheme: String?
    public let licenseUrl: String?
    public let manifestUrl: String?
    public let initData: String?
    public let keySystem: String?
    public let certificate: String?
    public let certificateUrl: String?
    public let headers: [String: String]?

    enum CodingKeys: String, CodingKey {
        case scheme
        case licenseUrl = "license_url"
        case manifestUrl = "manifest_url"
        case initData = "init_data"
        case keySystem = "key_system"
        case certificate
        case certificateUrl = "certificate_url"
        case headers
    }

    public init(
        scheme: String? = nil,
        licenseUrl: String? = nil,
        manifestUrl: String? = nil,
        initData: String? = nil,
        keySystem: String? = nil,
        certificate: String? = nil,
        certificateUrl: String? = nil,
        headers: [String: String]? = nil
    ) {
        self.scheme = scheme
        self.licenseUrl = licenseUrl
        self.manifestUrl = manifestUrl
        self.initData = initData
        self.keySystem = keySystem
        self.certificate = certificate
        self.certificateUrl = certificateUrl
        self.headers = headers
    }
}

public enum DrmScheme: Sendable, Equatable {
    case fairPlay
    case widevine
    case playReady
    case clearKey
}

public struct DrmPlaybackConfig: Sendable {
    public let scheme: DrmScheme
    public let licenseURL: URL?
    public let headers: [String: String]
    /// Base64-encoded DER FairPlay application certificate, if supplied inline.
    public let certificate: Data?
    /// URL of the FairPlay application certificate, if fetched separately.
    public let certificateURL: URL?

    public init(
        scheme: DrmScheme,
        licenseURL: URL?,
        headers: [String: String] = [:],
        certificate: Data? = nil,
        certificateURL: URL? = nil
    ) {
        self.scheme = scheme
        self.licenseURL = licenseURL
        self.headers = headers
        self.certificate = certificate
        self.certificateURL = certificateURL
    }
}

public enum DrmPlaybackDecision: Sendable {
    case play(url: URL, config: DrmPlaybackConfig)
    case unsupported(String)
}

/// Decides whether Apple's platform DRM (FairPlay Streaming via
/// `AVContentKeySession`) can play a broadcaster-DRM channel, and what URL/key
/// configuration to hand to `PlayerEngine`.
///
/// DRM channels must bypass the backend's ffmpeg/HLS packaging pipeline entirely
/// (the server has no CDM and cannot decrypt protected tuner bytes), as well as
/// watch sessions / DVR capture.
public enum DrmPlaybackResolver {
    public static func resolve(channel: HDHomeRunChannel) -> DrmPlaybackDecision {
        guard let drm = channel.drm else {
            return .unsupported(
                "This channel is DRM-protected, but the tuner did not provide DRM details. " +
                    "Update the HDHomeRun firmware or use an official HDHomeRun client."
            )
        }

        let scheme = parseScheme(drm.scheme) ?? schemeFromKeySystem(drm.keySystem)
        guard let scheme else {
            return .unsupported(
                "This channel uses a DRM scheme Apple devices cannot play (\(drm.scheme ?? "unknown"))."
            )
        }
        guard scheme == .fairPlay else {
            return .unsupported(
                "This channel uses \(schemeLabel(scheme)), which Apple devices do not support. " +
                    "Use a device with the matching DRM key system."
            )
        }

        guard let licenseString = drm.licenseUrl?.trimmingCharacters(in: .whitespacesAndNewlines),
              !licenseString.isEmpty,
              let licenseURL = URL(string: licenseString)
        else {
            return .unsupported("The tuner did not advertise a license server URL for this DRM channel.")
        }

        // FairPlay keys only apply to fMP4/CMAF or SAMPLE-AES HLS that
        // AVPlayer loads from a playlist; the tuner's raw MPEG-TS stream
        // (`?direct=true`) can't be decrypted, so there's no fallback to it.
        guard let manifestString = drm.manifestUrl?.trimmingCharacters(in: .whitespacesAndNewlines),
              !manifestString.isEmpty,
              let streamURL = URL(string: manifestString)
        else {
            return .unsupported(
                "The tuner did not provide an HLS manifest for this DRM channel, " +
                    "so it can't be decrypted on this device."
            )
        }

        // FairPlay's SPC generation requires the deployment's application
        // certificate (DER, base64-encoded inline or fetched from a URL).
        let inlineCertificate = drm.certificate.flatMap { Data(base64Encoded: $0) }
        let certificateURL = drm.certificateUrl.flatMap { URL(string: $0) }
        guard inlineCertificate != nil || certificateURL != nil else {
            return .unsupported("The tuner did not advertise a FairPlay application certificate.")
        }

        return .play(
            url: streamURL,
            config: DrmPlaybackConfig(
                scheme: .fairPlay,
                licenseURL: licenseURL,
                headers: drm.headers ?? [:],
                certificate: inlineCertificate,
                certificateURL: certificateURL
            )
        )
    }

    private static func parseScheme(_ raw: String?) -> DrmScheme? {
        guard let normalized = raw?.trimmingCharacters(in: .whitespacesAndNewlines)
            .lowercased()
            .replacingOccurrences(of: "-", with: "")
        else { return nil }
        switch normalized {
        case "fairplay":
            return .fairPlay
        case "widevine":
            return .widevine
        case "playready":
            return .playReady
        case "clearkey":
            return .clearKey
        default:
            return nil
        }
    }

    private static func schemeFromKeySystem(_ keySystem: String?) -> DrmScheme? {
        guard let ks = keySystem?.lowercased() else { return nil }
        if ks.contains("fps") || ks.contains("fairplay") {
            return .fairPlay
        }
        if ks.contains("widevine") {
            return .widevine
        }
        if ks.contains("playready") {
            return .playReady
        }
        if ks.contains("clearkey") {
            return .clearKey
        }
        return nil
    }

    private static func schemeLabel(_ scheme: DrmScheme) -> String {
        switch scheme {
        case .fairPlay: "FairPlay"
        case .widevine: "Widevine"
        case .playReady: "PlayReady"
        case .clearKey: "ClearKey"
        }
    }
}
