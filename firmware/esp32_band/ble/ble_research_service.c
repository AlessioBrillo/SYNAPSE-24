/**
 * @file ble_research_service.c
 * @brief Synapse Research Service implementation (NimBLE, ESP-IDF 5.x).
 *
 * Design notes:
 *  - No allocation on the hot path: every stream owns a fixed int32 ring.
 *  - `submit()` never blocks. If a notification cannot be sent it is counted in
 *    `dropped_frames`, so the host can detect the hole instead of guessing.
 *  - Frames are encoded by firmware/common/ble/synapse_raw_frame.c, whose
 *    host-parity test pins the wire format byte-for-byte.
 *  - Samples are quantised to fixed engineering units (see
 *    synapse_research_unit_t) so the host needs no runtime calibration
 *    metadata: divide by the same constant documented in this file.
 */

#include <string.h>
#include <math.h>
#include "esp_log.h"
#include "esp_timer.h"
#include "host/ble_hs.h"
#include "host/ble_gatt.h"
#include "host/ble_uuid.h"
#include "host/ble_hs_mbuf.h"
#include "services/gap/ble_svc_gap.h"
#include "services/gatt/ble_svc_gatt.h"

#include "sdkconfig.h"
#include "ble_research_service.h"
#include "synapse_contract_generated.h"
#include "synapse_raw_frame.h"
#include "synapse_power.h"
#include "host/ble_hs_mbuf.h"

static const char *TAG = "SYNAPSE_RESEARCH";

// UUIDs (little-endian) — generated from config/hardware.yaml
// (`metadata.research_service_uuid` and `metadata.research_characteristics`
// for the forearm_hub pod), so the firmware cannot carry a second copy of the
// contract. Regenerate with: uv run python tools/generate_contracts.py
static const ble_uuid128_t RESEARCH_SVC_UUID =
    SYNAPSE_CONTRACT_UUID_RESEARCH_SERVICE_INIT;
static const ble_uuid128_t RESEARCH_CHAR_ECG_UUID =
    SYNAPSE_CONTRACT_UUID_RESEARCH_CHAR_ECG_INIT;
static const ble_uuid128_t RESEARCH_CHAR_PPG_UUID =
    SYNAPSE_CONTRACT_UUID_RESEARCH_CHAR_PPG_INIT;
static const ble_uuid128_t RESEARCH_CHAR_ACC_UUID =
    SYNAPSE_CONTRACT_UUID_RESEARCH_CHAR_ACC_INIT;
static const ble_uuid128_t RESEARCH_CHAR_GYRO_UUID =
    SYNAPSE_CONTRACT_UUID_RESEARCH_CHAR_GYRO_INIT;
static const ble_uuid128_t RESEARCH_CHAR_MAG_UUID =
    SYNAPSE_CONTRACT_UUID_RESEARCH_CHAR_MAG_INIT;
static const ble_uuid128_t RESEARCH_CHAR_SYNC_UUID =
    SYNAPSE_CONTRACT_UUID_RESEARCH_CHAR_SYNC_INIT;
// Power telemetry (INA219): voltage_mv, current_ma, power_mw, battery_pct at 1 Hz.
// Declared in config/hardware.yaml `research_characteristics.power`.
static const ble_uuid128_t RESEARCH_CHAR_POWER_UUID =
    SYNAPSE_CONTRACT_UUID_RESEARCH_CHAR_POWER_INIT;
// The green LED of the MAX30101 (Kit 2.0). Registered in every build; silent without the sensor.
static const ble_uuid128_t RESEARCH_CHAR_PPG_GREEN_UUID =
    SYNAPSE_CONTRACT_UUID_RESEARCH_CHAR_PPG_GREEN_INIT;

// Value handles, filled in by ble_gatts_count_cfg/add_svcs at registration.
static uint16_t s_hdl_ecg;
static uint16_t s_hdl_ppg;
static uint16_t s_hdl_acc;
static uint16_t s_hdl_gyro;
static uint16_t s_hdl_mag;
static uint16_t s_hdl_power;
static uint16_t s_hdl_ppg_green;
static uint16_t s_hdl_sync;

// Clock-sync response staged by the write path and read back by the host.
static uint8_t s_sync_response[SYNAPSE_SYNC_RESPONSE_SIZE];
static bool s_sync_valid;

// Notification staging buffer (one frame at a time).
static uint8_t s_notify_buf[SYNAPSE_RAW_FRAME_MAX_PAYLOAD];

static synapse_research_t s_research = {0};

// Stream indices into s_research.streams[].
enum {
    STREAM_ECG = 0,
    STREAM_PPG = 1,
    STREAM_ACC = 2,
    STREAM_GYRO = 3,
    STREAM_MAG = 4,
    STREAM_POWER = 5,
    STREAM_PPG_GREEN = 6,
    STREAM_COUNT = 7,
};

// ---------------------------------------------------------------------------
// GATT access callbacks
// ---------------------------------------------------------------------------

static int stream_access(uint16_t conn, uint16_t attr, struct ble_gatt_access_ctxt *ctxt, void *arg);

/**
 * Read-after-write clock sync exchange.
 *
 * The host writes [seq][hub_send_us] and immediately reads back
 * [seq][pod_recv_us][pod_send_us]. Solving NTP-style with both directions
 * gives the offset without an external time source.
 */
