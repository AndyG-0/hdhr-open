"""HDHomeRun tuner and DVR HTTP client.

Two independent, unauthenticated local-network devices are involved: the
tuner itself (channel lineup, per-tuner signal status) and, optionally, a
separate HDHomeRun DVR recording-engine service elsewhere on the LAN
(scheduled/in-progress recordings). Neither requires credentials. An
optional third connection — SSH to the DVR host, to disambiguate which
client(s) are actually streaming through its RECORD engine — does take
credentials, encrypted at rest like every other secret setting.

Program-guide data comes from SiliconDust's cloud API
(api.hdhomerun.com/api/guide.php), keyed by a `DeviceAuth` token from the
tuner's own /discover.json — requires an active HDHomeRun DVR subscription.
`fetch_full_guide` treats any failure (no subscription, network error,
unexpected shape) as "unavailable" rather than raising, so callers can
degrade gracefully. XMLTV guide fetching/parsing lives in `app.guide.xmltv`,
not here.
"""

from __future__ import annotations

from app.integrations.hdhomerun.base import (
    HDHomeRunError,
    is_dvr_configured,
    is_dvr_ssh_configured,
    is_tuner_configured,
    normalize_host,
    raw_stream_url,
    resolve_recording_url,
    tuner_transcode_url,
)
from app.integrations.hdhomerun.guide import (
    fetch_full_guide,
    resolve_account_tier,
)
from app.integrations.hdhomerun.recordings import (
    delete_dvr_recording,
    fetch_dvr_info,
    fetch_dvr_recordings,
    fetch_recording_sizes,
    test_dvr_connection,
)
from app.integrations.hdhomerun.rules import (
    add_recording_rule,
    delete_recording_rule,
    fetch_dvr_recording_rules,
    trigger_dvr_sync,
    update_recording_rule,
)
from app.integrations.hdhomerun.ssh import (
    fetch_dvr_ssh_clients,
    test_dvr_ssh_connection,
)
from app.integrations.hdhomerun.tuner import (
    HDHOMERUN_CONTROL_PORT,
    HDHOMERUN_TAG_ERROR_MESSAGE,
    HDHOMERUN_TAG_GETSET_NAME,
    HDHOMERUN_TAG_GETSET_VALUE,
    HDHOMERUN_TYPE_GETSET_REQ,
    HDHOMERUN_TYPE_GETSET_RPY,
    fetch_discover,
    fetch_lineup,
    fetch_tuner_status,
    probe_tuner_transcode_support,
    record_tuner_transcode_failure,
    release_hardware_tuner,
    resolve_hostname,
    set_tuner_variable,
    test_tuner_connection,
)

__all__ = [
    "HDHOMERUN_TYPE_GETSET_REQ",
    "HDHOMERUN_TYPE_GETSET_RPY",
    "HDHOMERUN_TAG_GETSET_NAME",
    "HDHOMERUN_TAG_GETSET_VALUE",
    "HDHOMERUN_TAG_ERROR_MESSAGE",
    "HDHOMERUN_CONTROL_PORT",
    "HDHomeRunError",
    "is_tuner_configured",
    "normalize_host",
    "is_dvr_configured",
    "is_dvr_ssh_configured",
    "raw_stream_url",
    "tuner_transcode_url",
    "probe_tuner_transcode_support",
    "record_tuner_transcode_failure",
    "resolve_recording_url",
    "fetch_discover",
    "fetch_lineup",
    "fetch_tuner_status",
    "set_tuner_variable",
    "release_hardware_tuner",
    "resolve_hostname",
    "resolve_account_tier",
    "fetch_full_guide",
    "test_tuner_connection",
    "test_dvr_connection",
    "fetch_dvr_info",
    "test_dvr_ssh_connection",
    "fetch_dvr_ssh_clients",
    "fetch_dvr_recordings",
    "fetch_recording_sizes",
    "fetch_dvr_recording_rules",
    "trigger_dvr_sync",
    "add_recording_rule",
    "delete_dvr_recording",
    "delete_recording_rule",
    "update_recording_rule",
]
