import XCTest
@testable import HDHROpenKit

@MainActor
final class DrmPlaybackTests: XCTestCase {
    private func makeChannel(drm: DrmInfo? = DrmInfo(), isDRM: Bool = true) -> HDHomeRunChannel {
        HDHomeRunChannel(
            channelNumber: "7.1",
            name: "DRM-OTA",
            isDRM: isDRM,
            drm: drm
        )
    }

    func testChannelDecodesOptionalDrmDescriptor() throws {
        let json = """
        {
            "channel_number": "7.1",
            "name": "DRM-OTA",
            "is_drm": true,
            "is_hd": true,
            "stream_url": "http://hdhr.local:5004/auto/v7.1",
            "playback_url": "/api/streaming/stream/7.1",
            "now": null,
            "next": null,
            "drm": {
                "scheme": "fairplay",
                "license_url": "https://drm.example.com/fps/license",
                "manifest_url": "http://hdhr.local:5004/auto/v7.1/playlist.m3u8",
                "certificate_url": "https://drm.example.com/fps/cert.cer",
                "headers": {"X-Region": "US"}
            }
        }
        """
        let channel = try JSONDecoder().decode(HDHomeRunChannel.self, from: Data(json.utf8))
        XCTAssertTrue(channel.isDRM)
        XCTAssertEqual(channel.drm?.scheme, "fairplay")
        XCTAssertEqual(channel.drm?.licenseUrl, "https://drm.example.com/fps/license")
        XCTAssertEqual(channel.drm?.manifestUrl, "http://hdhr.local:5004/auto/v7.1/playlist.m3u8")
        XCTAssertEqual(channel.drm?.certificateUrl, "https://drm.example.com/fps/cert.cer")
        XCTAssertEqual(channel.drm?.headers, ["X-Region": "US"])
    }

    func testChannelWithoutDrmFieldDecodesToNil() throws {
        let json = #"{"channel_number": "4.1", "name": "Clear", "is_hd": false, "is_drm": false, "stream_url": "", "playback_url": null, "now": null, "next": null}"#
        let channel = try JSONDecoder().decode(HDHomeRunChannel.self, from: Data(json.utf8))
        XCTAssertNil(channel.drm)
    }

    func testResolverAcceptsFairPlayWithInlineCertificate() {
        let cert = Data("dummy-der-certificate".utf8).base64EncodedString()
        let decision = DrmPlaybackResolver.resolve(
            channel: makeChannel(drm: DrmInfo(
                scheme: "FairPlay",
                licenseUrl: "https://drm.example.com/fps/license",
                manifestUrl: "http://hdhr.local:5004/auto/v7.1/playlist.m3u8",
                certificate: cert,
                headers: ["X-Region": "US"]
            ))
        )
        guard case let .play(url, config) = decision else {
            return XCTFail("expected .play, got \(decision)")
        }
        XCTAssertEqual(url.absoluteString, "http://hdhr.local:5004/auto/v7.1/playlist.m3u8")
        XCTAssertEqual(config.scheme, .fairPlay)
        XCTAssertEqual(config.licenseURL?.absoluteString, "https://drm.example.com/fps/license")
        XCTAssertEqual(config.certificate, Data("dummy-der-certificate".utf8))
        XCTAssertEqual(config.headers, ["X-Region": "US"])
    }

    func testResolverRejectsMissingManifestInsteadOfFallingBackToRawTS() {
        let decision = DrmPlaybackResolver.resolve(
            channel: makeChannel(drm: DrmInfo(
                scheme: "fairplay",
                licenseUrl: "https://drm.example.com/fps/license",
                manifestUrl: "  ",
                certificateUrl: "https://drm.example.com/fps/cert.cer"
            ))
        )
        guard case let .unsupported(reason) = decision else {
            return XCTFail("expected .unsupported, got \(decision)")
        }
        XCTAssertTrue(reason.contains("manifest"))
    }

    func testResolverCarriesCertificateURL() {
        let decision = DrmPlaybackResolver.resolve(
            channel: makeChannel(drm: DrmInfo(
                scheme: "fairplay",
                licenseUrl: "https://drm.example.com/fps/license",
                manifestUrl: "http://hdhr.local:5004/auto/v7.1/playlist.m3u8",
                certificateUrl: "https://drm.example.com/fps/cert.cer"
            ))
        )
        guard case let .play(_, config) = decision else {
            return XCTFail("expected .play, got \(decision)")
        }
        XCTAssertEqual(config.certificateURL?.absoluteString, "https://drm.example.com/fps/cert.cer")
    }

    func testSameOriginRequiresMatchingSchemeHostAndPort() throws {
        let base = try XCTUnwrap(URL(string: "http://localhost:8000"))
        XCTAssertTrue(try StreamURLBuilder.isSameOrigin(XCTUnwrap(URL(string: "http://LOCALHOST:8000/x.m3u8")), as: base))
        XCTAssertFalse(try StreamURLBuilder.isSameOrigin(XCTUnwrap(URL(string: "http://localhost:5004/x.m3u8")), as: base))
        XCTAssertFalse(try StreamURLBuilder.isSameOrigin(XCTUnwrap(URL(string: "https://localhost:8000/x.m3u8")), as: base))
        XCTAssertFalse(try StreamURLBuilder.isSameOrigin(XCTUnwrap(URL(string: "http://localhost.evil.test:8000/")), as: base))
        let https = try XCTUnwrap(URL(string: "https://hdhr.example.com"))
        XCTAssertTrue(try StreamURLBuilder.isSameOrigin(XCTUnwrap(URL(string: "https://hdhr.example.com:443/a")), as: https))
    }