static int sync_access(uint16_t conn, uint16_t attr, struct ble_gatt_access_ctxt *ctxt, void *arg)
{
    (void)conn;
    (void)attr;
    (void)arg;

    if (ctxt->op == BLE_GATT_ACCESS_OP_READ_CHR) {
        // t3 ("pod_send") is the moment the reply LEAVES, i.e. this read. Stamping it
        // at the write (as before) made it equal to t2, so the host's t4 absorbed the
        // whole write->read gap (a connection interval or more) as asymmetric delay
        // and biased the offset by half of it.
        // GATT access callbacks all run in the NimBLE host task, so this buffer is never
        // touched concurrently by the write below. A read with no request pending
        // returns the zeroed buffer untouched.
        if (s_sync_valid) {
            int64_t send_us = esp_timer_get_time();
            memcpy(s_sync_response + 12, &send_us, sizeof(int64_t));
        }
        int rc = os_mbuf_append(ctxt->om, s_sync_response, sizeof(s_sync_response));
        return rc == 0 ? 0 : BLE_ATT_ERR_INSUFFICIENT_RES;
    }

    if (ctxt->op == BLE_GATT_ACCESS_OP_WRITE_CHR) {
        uint8_t req[SYNAPSE_SYNC_REQUEST_SIZE];
        uint16_t len = 0;
        int rc = ble_hs_mbuf_to_flat(ctxt->om, req, sizeof(req), &len);
        if (rc != 0 || len != SYNAPSE_SYNC_REQUEST_SIZE) {
            return BLE_ATT_ERR_INVALID_ATTR_VALUE_LEN;
        }

        int64_t recv_us = esp_timer_get_time();
        memcpy(s_sync_response, req, sizeof(uint32_t));  // echo the sequence
        memcpy(s_sync_response + 4, &recv_us, sizeof(int64_t));
        // pod_send is filled in by the read that returns this response.
        memcpy(s_sync_response + 12, &recv_us, sizeof(int64_t));
        s_sync_valid = true;
        return 0;
    }

    return BLE_ATT_ERR_UNLIKELY;
}

// ---------------------------------------------------------------------------
// GATT database
// ---------------------------------------------------------------------------

static int stream_access(uint16_t conn, uint16_t attr, struct ble_gatt_access_ctxt *ctxt, void *arg)
{
    // Notify-only characteristics: the value lives in the stream ring, not in
    // the GATT database, so reads are refused rather than faked.
    (void)conn;
    (void)attr;
    (void)ctxt;
    (void)arg;
    return BLE_ATT_ERR_READ_NOT_PERMITTED;
}

static const struct ble_gatt_svc_def research_svcs[] = {
    {
        .type = BLE_GATT_SVC_TYPE_PRIMARY,
        .uuid = &RESEARCH_SVC_UUID.u,
        .characteristics = (struct ble_gatt_chr_def[]){
            {
                .uuid = &RESEARCH_CHAR_ECG_UUID.u,
                .access_cb = stream_access,
                .arg = &s_research.streams[STREAM_ECG],
                .flags = BLE_GATT_CHR_F_NOTIFY,
                .val_handle = &s_hdl_ecg,
            },
            {
                .uuid = &RESEARCH_CHAR_PPG_UUID.u,
                .access_cb = stream_access,
                .arg = &s_research.streams[STREAM_PPG],
                .flags = BLE_GATT_CHR_F_NOTIFY,
                .val_handle = &s_hdl_ppg,
            },
            {
                .uuid = &RESEARCH_CHAR_ACC_UUID.u,
                .access_cb = stream_access,
                .arg = &s_research.streams[STREAM_ACC],
                .flags = BLE_GATT_CHR_F_NOTIFY,
                .val_handle = &s_hdl_acc,
            },
            {
                .uuid = &RESEARCH_CHAR_GYRO_UUID.u,
                .access_cb = stream_access,
                .arg = &s_research.streams[STREAM_GYRO],
                .flags = BLE_GATT_CHR_F_NOTIFY,
                .val_handle = &s_hdl_gyro,
            },
            {
                .uuid = &RESEARCH_CHAR_MAG_UUID.u,
                .access_cb = stream_access,
                .arg = &s_research.streams[STREAM_MAG],
                .flags = BLE_GATT_CHR_F_NOTIFY,
                .val_handle = &s_hdl_mag,
            },
            {
                .uuid = &RESEARCH_CHAR_POWER_UUID.u,
                .access_cb = stream_access,
                .arg = &s_research.streams[STREAM_POWER],
                .flags = BLE_GATT_CHR_F_NOTIFY,
                .val_handle = &s_hdl_power,
            },
            {
                .uuid = &RESEARCH_CHAR_SYNC_UUID.u,
                .access_cb = sync_access,
                .flags = BLE_GATT_CHR_F_READ | BLE_GATT_CHR_F_WRITE,
                .val_handle = &s_hdl_sync,
            },
            {
                .uuid = &RESEARCH_CHAR_PPG_GREEN_UUID.u,
                .access_cb = stream_access,
                .arg = &s_research.streams[STREAM_PPG_GREEN],
                .flags = BLE_GATT_CHR_F_NOTIFY,
                .val_handle = &s_hdl_ppg_green,
            },
            {0},
        },
    },
    {0},
};

// ---------------------------------------------------------------------------
// Stream bookkeeping
// ---------------------------------------------------------------------------

