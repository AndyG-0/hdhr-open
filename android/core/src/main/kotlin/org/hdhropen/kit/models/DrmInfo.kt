package org.hdhropen.kit.models

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** Client-side DRM descriptor advertised by newer HDHomeRun firmware.
 *
 * The tuner does not decrypt broadcaster DRM: it emits an encrypted stream and
 * (when supported by the firmware) tells the client which CDM and license
 * server to use. All fields are optional so older firmware keeps decoding to
 * `null` without affecting existing channels.
 */
@Serializable
data class DrmInfo(
    val scheme: String? = null,
    @SerialName("license_url")
    val licenseUrl: String? = null,
    @SerialName("manifest_url")
    val manifestUrl: String? = null,
    @SerialName("init_data")
    val initData: String? = null,
    @SerialName("key_system")
    val keySystem: String? = null,
    val certificate: String? = null,
    @SerialName("certificate_url")
    val certificateUrl: String? = null,
    val headers: Map<String, String> = emptyMap()
)
