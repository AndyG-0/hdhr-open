package org.hdhropen.kit

import androidx.media3.common.C
import kotlinx.serialization.json.Json
import org.hdhropen.kit.models.DrmInfo
import org.hdhropen.kit.models.HDHomeRunChannel
import org.hdhropen.kit.playback.DrmPlaybackDecision
import org.hdhropen.kit.playback.DrmPlaybackResolver
import org.hdhropen.kit.playback.DrmScheme
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class DrmPlaybackResolverTest {
    private val manifest = "http://hdhr.local:5004/auto/v7.1/manifest.mpd"

    private fun channel(drm: DrmInfo? = DrmInfo(), isDrm: Boolean = true) = HDHomeRunChannel(
        channelNumber = "7.1",
        name = "DRM-OTA",
        isDRM = isDrm,
        drm = drm
    )

    @Test
    fun `deserializes optional drm descriptor from lineup JSON`() {
        val channel = Json { ignoreUnknownKeys = true }.decodeFromString<HDHomeRunChannel>(
            """
            {"channel_number":"7.1","name":"DRM-OTA","is_drm":true,
             "drm":{"scheme":"widevine","license_url":"https://drm.example.com/license",
                    "manifest_url":"http://hdhr.local:5004/auto/v7.1/manifest.mpd",
                    "headers":{"X-Region":"US"}}}
            """.trimIndent()
        )
        assertEquals("widevine", channel.drm?.scheme)
        assertEquals("https://drm.example.com/license", channel.drm?.licenseUrl)
        assertEquals(mapOf("X-Region" to "US"), channel.drm?.headers)
    }

    @Test
    fun `resolves widevine stream with license URL and headers`() {
        val decision = DrmPlaybackResolver.resolve(
            channel(
                DrmInfo(
                    scheme = "Widevine",
                    licenseUrl = "https://drm.example.com/license",
                    manifestUrl = "http://hdhr.local:5004/dash.mpd",
                    headers = mapOf("X-Region" to "US")
                )
            )
        )
        assertTrue(decision is DrmPlaybackDecision.Play)
        val play = decision as DrmPlaybackDecision.Play
        assertEquals("http://hdhr.local:5004/dash.mpd", play.streamUrl)
        assertEquals(DrmScheme.WIDEVINE, play.config.scheme)
        assertEquals(C.WIDEVINE_UUID.toString(), play.config.uuid)
        assertEquals("https://drm.example.com/license", play.config.licenseUrl)
        assertEquals(mapOf("X-Region" to "US"), play.config.headers)
    }

    @Test
    fun `resolves playready with its CDM UUID`() {
        val decision = DrmPlaybackResolver.resolve(
            channel(DrmInfo(scheme = "playready", licenseUrl = "https://drm.example.com/pr", manifestUrl = manifest))
        )
        assertTrue(decision is DrmPlaybackDecision.Play)
        val play = decision as DrmPlaybackDecision.Play
        assertEquals(manifest, play.streamUrl)
        assertEquals(C.PLAYREADY_UUID.toString(), play.config.uuid)
    }

    @Test
    fun `rejects DRM channel without a manifest instead of falling back to raw TS`() {
        val decision = DrmPlaybackResolver.resolve(
            channel(DrmInfo(scheme = "widevine", licenseUrl = "https://drm.example.com/license"))
        )
        assertTrue(decision is DrmPlaybackDecision.Unsupported)
        assertTrue((decision as DrmPlaybackDecision.Unsupported).reason.contains("manifest"))
    }

    @Test
    fun `rejects FairPlay on Android`() {
        val decision = DrmPlaybackResolver.resolve(
            channel(DrmInfo(scheme = "fairplay", licenseUrl = "https://drm.example.com/fps"))
        )
        assertTrue(decision is DrmPlaybackDecision.Unsupported)
        assertTrue((decision as DrmPlaybackDecision.Unsupported).reason.contains("FairPlay"))
    }

    @Test
    fun `rejects DRM channel without descriptor or license URL`() {
        val noDescriptor = DrmPlaybackResolver.resolve(channel(null))
        assertTrue(noDescriptor is DrmPlaybackDecision.Unsupported)

        val noLicense = DrmPlaybackResolver.resolve(
            channel(DrmInfo(scheme = "widevine", manifestUrl = manifest))
        )
        assertTrue(noLicense is DrmPlaybackDecision.Unsupported)
    }

    @Test
    fun `allows ClearKey without a license server`() {
        val decision = DrmPlaybackResolver.resolve(
            channel(DrmInfo(scheme = "clearkey", manifestUrl = manifest))
        )
        assertTrue(decision is DrmPlaybackDecision.Play)
        assertEquals(C.CLEARKEY_UUID.toString(), (decision as DrmPlaybackDecision.Play).config.uuid)
    }
}