static void init_stream_table(synapse_research_t *r)
{
    // Rates and units follow config/hardware.yaml and the ICM-20948 driver
    // (accel in g, gyro in rad/s, mag in uT) and the AD8232 driver (mV).
    memset(r->streams, 0, sizeof(r->streams));

    // ECG 500 Hz, 1 ch, uV -> a frame every 128 ms (12 B header + 128 B: 1094 B/s, budget 1100).
    r->streams[STREAM_ECG] = (synapse_research_stream_t){
        .stream_id = SYNAPSE_RAW_STREAM_ECG,
        .format = SYNAPSE_RAW_FORMAT_S16,
        .channels = 1,
        .unit_scale = SYNAPSE_RESEARCH_UNIT_UV,
        .flush_at = 64,
    };
    // PPG 50 Hz, 2 ch (red + IR), raw ADC codes -> a frame every 320 ms (438 B/s, budget 450).
    r->streams[STREAM_PPG] = (synapse_research_stream_t){
        .stream_id = SYNAPSE_RAW_STREAM_PPG,
        .format = SYNAPSE_RAW_FORMAT_S32,
        .channels = 2,
        .unit_scale = SYNAPSE_RESEARCH_UNIT_COUNT,
        .flush_at = 16,
    };
    // IMU 50 Hz, 3 ch per sub-stream -> a frame every 640 ms (319 B/s each, budget 320).
    r->streams[STREAM_ACC] = (synapse_research_stream_t){
        .stream_id = SYNAPSE_RAW_STREAM_ACC,
        .format = SYNAPSE_RAW_FORMAT_S16,
        .channels = 3,
        .unit_scale = SYNAPSE_RESEARCH_UNIT_MG,
        .flush_at = 32,
    };
    r->streams[STREAM_GYRO] = (synapse_research_stream_t){
        .stream_id = SYNAPSE_RAW_STREAM_GYRO,
        .format = SYNAPSE_RAW_FORMAT_S16,
        .channels = 3,
        .unit_scale = SYNAPSE_RESEARCH_UNIT_MRAD_S,
        .flush_at = 32,
    };
    r->streams[STREAM_MAG] = (synapse_research_stream_t){
        .stream_id = SYNAPSE_RAW_STREAM_MAG,
        .format = SYNAPSE_RAW_FORMAT_S16,
        .channels = 3,
        .unit_scale = SYNAPSE_RESEARCH_UNIT_CUT,
        .flush_at = 32,
    };
    // Power telemetry 1 Hz, 4 channels (voltage_mv, current_ma, power_mw,
    // battery_pct): one sample per frame, no buffering.
    r->streams[STREAM_POWER] = (synapse_research_stream_t){
        .stream_id = SYNAPSE_RAW_STREAM_POWER,
        .format = SYNAPSE_RAW_FORMAT_S32,
        .channels = 4,
        .unit_scale = SYNAPSE_RESEARCH_UNIT_MILLI,
        .flush_at = 1,
    };
    // Green PPG 50 Hz, 1 ch -> a frame every 640 ms (219 B/s, budget 230).
    r->streams[STREAM_PPG_GREEN] = (synapse_research_stream_t){
        .stream_id = SYNAPSE_RAW_STREAM_PPG_GREEN,
        .format = SYNAPSE_RAW_FORMAT_S32,
        .channels = 1,
        .unit_scale = SYNAPSE_RESEARCH_UNIT_COUNT,
        .flush_at = 32,
    };
    r->stream_count = STREAM_COUNT;
}

/** Resolve the value handle for a stream. */
static uint16_t stream_handle(const synapse_research_stream_t *stream)
{
    if (stream == &s_research.streams[STREAM_ECG]) return s_hdl_ecg;
    if (stream == &s_research.streams[STREAM_PPG]) return s_hdl_ppg;
    if (stream == &s_research.streams[STREAM_ACC]) return s_hdl_acc;
    if (stream == &s_research.streams[STREAM_GYRO]) return s_hdl_gyro;
    if (stream == &s_research.streams[STREAM_MAG]) return s_hdl_mag;
    if (stream == &s_research.streams[STREAM_POWER]) return s_hdl_power;
    if (stream == &s_research.streams[STREAM_PPG_GREEN]) return s_hdl_ppg_green;
    return 0;
}

/** Clamp a float to the int16 range of the frame format. */
static int32_t quantise_s16(float value, float scale)
{
    float scaled = value * scale;
    if (scaled > 32767.0f) scaled = 32767.0f;
    if (scaled < -32768.0f) scaled = -32768.0f;
    return (int32_t)lroundf(scaled);
}

/**
 * @brief Account @p samples lost for @p stream.
 *
 * The loss is carried by the next frame's `dropped` header byte (the byte
 * that used to be a reserved field), so the host learns the magnitude of the
 * hole its sequence-gap detection found. The counter saturates at the header
 * limit: a byte cannot express more than 255 lost samples.
 */
static void research_note_drop(synapse_research_stream_t *stream, uint16_t samples)
{
    uint32_t total = (uint32_t)stream->dropped_pending + (uint32_t)samples;
    stream->dropped_pending = (uint16_t)(total > SYNAPSE_RAW_DROPPED_MAX
                                             ? (uint32_t)SYNAPSE_RAW_DROPPED_MAX
                                             : total);
}

/**
 * A stream buffers samples only while something can drain it: transmitting is on
 * and the host subscribed to THIS stream. Buffering for an unsubscribed stream
 * only filled its ring, and counted every later sample as a link loss.
 * (`connected` is not tested: a subscription dies with the link.)
 */
static bool stream_accepts(const synapse_research_stream_t *stream)
{
    return s_research.transmitting && stream->enabled;
}

