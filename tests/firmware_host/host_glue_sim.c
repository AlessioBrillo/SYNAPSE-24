/* The simulated sensors behind the real research service: polled as sensor_scheduler.cpp polls a driver
 * (one read per period, the rest of a burst up to its budget, then the sequence number). */
#include "host_glue_research.c"

#include "ppg_processor.h"
#include "sensor_sim.h"

/* ppg_processor.cpp reads the PPG rate from the scheduler. */
static sensor_scheduler_t s_scheduler = {.rates_hz = {500, 50, 50, 0}};
sensor_scheduler_t *g_sensor_scheduler_ptr = &s_scheduler;

static uint32_t s_ecg_samples, s_ppg_samples;
static float s_band_hr;

static uint32_t poll(sensor_type_t type, int64_t now_us, esp_err_t (*read)(sensor_sample_t *, void *),
                     bool (*has_more)(void *))
{
    uint32_t n = 0;
    int budget = 32;
    do {
        sensor_sample_t s;
        memset(&s, 0, sizeof(s));
        s.type = type;
        s.timestamp_us = now_us;
        if (read(&s, NULL) != ESP_OK) {
            break;
        }
        s.sequence = bench_next_seq(type);
        n++;
        if (type == SENSOR_TYPE_PPG) {
            ppg_sqi_result_t sqi;
            ppg_features_t f;
            (void)sim_ppg_get_sqi(&sqi);
            if (ppg_processor_process_sample(s.data.ppg.red, s.data.ppg.ir, s.timestamp_us, &sqi, &f) == ESP_OK &&
                f.valid) {
                s_band_hr = f.hr_bpm;
            }
        }
        synapse_research_service_submit(&s);
    } while (has_more != NULL && has_more(NULL) && --budget > 0);
    return n;
}

/** A connected phone taking the six streams of the kit. */
void sim_host_open(void)
{
    synapse_host_bench_reset();
    synapse_host_bench_open();
    synapse_research_service_set_stream_enabled(SYNAPSE_RAW_STREAM_PPG_GREEN, true);
    synapse_research_service_set_stream_enabled(SYNAPSE_RAW_STREAM_ACC, true);
    synapse_research_service_set_stream_enabled(SYNAPSE_RAW_STREAM_GYRO, true);
    (void)ppg_sqi_init();
    (void)ppg_processor_init();
    (void)sim_ecg_init(NULL);
    (void)sim_ppg_init(NULL);
    s_ecg_samples = s_ppg_samples = 0;
    s_band_hr = 0.0f;
}

/** Poll every 20 ms from @p start_us to @p end_us, both included; nobody polls in the stall. */
void sim_host_run(int64_t start_us, int64_t end_us, int64_t stall_from_us, int64_t stall_to_us)
{
    for (int64_t now = start_us; now <= end_us; now += 20000) {
        if (now >= stall_from_us && now < stall_to_us) {
            continue;
        }
        s_ecg_samples += poll(SENSOR_TYPE_ECG, now, sim_ecg_read, sim_ecg_has_more);
        s_ppg_samples += poll(SENSOR_TYPE_PPG, now, sim_ppg_read, sim_ppg_has_more);
        (void)poll(SENSOR_TYPE_IMU, now, sim_imu_read, NULL);
    }
}

uint32_t sim_host_ecg_samples(void) { return s_ecg_samples; }
uint32_t sim_host_ppg_samples(void) { return s_ppg_samples; }
float sim_host_band_hr(void) { return s_band_hr; }
