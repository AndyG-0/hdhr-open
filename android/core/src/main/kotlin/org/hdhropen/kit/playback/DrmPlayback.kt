package org.hdhropen.kit.playback

import androidx.media3.common.C
import org.hdhropen.kit.models.DrmInfo
import org.hdhropen.kit.models.HDHomeRunChannel

enum class DrmScheme {
    WIDEVINE,
    PLAYREADY,
    FAIRPLAY,
    CLEARKEY
}

data class DrmPlaybackConfig(
    val scheme: DrmScheme,
    val licenseUrl: String?,
    val headers: Map<String, String>
) {
    /** Media3's CDM UUID for this scheme, or null if Android has no CDM for it. */
    val uuid: String?
        get() = when (scheme) {
            DrmScheme.WIDEVINE -> C.WIDEVINE_UUID.toString()
            DrmScheme.PLAYREADY -> C.PLAYREADY_UUID.toString()
            DrmScheme.CLEARKEY -> C.CLEARKEY_UUID.toString()
            DrmScheme.FAIRPLAY -> null
        }
}

sealed interface DrmPlaybackDecision {
    data class Play(val streamUrl: String, val config: DrmPlaybackConfig) : DrmPlaybackDecision
    data class Unsupported(val reason: String) : DrmPlaybackDecision
}

/** Decides whether Android's platform DRM (MediaDrm via ExoPlayer) can play a
 * broadcaster-DRM channel, and what URL/CDM configuration to use.
 *
 * DRM channels must bypass the backend's ffmpeg/HLS pipeline entirely: the
 * server has no CDM and can't decrypt protected tuner bytes. Android plays the
 * encrypted stream directly through ExoPlayer with a MediaItem DrmConfiguration
 * so license acquisition and decryption happen inside the device's CDM.
 */
object DrmPlaybackResolver {
    fun resolve(channel: HDHomeRunChannel): DrmPlaybackDecision {
        val drm: DrmInfo = channel.drm ?: return DrmPlaybackDecision.Unsupported(
            "This channel is DRM-protected, but the tuner did not provide DRM details. " +
                "Update the HDHomeRun firmware or use an official HDHomeRun client."
        )

        val scheme = drm.scheme?.trim()?.lowercase()?.replace("-", "")?.let { raw ->
            when (raw) {
                "widevine" -> DrmScheme.WIDEVINE
                "playready" -> DrmScheme.PLAYREADY
                "fairplay" -> DrmScheme.FAIRPLAY
                "clearkey" -> DrmScheme.CLEARKEY
                else -> null
            }
        } ?: schemeFromKeySystem(drm.keySystem)

        if (scheme == DrmScheme.FAIRPLAY) {
            return DrmPlaybackDecision.Unsupported(
                "This channel uses FairPlay DRM, which Android does not support."
            )
        }
        if (scheme == null) {
            return DrmPlaybackDecision.Unsupported(
                "This channel uses a DRM scheme Android cannot play (${drm.scheme ?: "unknown"})."
            )
        }
        if (scheme != DrmScheme.CLEARKEY && drm.licenseUrl.isNullOrBlank()) {
            return DrmPlaybackDecision.Unsupported(
                "The tuner did not advertise a license server URL for this DRM channel."
            )
        }

        // ExoPlayer can only decrypt CENC from ISO BMFF (DASH / fMP4 HLS);
        // the raw MPEG-TS direct stream can't carry decryptable samples, so
        // a manifest is required rather than falling back to ?direct=true.
        val manifestUrl = drm.manifestUrl?.trim()?.takeIf { it.isNotEmpty() }
            ?: return DrmPlaybackDecision.Unsupported(
                "The tuner did not provide a DASH/HLS manifest for this DRM channel, " +
                    "so it can't be decrypted on this device."
            )

        return DrmPlaybackDecision.Play(
            streamUrl = manifestUrl,
            config = DrmPlaybackConfig(scheme, drm.licenseUrl?.takeIf { it.isNotBlank() }, drm.headers)
        )
    }

    private fun schemeFromKeySystem(keySystem: String?): DrmScheme? {
        val ks = keySystem?.lowercase() ?: return null
        return when {
            ks.contains("widevine") -> DrmScheme.WIDEVINE
            ks.contains("playready") -> DrmScheme.PLAYREADY
            ks.contains("fps") || ks.contains("fairplay") -> DrmScheme.FAIRPLAY
            ks.contains("clearkey") -> DrmScheme.CLEARKEY
            else -> null
        }
    }
}