/**
 * Samples of @p stream were lost upstream of this service (@p lost of them, just before the
 * sample being submitted). Send what is already buffered first, so the hole sits on a frame
 * boundary: the frame that follows starts at the first surviving sample's own stamp and
 * carries `dropped`, instead of the host spacing it at the stream period right after the
 * samples before the hole. If the link refuses that flush the loss is still counted.
 */
static void note_upstream_loss(synapse_research_t *r, synapse_research_stream_t *stream,
                               uint16_t lost);

/** Append one 3-axis sample to its own stream, with its own bound.
 *  Returns true when the sample was lost to a full ring. */
static bool imu_push(synapse_research_stream_t *s, int64_t now_us, float x, float y, float z,
                     float unit)
{
    if (!stream_accepts(s)) {
        return false;
    }
    if (s->pending >= SYNAPSE_RESEARCH_RING_DEPTH) {
        research_note_drop(s, 1u);
        return true;
    }
    if (s->pending == 0) {
        s->first_ts_us = now_us;
    }
    s->ts_ring[s->pending] = (uint32_t)now_us;
    s->ring[s->pending * 3 + 0] = quantise_s16(x, unit);
    s->ring[s->pending * 3 + 1] = quantise_s16(y, unit);
    s->ring[s->pending * 3 + 2] = quantise_s16(z, unit);
    s->pending++;
    return false;
}

/**
 * Values one notification may carry for @p stream at the NEGOTIATED MTU.
 *
 * The 244-byte payload belongs to a 247-byte MTU; sizing the frames from it
 * regardless of the actual link meant that a host that negotiates the default
 * 23 dropped or truncated every frame. The budget is what the link carries:
 * usable payload = MTU - 3 (ATT header) - 12 (frame header), in *values*
 * (channel-minor), rounded DOWN to whole samples of this stream and capped by
 * the absolute wire limit of the format.
 *
 * 0 means this MTU cannot carry even one whole sample of the stream (POWER
 * needs MTU 31: 12 header + 3 ATT + 16 for its 4-channel int32 sample). The
 * stream then stays queued, the ring fills, and the overflow counter counts
 * it rather than sending a frame nobody negotiated for.
 */
static uint16_t stream_mtu_values(const synapse_research_t *r,
                                  const synapse_research_stream_t *stream)
{
    if (r->mtu < SYNAPSE_RAW_FRAME_HEADER_SIZE + 3u) {
        return 0;
    }
    size_t channels = stream->channels ? stream->channels : 1;
    size_t size = synapse_raw_format_size(stream->format);
    uint16_t usable = (uint16_t)(r->mtu - 3u - SYNAPSE_RAW_FRAME_HEADER_SIZE);
    uint16_t values = (uint16_t)(usable / size);
    values = (uint16_t)(values - values % channels);  // whole samples only
    uint16_t limit = synapse_raw_max_samples(stream->format);
    if (limit != 0u && values > limit) {
        values = limit;
    }
    return values;
}

/** Emit frames for @p stream until the ring is drained, the tick budget is
 *  spent, or a notification the stack refuses frees us to stop. */
/* The link, subscription and control callbacks run in the NimBLE host task; the producers
 * (submit, submit_power) run in the application tasks. The callbacks used to clear the ring
 * state themselves while a producer could be inside flush_stream. They now post a request,
 * and the producer applies it at its next entry, in its own context. */
static void request_reset(synapse_research_stream_t *s, uint8_t bits)
{
    __atomic_fetch_or(&s->reset_req, bits, __ATOMIC_SEQ_CST);
}

static void apply_resets(synapse_research_t *r)
{
    for (size_t i = 0; i < r->stream_count; i++) {
        synapse_research_stream_t *s = &r->streams[i];
        const uint8_t bits = __atomic_exchange_n(&s->reset_req, 0, __ATOMIC_SEQ_CST);
        if (bits & SYNAPSE_RESEARCH_RESET_PENDING) {
            s->pending = 0;
        }
        if (bits & SYNAPSE_RESEARCH_RESET_SEQUENCE) {
            s->sequence = 0;
            /* The wrap witness compares against the previous frame of THIS link: a frame
             * sent before the reconnect must not make the first frame after it look like
             * a counter wrap. */
            s->has_flushed = false;
            s->last_flushed_ts_low = 0;
        }
        if (bits & SYNAPSE_RESEARCH_RESET_DROPPED) {
            /* The sequence restarts at 0 on the next connect, so the loss counter restarts
             * with it: a stale count would be reported as a loss the new host never
             * suffered. */
            s->dropped_pending = 0;
        }
    }
}