    func testResolverRejectsNonFairPlaySchemes() {
        for scheme in ["widevine", "playready", "clearkey"] {
            let decision = DrmPlaybackResolver.resolve(
                channel: makeChannel(drm: DrmInfo(
                    scheme: scheme,
                    licenseUrl: "https://drm.example.com/license",
                    manifestUrl: "http://hdhr.local:5004/manifest.mpd"
                ))
            )
            guard case let .unsupported(reason) = decision else {
                return XCTFail("expected .unsupported for \(scheme), got \(decision)")
            }
            XCTAssertTrue(reason.contains("do not support"))
        }
    }

    func testResolverRejectsMissingDescriptorLicenseOrCertificate() {
        let noDescriptor = DrmPlaybackResolver.resolve(channel: makeChannel(drm: nil))
        guard case .unsupported = noDescriptor else { return XCTFail("expected .unsupported") }

        let noLicense = DrmPlaybackResolver.resolve(
            channel: makeChannel(drm: DrmInfo(scheme: "fairplay", certificateUrl: "https://drm.example.com/cert"))
        )
        guard case .unsupported = noLicense else { return XCTFail("expected .unsupported") }

        let noCert = DrmPlaybackResolver.resolve(
            channel: makeChannel(drm: DrmInfo(
                scheme: "fairplay",
                licenseUrl: "https://drm.example.com/license",
                manifestUrl: "http://hdhr.local:5004/auto/v7.1/playlist.m3u8"
            ))
        )
        guard case let .unsupported(reason) = noCert else { return XCTFail("expected .unsupported") }
        XCTAssertTrue(reason.contains("certificate"))
    }

    func testPlayChannelWithFairPlayDescriptorUsesDirectDrmMode() async throws {
        MockURLProtocol.handlers = [:]
        MockURLProtocol.resetLog()
        // Local file URL keeps AVPlayer off the network in the test host while
        // still exercising the FairPlay AVContentKeySession setup path.
        let manifest = FileManager.default.temporaryDirectory.appendingPathComponent("drm-test-playlist.m3u8")
        let apiClient = try APIClient(
            baseURL: XCTUnwrap(URL(string: "http://localhost:8000")),
            session: MockURLProtocol.makeSession()
        )
        let vm = PlayerViewModel(apiClient: apiClient, watchSessionManager: WatchSessionManager(apiClient: apiClient))

        await vm.playChannel(channel: makeChannel(drm: DrmInfo(
            scheme: "fairplay",
            licenseUrl: "https://drm.example.com/fps/license",
            manifestUrl: manifest.absoluteString,
            certificate: Data("dummy-der".utf8).base64EncodedString()
        )))

        XCTAssertFalse(MockURLProtocol.requestLog.contains { $0.contains("/api/watch/") })
        XCTAssertFalse(MockURLProtocol.requestLog.contains { $0.contains("/api/streaming/hls/") })
        if case .drmDirect = vm.playbackMode {} else {
            XCTFail("expected .drmDirect, got \(String(describing: vm.playbackMode))")
        }

        // Quality and audio switches would need a server HLS session, which
        // can't carry the encrypted stream: they're no-ops for DRM channels.
        XCTAssertFalse(vm.canSwitchQuality)
        let qualityBefore = vm.quality
        await vm.selectQuality(qualityBefore == .low ? .high : .low)
        await vm.selectAudioTrack(HDHomeRunRecordingAudioInfo(index: 1))
        XCTAssertEqual(vm.quality, qualityBefore)
        XCTAssertFalse(MockURLProtocol.requestLog.contains { $0.contains("/api/streaming/hls/") })
        vm.closePlayer()
    }

    func testPlayChannelWithUnsupportedDrmSkipsBackendNegotiation() async throws {
        MockURLProtocol.handlers = [:]
        MockURLProtocol.resetLog()
        let apiClient = try APIClient(
            baseURL: XCTUnwrap(URL(string: "http://localhost:8000")),
            session: MockURLProtocol.makeSession()
        )
        let vm = PlayerViewModel(apiClient: apiClient, watchSessionManager: WatchSessionManager(apiClient: apiClient))

        await vm.playChannel(channel: makeChannel(drm: DrmInfo(scheme: "widevine")))

        XCTAssertFalse(MockURLProtocol.requestLog.contains { $0.contains("/api/watch/") })
        XCTAssertFalse(MockURLProtocol.requestLog.contains { $0.contains("/api/streaming/hls/") })
        if case let .failed(message) = vm.playerEngine.state {
            XCTAssertTrue(message.contains("Widevine"))
        } else {
            XCTFail("expected .failed, got \(vm.playerEngine.state)")
        }
    }
}
