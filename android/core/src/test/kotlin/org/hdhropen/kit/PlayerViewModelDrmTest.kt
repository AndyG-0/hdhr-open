package org.hdhropen.kit

import io.mockk.coVerify
import io.mockk.every
import io.mockk.mockk
import io.mockk.spyk
import io.mockk.verify
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.setMain
import org.hdhropen.kit.models.DrmInfo
import org.hdhropen.kit.models.HDHomeRunChannel
import org.hdhropen.kit.models.HDHomeRunRecordingAudioInfo
import org.hdhropen.kit.networking.APIClient
import org.hdhropen.kit.networking.WatchSessionManager
import org.hdhropen.kit.playback.CaptionController
import org.hdhropen.kit.playback.DrmScheme
import org.hdhropen.kit.playback.PlaybackState
import org.hdhropen.kit.playback.PlayerEngine
import org.hdhropen.kit.playback.QualityPreference
import org.hdhropen.kit.viewmodels.PlaybackMode
import org.hdhropen.kit.viewmodels.PlayerViewModel
import org.hdhropen.kit.viewmodels.isSameOrigin
import org.hdhropen.kit.viewmodels.playChannel
import org.hdhropen.kit.viewmodels.selectAudioTrack
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

/** DRM channels are decrypted on-device by MediaDrm: playChannel must hand
 * ExoPlayer the tuner's manifest plus a DrmConfiguration, and nothing may
 * route the channel through the backend's watch/HLS pipeline afterwards. */
class PlayerViewModelDrmTest {

    @Before
    fun setUp() {
        Dispatchers.setMain(UnconfinedTestDispatcher())
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    private val manifest = "http://hdhr.local:5004/auto/v7.1/manifest.mpd"

    private fun drmChannel(drm: DrmInfo? = DrmInfo(
        scheme = "widevine",
        licenseUrl = "https://drm.example.com/license",
        manifestUrl = manifest,
        headers = mapOf("X-Region" to "US")
    )) = HDHomeRunChannel(channelNumber = "7.1", name = "DRM-OTA", isDRM = true, drm = drm)

    private fun apiClient(): APIClient = mockk<APIClient>(relaxed = true).also {
        every { it.baseURL } returns "http://localhost:8000"
        every { it.bearerToken } returns "secret-token"
    }

    @Test
    fun `playChannel plays DRM manifest on-device without any backend session`() {
        val api = apiClient()
        val engine = spyk(PlayerEngine())
        val vm = PlayerViewModel(api, WatchSessionManager(api), engine, CaptionController())

        vm.playChannel(drmChannel())

        assertEquals(PlaybackMode.DrmDirect, vm.playbackMode.value)
        verify {
            engine.loadMedia(
                url = manifest,
                isLive = true,
                isSeekable = false,
                initialStart = any(),
                initialDuration = any(),
                initialTimeOffset = any(),
                // The tuner is a different origin: the backend bearer token must not leak to it.
                headers = mapOf("X-Region" to "US"),
                title = any(),
                artworkUrl = any(),
                drm = match { it.scheme == DrmScheme.WIDEVINE && it.licenseUrl == "https://drm.example.com/license" }
            )
        }
        coVerify(exactly = 0) { api.startWatch(any()) }
        coVerify(exactly = 0) { api.createChannelHLSSession(any(), any(), any(), any()) }
    }

    @Test
    fun `quality and audio switches are no-ops during DRM playback`() {
        val api = apiClient()
        val vm = PlayerViewModel(api, WatchSessionManager(api), PlayerEngine(), CaptionController())
        vm.playChannel(drmChannel())
        val qualityBefore = vm.quality.value

        val other = QualityPreference.entries.first { it != qualityBefore }
        vm.selectQuality(other)
        vm.selectAudioTrack(HDHomeRunRecordingAudioInfo(index = 3))

        assertEquals(qualityBefore, vm.quality.value)
        coVerify(exactly = 0) { api.createChannelHLSSession(any(), any(), any(), any()) }
    }

    @Test
    fun `DRM channel without manifest fails with an explanation`() {
        val api = apiClient()
        val engine = PlayerEngine()
        val vm = PlayerViewModel(api, WatchSessionManager(api), engine, CaptionController())

        vm.playChannel(drmChannel(DrmInfo(scheme = "widevine", licenseUrl = "https://drm.example.com/license")))

        val state = engine.state.value
        assertTrue(state is PlaybackState.Failed)
        assertTrue((state as PlaybackState.Failed).detail!!.contains("manifest"))
        coVerify(exactly = 0) { api.createChannelHLSSession(any(), any(), any(), any()) }
    }

    @Test
    fun `DRM channel refuses to cast`() {
        val api = apiClient()
        val engine = spyk(PlayerEngine())
        every { engine.isCasting } returns MutableStateFlow(true)
        val vm = PlayerViewModel(api, WatchSessionManager(api), engine, CaptionController())

        vm.playChannel(drmChannel())

        val state = engine.state.value
        assertTrue(state is PlaybackState.Failed)
        assertTrue((state as PlaybackState.Failed).detail!!.contains("cast"))
        coVerify(exactly = 0) { api.createChannelHLSSession(any(), any(), any(), any()) }
    }

    @Test
    fun `isSameOrigin compares scheme host and port, not prefix`() {
        assertTrue(isSameOrigin("http://localhost:8000/api/x.mpd", "http://localhost:8000"))
        assertTrue(isSameOrigin("https://tv.example/a", "https://tv.example:443"))
        assertFalse(isSameOrigin("http://localhost:8000.evil.example/x", "http://localhost:8000"))
        assertFalse(isSameOrigin("http://hdhr.local:5004/x", "http://localhost:8000"))
        assertFalse(isSameOrigin("not a url", "http://localhost:8000"))
    }
}
