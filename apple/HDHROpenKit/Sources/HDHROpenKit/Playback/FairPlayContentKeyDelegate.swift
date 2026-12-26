import AVFoundation
import Foundation

/// Handles FairPlay Streaming (FPS) key acquisition for an `AVContentKeySession`.
///
/// For an encrypted HLS playlist, AVFoundation emits an `AVContentKeyRequest`
/// whose identifier is the `skd://...` URI from `EXT-X-KEY`. The delegate turns
/// that into an SPC using the deployment's application certificate, exchanges
/// the SPC for a CKC at the tuner's license server, and hands the CKC back to
/// AVFoundation - all inside Apple's own FairPlay CDM. No decryption happens in
/// this app or on the backend.
public final class FairPlayContentKeyDelegate: NSObject, AVContentKeySessionDelegate, @unchecked Sendable {
    private let config: DrmPlaybackConfig
    private let onFailure: @MainActor (String) -> Void
    private let urlSession: URLSession

    public init(
        config: DrmPlaybackConfig,
        onFailure: @escaping @MainActor (String) -> Void,
        urlSession: URLSession = .shared
    ) {
        self.config = config
        self.onFailure = onFailure
        self.urlSession = urlSession
        super.init()
    }

    public func contentKeySession(_: AVContentKeySession, didProvide keyRequest: AVContentKeyRequest) {
        Task { await process(keyRequest) }
    }

    public func contentKeySession(_: AVContentKeySession, didProvideRenewing keyRequest: AVContentKeyRequest) {
        Task { await process(keyRequest) }
    }

    @available(iOS 17.4, tvOS 17.4, macOS 14.4, *)
    public func contentKeySession(
        _: AVContentKeySession,
        didProvide keyRequests: [AVContentKeyRequest],
        forInitializationData _: Data?
    ) {
        for request in keyRequests {
            Task { await process(request) }
        }
    }

    public func contentKeySession(
        _: AVContentKeySession,
        contentKeyRequest _: AVContentKeyRequest,
        didFailWithError error: Error
    ) {
        Log.player.error("FairPlay key request failed: \(error.localizedDescription, privacy: .public)")
        reportFailure("FairPlay license acquisition failed: \(error.localizedDescription)")
    }

    public func contentKeySession(
        _: AVContentKeySession,
        shouldRetry _: AVContentKeyRequest,
        reason _: AVContentKeyRequest.RetryReason
    ) -> Bool {
        true
    }

    private func process(_ keyRequest: AVContentKeyRequest) async {
        guard let licenseURL = config.licenseURL else {
            fail(keyRequest, message: "No FairPlay license server URL was provided.")
            return
        }

        do {
            let certificate = try await loadCertificate()
            let identifier = keyRequest.identifier as? String
            // FPS license servers key SPC generation by the asset id carried in
            // the skd:// URI; pass UTF-8 asset id bytes as contentIdentifier.
            let assetId = identifier?.replacingOccurrences(of: "skd://", with: "")
            let contentIdentifier = assetId?.isEmpty == false ? Data(assetId!.utf8) : nil

            let spc = try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Data, Error>) in
                keyRequest.makeStreamingContentKeyRequestData(
                    forApp: certificate,
                    contentIdentifier: contentIdentifier,
                    options: nil
                ) { data, error in
                    if let error {
                        continuation.resume(throwing: error)
                    } else if let data {
                        continuation.resume(returning: data)
                    } else {
                        continuation.resume(throwing: FairPlayError.emptySPC)
                    }
                }
            }

            var licenseRequest = URLRequest(url: licenseURL)
            licenseRequest.httpMethod = "POST"
            licenseRequest.setValue("application/octet-stream", forHTTPHeaderField: "Content-Type")
            for (name, value) in config.headers {
                licenseRequest.setValue(value, forHTTPHeaderField: name)
            }
            let (ckc, response) = try await urlSession.upload(for: licenseRequest, from: spc)
            guard let httpResponse = response as? HTTPURLResponse, (200..<300).contains(httpResponse.statusCode) else {
                throw FairPlayError.licenseRequestFailed(statusCode: (response as? HTTPURLResponse)?.statusCode)
            }
            guard !ckc.isEmpty else { throw FairPlayError.emptyCKC }

            let keyResponse = AVContentKeyResponse(fairPlayStreamingKeyResponseData: ckc)
            keyRequest.processContentKeyResponse(keyResponse)
        } catch {
            fail(keyRequest, message: "FairPlay license acquisition failed: \(error.localizedDescription)")
        }
    }

    private func loadCertificate() async throws -> Data {
        if let certificate = config.certificate {
            return certificate
        }
        guard let certificateURL = config.certificateURL else {
            throw FairPlayError.missingCertificate
        }
        var request = URLRequest(url: certificateURL)
        for (name, value) in config.headers {
            request.setValue(value, forHTTPHeaderField: name)
        }
        let (data, response) = try await urlSession.data(for: request)
        guard let httpResponse = response as? HTTPURLResponse, (200..<300).contains(httpResponse.statusCode) else {
            throw FairPlayError.certificateRequestFailed(statusCode: (response as? HTTPURLResponse)?.statusCode)
        }
        guard !data.isEmpty else { throw FairPlayError.missingCertificate }
        return data
    }

    private func fail(_ keyRequest: AVContentKeyRequest, message: String) {
        // NSError domain/code are opaque for FairPlay failures; AVFoundation
        // surfaces this error through the item's status observer.
        let error = NSError(domain: "HDHROpenKit.FairPlay", code: 1, userInfo: [NSLocalizedDescriptionKey: message])
        keyRequest.processContentKeyResponseError(error)
        reportFailure(message)
    }

    private func reportFailure(_ message: String) {
        Task { @MainActor in onFailure(message) }
    }
}

enum FairPlayError: LocalizedError {
    case missingCertificate
    case certificateRequestFailed(statusCode: Int?)
    case emptySPC
    case licenseRequestFailed(statusCode: Int?)
    case emptyCKC

    var errorDescription: String? {
        switch self {
        case .missingCertificate:
            "The tuner did not provide a FairPlay application certificate."
        case let .certificateRequestFailed(statusCode):
            "Fetching the FairPlay certificate failed (HTTP \(statusCode.map(String.init) ?? "unknown"))."
        case .emptySPC:
            "AVFoundation produced an empty FairPlay key request (SPC)."
        case let .licenseRequestFailed(statusCode):
            "The FairPlay license server returned HTTP \(statusCode.map(String.init) ?? "unknown")."
        case .emptyCKC:
            "The FairPlay license server returned an empty key response (CKC)."
        }
    }
}