static void flush_stream(synapse_research_t *r, synapse_research_stream_t *stream)
{
    if (!r->transmitting || !stream->enabled || stream->pending == 0) {
        return;
    }
    if (r->conn_handle == BLE_HS_CONN_HANDLE_NONE) {
        return;
    }

    size_t channels = stream->channels ? stream->channels : 1;
    size_t size = synapse_raw_format_size(stream->format);

    /* The wire codec's sample_count counts VALUES (channel-minor), not
     * physical samples: PPG red+IR is one sample but two values, the IMU
     * sub-streams one sample but three. Counting physical samples here made
     * the host decoder read only 1/channels of every multi-channel frame —
     * the C<->Python parity tests never caught it because they exercise the
     * codec directly, and only ECG (1 channel) was unaffected on the wire. */
    uint16_t frame_values = stream_mtu_values(r, stream);
    if (frame_values == 0u) {
        return;  // the negotiated MTU cannot carry one whole sample
    }
    uint16_t frame_samples = (uint16_t)(frame_values / channels);

    // Widen the int32 ring into the wire format's fixed-width samples.
    uint8_t staging[SYNAPSE_RAW_FRAME_MAX_PAYLOAD];

    /* Drain frame by frame instead of sizing each notification by the
     * 244-byte assumption: flush_at is a LATENCY cap (how long a sample may
     * wait), the negotiated MTU decides how many samples fit per frame. */
    for (uint16_t frames_this_tick = 0;
         stream->pending != 0u && frames_this_tick < SYNAPSE_RESEARCH_MAX_FRAMES_PER_TICK;
         frames_this_tick++) {

        if (frame_samples == 0u) {
            break;  // defensive: stream_mtu_values keeps this > 0
        }
        uint16_t samples = (stream->pending < frame_samples) ? stream->pending : frame_samples;
        uint16_t count = (uint16_t)(samples * channels);

        for (uint16_t i = 0; i < count; i++) {
            int32_t value = stream->ring[i];
            memcpy(staging + (size_t)i * size, &value, size);
        }

        uint32_t ts_low = stream->ts_ring[0];
        uint8_t flags = 0;
        // Wrap witness: the frame's low-32 timestamp stepping backwards against
        // the previous frame of THIS stream that actually left the pod. The old
        // comparison against a 71.6-minute-old last_sample_us buffer could
        // never fire — dead flag. Moving it into the transmitted branch also
        // keeps the witness aligned with the sequence every host can see.
        if (stream->has_flushed && ts_low < stream->last_flushed_ts_low) {
            flags |= SYNAPSE_RAW_FLAG_TS_EPOCH_WRAPPED;
        }
        // A model must not travel as a measurement: the host refuses a G1
        // power row whose POWER frame has this bit set.
        if (stream->stream_id == SYNAPSE_RAW_STREAM_POWER && synapse_power_is_model()) {
            flags |= SYNAPSE_RAW_FLAG_POWER_IS_MODEL;
        }
        // The sequence restarted with this link (apply_resets): say so, or the host reads the
        // step back as late frames or a reboot. has_flushed is cleared exactly there.
        if (!stream->has_flushed) {
            flags |= SYNAPSE_RAW_FLAG_LINK_START;
        }

        /* Loss since the previous transmitted frame travels in this frame's
         * `dropped` byte (the byte that used to be reserved): the host learns
         * how much data it will never see, not only that something is missing. */
        uint8_t dropped = (stream->dropped_pending > SYNAPSE_RAW_DROPPED_MAX)
                              ? (uint8_t)SYNAPSE_RAW_DROPPED_MAX
                              : (uint8_t)stream->dropped_pending;

        /* The sequence number advances only when the stack ACCEPTS the frame
         * (below). A refused attempt keeps its samples queued and retries with
         * the same number, so a hole in the host's sequence means a frame that
         * left the pod and never arrived; data the pod had to discard is the
         * `dropped` byte's business. Burning the number at build time made a
         * refusal that the next tick repairs look like a loss. */
        uint16_t sequence = stream->sequence;

        int rc = synapse_raw_frame_encode(
            stream->stream_id,
            sequence,
            ts_low,
            flags,
            dropped,
            stream->format,
            staging,
            (uint8_t)count,
            s_notify_buf,
            sizeof(s_notify_buf));

        if (rc != SYNAPSE_RAW_OK) {
            r->dropped_frames++;
            // Deterministic failure (the payload does not depend on the link):
            // report the samples as lost, then consume them so the ring keeps
            // flowing instead of retrying a frame that can never encode.
            research_note_drop(stream, samples);
            ESP_LOGW(TAG, "encode failed for stream 0x%02x: %s", stream->stream_id,
                     synapse_raw_status_str(rc));
        } else {
            /* The frame carries `count` VALUES, so its length is the header plus
             * count * size bytes. Multiplying by the channel count again (the
             * old code did) doubled or quadrupled the length of every
             * multi-channel frame: the notification carried stale bytes of the
             * static buffer and, when the ring backed up, read past it. */
            size_t frame_len = SYNAPSE_RAW_FRAME_HEADER_SIZE + (size_t)count * size;
            struct os_mbuf *om = ble_hs_mbuf_from_flat(s_notify_buf, (uint16_t)frame_len);
            if (om == NULL) {
                r->dropped_frames++;
                // Transient (no mbuf for the notification): the samples are NOT
                // lost — they stay queued and a later tick retries with the same
                // sequence number, so they must NOT travel in the `dropped` byte.
                break;
            } else if (ble_gatts_notify_custom(r->conn_handle, stream_handle(stream), om) != 0) {
                r->dropped_frames++;
                /* No free here: ble_gatts_notify_custom CONSUMES the mbuf
                 * regardless of outcome ("consumes the supplied mbuf
                 * regardless of the outcome", host/ble_gatt.h). Freeing it
                 * again double-freed the chain and corrupted the heap on
                 * every refused notification; the host glue poisons the
                 * mbuf to prove its absence. */
                /* Also transient: a saturated queue mid-connection-event eats
                 * the frame but not the data. Nothing is consumed: the samples
                 * and the sequence number ride the next tick. */
                break;
            } else {
                /* Accepted by the stack: consume the sequence number, advance
                 * the wrap witness and clear the loss byte — the loss it
                 * carried has reached the host. */
                stream->sequence++;
                stream->last_flushed_ts_low = ts_low;
                stream->has_flushed = true;
                stream->dropped_pending = 0;
            }
        }

        /* Consume exactly what the frame carried: values from `ring`, and the
         * per-sample stamps from `ts_ring`, so the NEXT frame's stamp is the
         * stamp of its own oldest sample. The old code replied with
         * `first_ts_us = r->last_sample_us`, which disagreed with both. */
        uint16_t remaining = (uint16_t)(stream->pending - samples);
        if (remaining > 0u) {
            memmove(stream->ring, &stream->ring[count], (size_t)remaining * channels * sizeof(int32_t));
            memmove(stream->ts_ring, &stream->ts_ring[samples], (size_t)remaining * sizeof(uint32_t));
            stream->first_ts_us = (int64_t)stream->ts_ring[0];
        }
        stream->pending = remaining;
    }
}

