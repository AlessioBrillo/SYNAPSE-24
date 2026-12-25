/**
 * @file ble_research_service.h
 * @brief Synapse Research Service — raw sample streaming over BLE GATT.
 *
 * This is the dataset path, and it is intentionally separate from the consumer
 * "feature stream" in ble_gatt_server.h.
 *
 * What it does: streams raw sensor samples (ECG/PPG/ACC/GYRO/MAG/TEMP) as
 * notifications, each frame carrying the pod's own microsecond timestamp, plus
 * a clock-sync characteristic the host writes to and reads back to estimate
 * offset and drift against the hub clock (Architecture.md §92).
 *
 * What it deliberately does NOT do: compute features. SQI, MAP, HRV and fusion
 * stay on the host, so the recorded XDF dataset is complete and independently
 * re-analysable, and the pod spends no power redoing work the host will redo
 * anyway (Architecture.md §55-62).
 *
 * Contract:
 *   - config/hardware.yaml   (pod metadata `research_characteristics`, `raw_frame`)
 *   - firmware/common/ble/synapse_raw_frame.[ch]  (wire format, host-parity tested)
 *   - src/synapse24/hardware/raw_codec.py          (host decoder)
 * tools/check_contract.py rejects any UUID or stream-id drift between them.
 *
 * Loss reporting: the per-stream sequence number advances only when the BLE
 * stack accepts the notification; a refused frame is retried with the same
 * number, so a hole is a frame lost after the stack took it. Samples the pod
 * had to discard travel in the frame header's `dropped` byte.
 */

#ifndef SYNAPSE_BLE_RESEARCH_SERVICE_H
#define SYNAPSE_BLE_RESEARCH_SERVICE_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "esp_err.h"
#include "sensor_scheduler.h"
#include "synapse_raw_frame.h"