static void note_upstream_loss(synapse_research_t *r, synapse_research_stream_t *stream,
                               uint16_t lost)
{
    if (lost == 0u || !stream_accepts(stream)) {
        return;
    }
    if (stream->pending != 0u) {
        flush_stream(r, stream);
    }
    research_note_drop(stream, lost);
}

// ---------------------------------------------------------------------------
// Public API
// ---------------------------------------------------------------------------

esp_err_t synapse_research_service_init(void)
{
    if (s_research.initialized) {
        return ESP_OK;
    }

    memset(&s_research, 0, sizeof(s_research));
    s_research.conn_handle = BLE_HS_CONN_HANDLE_NONE;
    init_stream_table(&s_research);
    // The service exists to transmit: leave it armed so a disabled default can
    // never again mean "the pod streams nothing and nothing complains". The
    // remaining preconditions are connect + per-stream subscription, wired in
    // ble_gatt_server.c and proven by tests/test_research_service_host.py.
    s_research.transmitting = true;

    int rc = ble_gatts_count_cfg(research_svcs);
    if (rc != 0) {
        ESP_LOGE(TAG, "ble_gatts_count_cfg failed: %d", rc);
        return ESP_FAIL;
    }
    rc = ble_gatts_add_svcs(research_svcs);
    if (rc != 0) {
        ESP_LOGE(TAG, "ble_gatts_add_svcs failed: %d", rc);
        return ESP_FAIL;
    }

    s_research.initialized = true;
    ESP_LOGI(TAG, "research service registered (%zu streams, raw samples only)",
             s_research.stream_count);
    return ESP_OK;
}