#ifdef __cplusplus
extern "C" {
#endif

/**
 * Clock sync protocol (NTP-style read-after-write exchange).
 *
 * The host writes a request, then reads the response, which the pod fills in
 * with its own receive/send timestamps:
 *   request : [uint32 seq][int64 hub_send_us]                     (12 bytes)
 *   response: [uint32 seq][int64 pod_recv_us][int64 pod_send_us]  (20 bytes)
 *
 * The 32-bit device microsecond counter wraps every ~4295 s. The service tracks
 * the wrap count so the host can rebuild a monotonic 64-bit timeline, and
 * reports it via SYNAPSE_RAW_FLAG_TS_EPOCH_WRAPPED on the next frame.
 */
#define SYNAPSE_SYNC_REQUEST_SIZE 12u
#define SYNAPSE_SYNC_RESPONSE_SIZE 20u

/** How long a stream keeps its samples while the link takes nothing. The link is declared lost
 *  after 4 s (supervision_timeout_ms in config/hardware.yaml): a radio that stands still for less than
 *  that must cost no data, so every ring outlasts it. The rates are the contract's, so a build that
 *  samples faster holds proportionally less. Cost: about 41 kB of internal RAM
 *  (tests/test_firmware_s3_time_and_loss.py holds the numbers to the contract). */
#define SYNAPSE_RESEARCH_HOLD_S 5u
#define SYNAPSE_RESEARCH_ECG_DEPTH (500u * SYNAPSE_RESEARCH_HOLD_S)
#define SYNAPSE_RESEARCH_SLOW_DEPTH (50u * SYNAPSE_RESEARCH_HOLD_S) /**< PPG and IMU streams */

/** Frames flush_stream may emit in one submit tick. The loop drains the ring
 *  frame by frame, sized by the negotiated MTU: at MTU 23 an ECG flush of 50
 *  samples takes 13 frames, at MTU 115 one. The cap keeps a hostile MTU from
 *  monopolising the sensor task, and the leftover state is queued state (the
 *  ring), never a silent loss: the counters keep counting. */
#define SYNAPSE_RESEARCH_MAX_FRAMES_PER_TICK 16u

/** Per-stream hard MTU floor: header 12 + ATT 3 + one whole sample.  (PPG's
 *  S32 2-channel sample = 8 B; POWER's 4-channel sample = 16 B.)
 *  The THROUGHPUT floor the host enforces (115) is above this: these floor is
 *  about "a frame is physically impossible", not about the ECG sample rate. */
#define SYNAPSE_RESEARCH_MIN_MTU 23u

/** Unit scaling applied before quantising to the frame format. Values are
 *  physical quantities scaled so that 1 LSB is a fixed engineering unit; the
 *  host divides by the same constant. */
typedef enum {
    SYNAPSE_RESEARCH_UNIT_UV = 1000,      /**< microvolts   (ECG, from mV)   */
    SYNAPSE_RESEARCH_UNIT_MG = 1000,      /**< millig       (ACC, from g)    */
    SYNAPSE_RESEARCH_UNIT_MRAD_S = 1000,  /**< millirad/s   (GYRO, rad/s)    */
    SYNAPSE_RESEARCH_UNIT_CUT = 100,      /**< 0.01 uT      (MAG, from uT)   */
    SYNAPSE_RESEARCH_UNIT_COUNT = 1,      /**< raw ADC code (PPG)            */
    SYNAPSE_RESEARCH_UNIT_MILLI = 1,      /**< mV, mA, mW, % (POWER)         */
} synapse_research_unit_t;

/** Per-stream runtime state. */
typedef struct {
    uint8_t stream_id;      /**< synapse_raw_stream_t                       */
    uint8_t format;         /**< synapse_raw_format_t                       */
    uint8_t channels;       /**< channels interleaved per sample            */
    uint16_t unit_scale;    /**< float -> int multiplier (see unit enum);   *
                             *  16-bit because the scale reaches 1000, which*
                             *  would silently truncate to 232 in a uint8_t */
    bool enabled;           /**< host notified + subscribed                 */
    uint16_t sequence;      /**< wrapping 16-bit frame sequence             */
    uint16_t pending;       /**< buffered samples not yet framed            */
    uint16_t flush_at;      /**< emit a frame once pending reaches this     */
    uint16_t dropped_pending; /**< samples lost since the last BUFFERED one: the *
                               *  next sample takes them into lost_ring         */
    uint16_t capacity;      /**< samples the three rings below hold          */
    int32_t *ring;          /**< capacity x channels values                  */
    /* Low 32 bits of the device timestamp of EACH buffered sample, in the
     * same order as `ring`. The frame stamp is ts_ring[0]; flushing n of m
     * samples advances to ts_ring[n] next, so a partial flush never has to
     * *reconstruct* a timestamp by multiplying a rate back: spacing changes
     * with queue-at-BLE jitter, per-sample stamps do not. */
    uint32_t *ts_ring;
    /* Samples lost just before each buffered one (saturated at 255). A frame never spans such a
     * hole: the host spaces the samples of a frame by the stream period, so everything after the
     * hole would get a time that is too early. */
    uint8_t *lost_ring;
    uint32_t last_flushed_ts_low; /**< low 32 bits of the previous frame's    *
                                  *  first timestamp: the wrap witness        */
    bool has_flushed;       /**< at least one frame emitted for this stream  */
    /* Reset requests posted by the NimBLE host task (link, subscription and control callbacks)
     * and applied by the producer at its next entry: the host task never touches the ring
     * state a producer may be in the middle of using. Access with the __atomic builtins. */
    volatile uint8_t reset_req;
} synapse_research_stream_t;

#define SYNAPSE_RESEARCH_RESET_PENDING  0x01u /**< drop the buffered samples          */
#define SYNAPSE_RESEARCH_RESET_SEQUENCE 0x02u /**< sequence and wrap witness restart   */
#define SYNAPSE_RESEARCH_RESET_DROPPED  0x04u /**< forget the loss carried by the next frame */

/** Module state (single instance, owned by this translation unit). */
typedef struct {
    bool initialized;
    bool connected;
    bool transmitting;
    uint16_t conn_handle;
    uint16_t mtu;
    uint32_t epoch_wraps;              /**< 32-bit ts counter wrap count       */
    /* Newest accepted timestamp PER sensor type: the sensors are drained one
     * after the other, so a PPG/IMU sample stamped inside the same batch as a
     * later ECG sample is older than "the last sample of any stream" without
     * being stale. Only a sample older than its own stream's last is stale. */
    int64_t last_sample_us[4];
    /* The scheduler numbers every sample of a sensor before it can be lost (full ring, full
     * queue, PPG FIFO overflow, stale), so a hole in `sequence` is data that never reached
     * this service. It is turned into the frame's `dropped` byte; without this the frame
     * sequence stayed contiguous and the host laid every later sample on the wrong time. */
    uint16_t next_sequence[4];         /**< sequence expected from the next sample of a sensor */
    bool sequence_valid[4];            /**< next_sequence is meaningful (a first sample was seen) */
    uint32_t upstream_lost;            /**< samples lost before this service (sequence holes) */
    uint32_t stale_samples;            /**< samples older than their own stream's last */
    int64_t newest_sample_us;          /**< newest timestamp of any stream: counts each wrap once */
    synapse_research_stream_t streams[8];
    size_t stream_count;
    uint32_t dropped_frames;           /**< notifications the stack refused    */
    uint32_t ring_overflow;            /**< samples dropped on a full ring;    *
                                      *  invisible to the host sequence-gap   *
                                      *  check, so they are counted, not     *
                                      *  silently discarded                  */
    uint32_t power_dropped;            /**< 1 Hz telemetry samples skipped     */
} synapse_research_t;

/**
 * @brief Register the research service with the NimBLE host.
 *
 * Call after the BLE stack is up and before advertising starts. Idempotent.
 *
 * @return ESP_OK on success.
 */
esp_err_t synapse_research_service_init(void);

/**
 * @brief Feed one scheduler sample into the research stream buffers.
 *
 * Runs in the sensor task context, so it must stay allocation-free and cheap.
 * Emits a notification when a stream's flush threshold is reached.
 *
 * @param sample Sample produced by firmware/common scheduler drivers.
 */
void synapse_research_service_submit(const sensor_sample_t *sample);

/**
 * @brief Submit one power-telemetry sample (INA219) as a raw frame.
 *
 * The energy budget is a functional requirement (Architecture.md §55-62): a
 * bench PSU measurement is a one-off calibration, not the per-session
 * consumption the 24-hour feasibility claim rests on. At 1 Hz with four
 * channels the sample fits in one frame, so it bypasses the scheduler ring
 * rather than borrowing the ECG/PPG/IMU queues.
 *
 * Runs in the power task context: allocation-free.
 *
 * @param voltage_mv  Bus voltage in millivolts
 * @param current_ma  Shunt current in milliamperes (may be negative)
 * @param battery_pct State of charge, 0-100
 */
void synapse_research_service_submit_power(float voltage_mv, float current_ma, float battery_pct);

/** @brief Start or stop raw streaming (host writes the control characteristic). */
esp_err_t synapse_research_service_set_transmitting(bool enable);

/** @brief Notify the service that the GAP link came up. */
void synapse_research_service_on_connect(uint16_t conn_handle);

/** @brief Notify the service that the GAP link dropped. */
void synapse_research_service_on_disconnect(void);

/** @brief Negotiated MTU, or 0 when not connected. */
uint16_t synapse_research_service_get_mtu(void);

/**
 * @brief Frames dropped because a notification could not be queued.
 *
 * Non-zero means the BLE budget is exceeded: the host will observe a sequence
 * gap and the live validator must fail the recording rather than silently
 * accepting a hole in the dataset.
 */
uint32_t synapse_research_service_dropped_frames(void);

/**
 * @brief Enable or disable one stream (GATT subscription wiring).
 *
 * A stream only ever leaves the pod after the host has subscribed to its
 * characteristic: CCCD writes arrive as BLE_GAP_EVENT_SUBSCRIBE and are routed
 * here through synapse_research_service_handle_subscribe(). With everything
 * disabled nothing is transmitted — that is the fail-safe default, and the
 * host-side gate (tests/test_research_service_host.py) proves all three
 * transmission preconditions (transmitting / connected / enabled) are
 * required, so none of them can silently regress again.
 *
 * @param stream_id  One of synapse_raw_stream_t.
 * @param enabled    True to stream, false to stop (and drop pending samples).
 */
void synapse_research_service_set_stream_enabled(uint8_t stream_id, bool enabled);

/**
 * @brief Route a GATT subscription event to the matching research stream.
 *
 * Called from the GAP event handler with the raw attribute handle; matching
 * handles are the ones captured at service registration. Handles that belong
 * to other services are ignored.
 *
 * @param attr_handle  Attribute handle from BLE_GAP_EVENT_SUBSCRIBE.
 * @param notify       cur_notify: true when the host enabled notifications.
 */
void synapse_research_service_handle_subscribe(uint16_t attr_handle, bool notify);

/** @brief Record the negotiated ATT MTU (BLE_GAP_EVENT_MTU). */
void synapse_research_service_set_mtu(uint16_t mtu);

/** @brief Samples dropped because a stream ring was full (diagnostics). */
uint32_t synapse_research_service_ring_overflow(void);

/** @brief Samples rejected for going backwards in their own stream (diagnostics). */
uint32_t synapse_research_service_stale_samples(void);

/** Samples lost before the service saw them (holes in the sensors' own sequence). */
uint32_t synapse_research_service_upstream_lost(void);

/** @brief Wraps of the 32-bit microsecond counter seen so far (one per wrap, not per stream). */
uint32_t synapse_research_service_epoch_wraps(void);

/** @brief 1 Hz power-telemetry samples skipped (diagnostics). */
uint32_t synapse_research_service_power_dropped(void);

/** @brief Zero the drop counters (diagnostics; e.g. per recording session). */
void synapse_research_service_reset_counters(void);

#ifdef __cplusplus
}
#endif

#endif /* SYNAPSE_BLE_RESEARCH_SERVICE_H */