void synapse_research_service_submit(const sensor_sample_t *sample)
{
    if (sample == NULL || !s_research.initialized) {
        return;
    }
    apply_resets(&s_research);

    if ((size_t)sample->type >= sizeof(s_research.last_sample_us) / sizeof(s_research.last_sample_us[0])) {
        return;
    }
    int64_t now_us = sample->timestamp_us;
    int64_t *last_us = &s_research.last_sample_us[sample->type];
    if (now_us < *last_us) {
        s_research.stale_samples++;  // esp_timer is monotonic: this sensor went backwards
        return;
    }
    // The counter is shared by every stream: count a wrap when the newest timestamp
    // of ANY stream crosses a 2^32 boundary, so ECG+PPG+IMU crossing it is one wrap.
    if (now_us > s_research.newest_sample_us) {
        s_research.epoch_wraps += (uint32_t)((now_us >> 32) - (s_research.newest_sample_us >> 32));
        s_research.newest_sample_us = now_us;
    }
    *last_us = now_us;

    // Samples lost before reaching us show up as a hole in the sensor's own sequence. A stale
    // sample returned above without moving next_sequence, so it is counted here by the next
    // sample. Only a forward gap below half the range is a loss: a repeated or restarted
    // sequence (scheduler restart) just resynchronises.
    uint16_t lost = 0;
    if (s_research.sequence_valid[sample->type]) {
        uint16_t gap = (uint16_t)(sample->sequence - s_research.next_sequence[sample->type]);
        if (gap != 0u && gap < 0x8000u) {
            lost = gap;
            s_research.upstream_lost += gap;
        }
    }
    s_research.sequence_valid[sample->type] = true;
    s_research.next_sequence[sample->type] = (uint16_t)(sample->sequence + 1u);

    switch (sample->type) {
    case SENSOR_TYPE_ECG: {
        synapse_research_stream_t *s = &s_research.streams[STREAM_ECG];
        if (!stream_accepts(s)) {
            break;
        }
        note_upstream_loss(&s_research, s, lost);
        if (s->pending < SYNAPSE_RESEARCH_RING_DEPTH) {
            if (s->pending == 0) {
                s->first_ts_us = now_us;
            }
            // The stamp travels with the sample: a partial flush frames the
            // next block at ts_ring[n] instead of reconstructing a stamp from
            // the stream period (the old `first_ts_us = last_sample_us` did,
            // and it contradicted the header's own contract).
            s->ts_ring[s->pending] = (uint32_t)now_us;
            s->ring[s->pending++] = quantise_s16(sample->data.ecg.voltage_mv,
                                                 (float)SYNAPSE_RESEARCH_UNIT_UV);
        } else {
            // Ring full: a notification could not be emitted (BLE budget).
            // The host's sequence-gap check will NOT see this, so count it
            // for the bench diagnostics instead of losing it silently, and
            // report its magnitude in the next frame's `dropped` byte.
            s_research.ring_overflow++;
            research_note_drop(s, 1u);
        }
        break;
    }
    case SENSOR_TYPE_PPG: {
#if defined(CONFIG_SYNAPSE_KIT2)
        // Its own stream with its own subscription: handled first, the red/IR path below may break out.
        synapse_research_stream_t *g = &s_research.streams[STREAM_PPG_GREEN];
        if (stream_accepts(g)) {
            note_upstream_loss(&s_research, g, lost);
            if (g->pending < SYNAPSE_RESEARCH_RING_DEPTH) {
                if (g->pending == 0) {
                    g->first_ts_us = now_us;
                }
                g->ts_ring[g->pending] = (uint32_t)now_us;
                g->ring[g->pending++] = (int32_t)lroundf(sample->data.ppg.green);
            } else {
                s_research.ring_overflow++;
                research_note_drop(g, 1u);
            }
        }
#endif
        synapse_research_stream_t *s = &s_research.streams[STREAM_PPG];
        if (!stream_accepts(s)) {
            break;
        }
        note_upstream_loss(&s_research, s, lost);
        if (s->pending < SYNAPSE_RESEARCH_RING_DEPTH) {
            if (s->pending == 0) {
                s->first_ts_us = now_us;
            }
            s->ts_ring[s->pending] = (uint32_t)now_us;
            s->ring[s->pending * 2 + 0] = (int32_t)lroundf(sample->data.ppg.red);
            s->ring[s->pending * 2 + 1] = (int32_t)lroundf(sample->data.ppg.ir);
            s->pending++;
        } else {
            s_research.ring_overflow++;
            research_note_drop(s, 1u);
        }
        break;
    }
    case SENSOR_TYPE_IMU: {
        // The three IMU streams are subscribed independently, so each one keeps its
        // own fill count: bounding only the accelerometer let gyro/mag run past
        // their rings whenever a host took acc alone. ICM-20948 driver reports
        // g / rad/s / uT (see imu_icm20948.cpp).
        // `|` and not `||`: all three streams must be pushed. One IMU sample is one
        // loss for the shared counter however many of its streams overflowed.
        note_upstream_loss(&s_research, &s_research.streams[STREAM_ACC], lost);
        note_upstream_loss(&s_research, &s_research.streams[STREAM_GYRO], lost);
#if !defined(CONFIG_SYNAPSE_KIT2)  // the ICM-42688-P has no magnetometer: silence, never zeros
        note_upstream_loss(&s_research, &s_research.streams[STREAM_MAG], lost);
#endif
        bool overflowed = imu_push(&s_research.streams[STREAM_ACC], now_us, sample->data.imu.ax,
                             sample->data.imu.ay, sample->data.imu.az,
                             (float)SYNAPSE_RESEARCH_UNIT_MG);
        overflowed |= imu_push(&s_research.streams[STREAM_GYRO], now_us, sample->data.imu.gx,
                         sample->data.imu.gy, sample->data.imu.gz,
                         (float)SYNAPSE_RESEARCH_UNIT_MRAD_S);
#if !defined(CONFIG_SYNAPSE_KIT2)
        overflowed |= imu_push(&s_research.streams[STREAM_MAG], now_us, sample->data.imu.mx,
                         sample->data.imu.my, sample->data.imu.mz,
                         (float)SYNAPSE_RESEARCH_UNIT_CUT);
#endif
        if (overflowed) {
            s_research.ring_overflow++;
        }
        break;
    }
    default:
        return;
    }

    for (size_t i = 0; i < s_research.stream_count; i++) {
        synapse_research_stream_t *s = &s_research.streams[i];
        if (s->pending >= s->flush_at) {
            flush_stream(&s_research, s);
        }
    }
}

void synapse_research_service_submit_power(float voltage_mv, float current_ma, float battery_pct)
{
    if (!s_research.initialized) {
        return;
    }
    apply_resets(&s_research);

    synapse_research_stream_t *s = &s_research.streams[STREAM_POWER];
    // Nothing can leave the pod without a link, transmitting on, and a
    // subscriber. When any of those is missing, drop the 1 Hz sample into the
    // counter instead of parking it in `pending`, where it would block every
    // later sample with "a sample is still unflushed" and make the first
    // seconds after subscription look like data loss.
    if (!s_research.transmitting || !s->enabled) {
        s_research.power_dropped++;
        return;
    }
    if (s->pending != 0) {
        s_research.power_dropped++;  // 1 Hz: previous frame still unflushed
        return;
    }
    int64_t now_us = esp_timer_get_time();
    s->first_ts_us = now_us;
    s->ts_ring[0] = (uint32_t)now_us;
    // Four channels in one frame: voltage_mv, current_ma, power_mw,
    // battery_pct. Power is derived here rather than sent separately so the
    // host's energy accounting is one multiplication, not three fields to
    // reconcile. The ring carries up to RING_DEPTH * 3 int32 values, and a
    // single 4-channel sample fits well inside that.
    float power_mw = voltage_mv * current_ma / 1000.0f;
    s->ring[0] = quantise_s16(voltage_mv, (float)SYNAPSE_RESEARCH_UNIT_MILLI);
    s->ring[1] = quantise_s16(current_ma, (float)SYNAPSE_RESEARCH_UNIT_MILLI);
    s->ring[2] = quantise_s16(power_mw, (float)SYNAPSE_RESEARCH_UNIT_MILLI);
    s->ring[3] = quantise_s16(battery_pct, (float)SYNAPSE_RESEARCH_UNIT_MILLI);
    s->pending = 1;

    flush_stream(&s_research, s);
}

esp_err_t synapse_research_service_set_transmitting(bool enable)
{
    s_research.transmitting = enable;
    if (!enable) {
        for (size_t i = 0; i < s_research.stream_count; i++) {
            request_reset(&s_research.streams[i], SYNAPSE_RESEARCH_RESET_PENDING);
        }
    }
    ESP_LOGI(TAG, "raw transmission %s", enable ? "enabled" : "disabled");
    return ESP_OK;
}

void synapse_research_service_on_connect(uint16_t conn_handle)
{
    s_research.connected = true;
    s_research.conn_handle = conn_handle;
    s_research.mtu = 23;
    for (size_t i = 0; i < s_research.stream_count; i++) {
        request_reset(&s_research.streams[i],
                      SYNAPSE_RESEARCH_RESET_PENDING | SYNAPSE_RESEARCH_RESET_SEQUENCE |
                          SYNAPSE_RESEARCH_RESET_DROPPED);
    }
    ESP_LOGI(TAG, "connected (handle %u)", conn_handle);
}

void synapse_research_service_on_disconnect(void)
{
    s_research.connected = false;
    s_research.conn_handle = BLE_HS_CONN_HANDLE_NONE;
    for (size_t i = 0; i < s_research.stream_count; i++) {
        // Subscriptions die with the link: pending samples are stale, and the host must
        // re-subscribe before anything streams again.
        s_research.streams[i].enabled = false;
        request_reset(&s_research.streams[i],
                      SYNAPSE_RESEARCH_RESET_PENDING | SYNAPSE_RESEARCH_RESET_DROPPED);
    }
    ESP_LOGI(TAG, "disconnected");
}

uint16_t synapse_research_service_get_mtu(void)
{
    return s_research.connected ? s_research.mtu : 0;
}

uint32_t synapse_research_service_dropped_frames(void)
{
    return s_research.dropped_frames;
}

void synapse_research_service_set_stream_enabled(uint8_t stream_id, bool enabled)
{
    if (!s_research.initialized) {
        return;
    }
    for (size_t i = 0; i < s_research.stream_count; i++) {
        synapse_research_stream_t *s = &s_research.streams[i];
        if (s->stream_id == stream_id) {
            s->enabled = enabled;
            if (!enabled) {
                // Drop the pending buffer: stale samples must not be flushed as
                // soon as the host re-subscribes.
                request_reset(s, SYNAPSE_RESEARCH_RESET_PENDING);
            }
            ESP_LOGI(TAG, "stream 0x%02x %s", stream_id,
                     enabled ? "enabled (subscribed)" : "disabled");
            return;
        }
    }
    ESP_LOGW(TAG, "stream 0x%02x not found in the stream table", stream_id);
}

void synapse_research_service_handle_subscribe(uint16_t attr_handle, bool notify)
{
    if (!s_research.initialized) {
        return;
    }
    for (size_t i = 0; i < s_research.stream_count; i++) {
        synapse_research_stream_t *s = &s_research.streams[i];
        uint16_t handle = stream_handle(s);
        if (handle != 0 && handle == attr_handle) {
            synapse_research_service_set_stream_enabled(s->stream_id, notify);
            return;
        }
    }
    // Handles outside the research service (feature stream, provisioning) are
    // not ours: ignore them.
}

void synapse_research_service_set_mtu(uint16_t mtu)
{
    s_research.mtu = mtu;
    ESP_LOGI(TAG, "negotiated ATT MTU: %u bytes", mtu);
    /* The negotiated value is now a first-class input of the framing: a host
     * that negotiates the default 23 gets FRAME-SIZE adaptation, not silent
     * truncation. Per-stream floors: ECG/IMU (S16) need MTU 17/21, PPG (S32,
     * 2 ch) 23, POWER (S32, 4 ch) 31 — a stream below its floor cannot emit
     * ONE sample, so the host sees a permanent hole rather than pretending. */
    if (mtu < SYNAPSE_RESEARCH_MIN_MTU) {
        ESP_LOGE(TAG, "ATT MTU %u below the research-service floor: PPG needs 23, "
                      "POWER (4ch int32, 1 Hz) needs 31; the host gate refuses an "
                      "MTU below 115 (500 Hz ECG budget)", mtu);
    }
}

uint32_t synapse_research_service_ring_overflow(void)
{
    return s_research.ring_overflow;
}

uint32_t synapse_research_service_epoch_wraps(void)
{
    return s_research.epoch_wraps;
}

uint32_t synapse_research_service_stale_samples(void)
{
    return s_research.stale_samples;
}

uint32_t synapse_research_service_upstream_lost(void)
{
    return s_research.upstream_lost;
}

uint32_t synapse_research_service_power_dropped(void)
{
    return s_research.power_dropped;
}

void synapse_research_service_reset_counters(void)
{
    s_research.dropped_frames = 0;
    s_research.ring_overflow = 0;
    s_research.power_dropped = 0;
    s_research.stale_samples = 0;
    // The per-sensor monotonic witnesses restart with the counters (bench / new
    // session): a clock restarted from zero must not read as "going backwards".
    s_research.epoch_wraps = 0;
    s_research.newest_sample_us = 0;
    s_research.upstream_lost = 0;
    for (size_t i = 0; i < sizeof(s_research.last_sample_us) / sizeof(s_research.last_sample_us[0]); i++) {
        s_research.last_sample_us[i] = 0;
        s_research.sequence_valid[i] = false;
        s_research.next_sequence[i] = 0;
    }
}
