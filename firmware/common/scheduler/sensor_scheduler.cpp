#include "sensor_scheduler.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "esp_task_wdt.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include <string.h>
#include <inttypes.h>

static const char* TAG = "sensor_scheduler";

// Global pointer for sensor tasks to access scheduler (declared in header).
sensor_scheduler_t* g_sensor_scheduler_ptr = NULL;

static void coordinator_timer_callback(void* arg);
static void coordinator_task_fn(void* arg);

static inline int64_t get_time_us(void) {
    return esp_timer_get_time();
}

esp_err_t sensor_scheduler_init(sensor_scheduler_t* scheduler, QueueHandle_t ble_tx_queue) {
    if (!scheduler || !ble_tx_queue) {
        return ESP_ERR_INVALID_ARG;
    }

    memset(scheduler, 0, sizeof(sensor_scheduler_t));
    scheduler->ble_tx_queue = ble_tx_queue;

    for (int i = 0; i < SENSOR_SCHEDULER_MAX_SENSORS; i++) {
        sensor_ring_buffer_t* rb = &scheduler->buffers[i];
        rb->head = 0;
        rb->tail = 0;
        rb->mutex = xSemaphoreCreateMutex();
        if (!rb->mutex) {
            ESP_LOGE(TAG, "Failed to create mutex for sensor %d", i);
            for (int j = 0; j < i; j++) {
                vSemaphoreDelete(scheduler->buffers[j].mutex);
            }
            return ESP_ERR_NO_MEM;
        }
    }

    esp_timer_create_args_t timer_args = {
        .callback = coordinator_timer_callback,
        .arg = scheduler,
        .dispatch_method = ESP_TIMER_TASK,
        .name = "sensor_coord_timer",
        .skip_unhandled_events = true
    };
    esp_err_t err = esp_timer_create(&timer_args, &scheduler->coordinator_timer);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "Failed to create coordinator timer: %s", esp_err_to_name(err));
        for (int i = 0; i < SENSOR_SCHEDULER_MAX_SENSORS; i++) {
            vSemaphoreDelete(scheduler->buffers[i].mutex);
        }
        return err;
    }

    // Set global pointer for sensor tasks
    g_sensor_scheduler_ptr = scheduler;

    // Create coordinator task (drains ring buffers -> BLE TX queue on timer tick).
    BaseType_t created = xTaskCreatePinnedToCore(coordinator_task_fn, "sched_coord", 4096,
                                                 scheduler, SENSOR_TASK_PRIO_COORDINATOR,
                                                 &scheduler->coordinator_task, SENSOR_TASK_CORE);
    if (created != pdPASS || scheduler->coordinator_task == NULL) {
        ESP_LOGE(TAG, "Failed to create coordinator task");
        for (int i = 0; i < SENSOR_SCHEDULER_MAX_SENSORS; i++) {
            vSemaphoreDelete(scheduler->buffers[i].mutex);
        }
        esp_timer_delete(scheduler->coordinator_timer);
        scheduler->coordinator_timer = NULL;
        g_sensor_scheduler_ptr = NULL;
        return ESP_ERR_NO_MEM;
    }

    scheduler->running = false;
    ESP_LOGI(TAG, "Sensor scheduler initialized");
    return ESP_OK;
}

esp_err_t sensor_scheduler_register_sensor(sensor_scheduler_t* scheduler, const sensor_config_t* config) {
    if (!scheduler || !config || config->type >= SENSOR_SCHEDULER_MAX_SENSORS) {
        return ESP_ERR_INVALID_ARG;
    }

    if (scheduler->running) {
        ESP_LOGE(TAG, "Cannot register sensor while scheduler running");
        return ESP_ERR_INVALID_STATE;
    }

    if (config->init) {
        config->init(config->user_ctx);
    }

    // task_handle is optional: the caller may spawn the task after registering
    // and publish it via sensor_scheduler_set_task().
    scheduler->sensor_tasks[config->type] = config->task_handle ? *config->task_handle : NULL;
    scheduler->rates_hz[config->type] = config->sampling_rate_hz;
    ESP_LOGI(TAG, "Registered sensor: %s (type=%d, rate=%" PRIu32 " Hz)", config->name, config->type, config->sampling_rate_hz);
    return ESP_OK;
}

esp_err_t sensor_scheduler_set_task(sensor_scheduler_t* scheduler, sensor_type_t type, TaskHandle_t task) {
    if (!scheduler || type >= SENSOR_SCHEDULER_MAX_SENSORS) {
        return ESP_ERR_INVALID_ARG;
    }
    scheduler->sensor_tasks[type] = task;
    return ESP_OK;
}

esp_err_t sensor_scheduler_set_rate(sensor_scheduler_t* scheduler, sensor_type_t type, uint32_t rate_hz) {
    if (!scheduler || type >= SENSOR_SCHEDULER_MAX_SENSORS || rate_hz == 0) {
        return ESP_ERR_INVALID_ARG;
    }
    scheduler->rates_hz[type] = rate_hz;
    ESP_LOGI(TAG, "Sensor %d rate dynamically set to %" PRIu32 " Hz", type, rate_hz);
    return ESP_OK;
}

esp_err_t sensor_scheduler_start(sensor_scheduler_t* scheduler) {
    if (!scheduler || scheduler->running) {
        return ESP_ERR_INVALID_STATE;
    }

    for (int i = 0; i < SENSOR_SCHEDULER_MAX_SENSORS; i++) {
        if (scheduler->sensor_tasks[i]) {
            vTaskResume(scheduler->sensor_tasks[i]);
        }
    }

    esp_err_t err = esp_timer_start_periodic(scheduler->coordinator_timer, SENSOR_SCHEDULER_COORDINATOR_PERIOD_MS * 1000);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "Failed to start coordinator timer: %s", esp_err_to_name(err));
        return err;
    }

    scheduler->running = true;
    ESP_LOGI(TAG, "Sensor scheduler started (coordinator period=%d ms)", SENSOR_SCHEDULER_COORDINATOR_PERIOD_MS);
    return ESP_OK;
}

esp_err_t sensor_scheduler_stop(sensor_scheduler_t* scheduler) {
    if (!scheduler || !scheduler->running) {
        return ESP_ERR_INVALID_STATE;
    }

    esp_timer_stop(scheduler->coordinator_timer);

    for (int i = 0; i < SENSOR_SCHEDULER_MAX_SENSORS; i++) {
        if (scheduler->sensor_tasks[i]) {
            vTaskSuspend(scheduler->sensor_tasks[i]);
        }
    }

    scheduler->running = false;
    ESP_LOGI(TAG, "Sensor scheduler stopped");
    return ESP_OK;
}

esp_err_t sensor_scheduler_deinit(sensor_scheduler_t* scheduler) {
    if (!scheduler) {
        return ESP_ERR_INVALID_ARG;
    }

    if (scheduler->running) {
        sensor_scheduler_stop(scheduler);
    }

    if (scheduler->coordinator_timer) {
        esp_timer_delete(scheduler->coordinator_timer);
        scheduler->coordinator_timer = NULL;
    }

    if (scheduler->coordinator_task) {
        vTaskDelete(scheduler->coordinator_task);
        scheduler->coordinator_task = NULL;
    }

    for (int i = 0; i < SENSOR_SCHEDULER_MAX_SENSORS; i++) {
        if (scheduler->buffers[i].mutex) {
            vSemaphoreDelete(scheduler->buffers[i].mutex);
            scheduler->buffers[i].mutex = NULL;
        }
    }

    // Clear global pointer
    if (g_sensor_scheduler_ptr == scheduler) {
        g_sensor_scheduler_ptr = NULL;
    }

    memset(scheduler, 0, sizeof(sensor_scheduler_t));
    ESP_LOGI(TAG, "Sensor scheduler deinitialized");
    return ESP_OK;
}

bool sensor_ring_buffer_push(sensor_ring_buffer_t* rb, const sensor_sample_t* sample) {
    if (!rb || !sample || !rb->mutex) {
        return false;
    }

    if (xSemaphoreTake(rb->mutex, pdMS_TO_TICKS(10)) != pdTRUE) {
        return false;
    }

    size_t next_head = (rb->head + 1) % SENSOR_SCHEDULER_RING_BUFFER_SIZE;
    bool full = (next_head == rb->tail);

    if (!full) {
        rb->buffer[rb->head] = *sample;
        rb->head = next_head;
    }

    xSemaphoreGive(rb->mutex);
    return !full;
}

bool sensor_ring_buffer_pop(sensor_ring_buffer_t* rb, sensor_sample_t* sample) {
    if (!rb || !sample || !rb->mutex) {
        return false;
    }

    if (xSemaphoreTake(rb->mutex, pdMS_TO_TICKS(10)) != pdTRUE) {
        return false;
    }

    bool empty = (rb->head == rb->tail);
    bool success = false;

    if (!empty) {
        *sample = rb->buffer[rb->tail];
        rb->tail = (rb->tail + 1) % SENSOR_SCHEDULER_RING_BUFFER_SIZE;
        success = true;
    }

    xSemaphoreGive(rb->mutex);
    return success;
}

bool sensor_ring_buffer_peek(const sensor_ring_buffer_t* rb, sensor_sample_t* sample, size_t offset) {
    if (!rb || !sample || !rb->mutex) {
        return false;
    }

    if (xSemaphoreTake((SemaphoreHandle_t)rb->mutex, pdMS_TO_TICKS(10)) != pdTRUE) {
        return false;
    }

    size_t available = (rb->head >= rb->tail)
        ? (rb->head - rb->tail)
        : (SENSOR_SCHEDULER_RING_BUFFER_SIZE - rb->tail + rb->head);
    bool success = false;
    if (offset < available) {
        size_t idx = (rb->tail + offset) % SENSOR_SCHEDULER_RING_BUFFER_SIZE;
        *sample = rb->buffer[idx];
        success = true;
    }

    xSemaphoreGive((SemaphoreHandle_t)rb->mutex);
    return success;
}

size_t sensor_ring_buffer_available(const sensor_ring_buffer_t* rb) {    if (!rb || !rb->mutex) {
        return 0;
    }

    if (xSemaphoreTake((SemaphoreHandle_t)rb->mutex, pdMS_TO_TICKS(5)) != pdTRUE) {
        return 0;
    }

    size_t available = (rb->head >= rb->tail) ? (rb->head - rb->tail) : (SENSOR_SCHEDULER_RING_BUFFER_SIZE - rb->tail + rb->head);
    xSemaphoreGive((SemaphoreHandle_t)rb->mutex);
    return available;
}

void sensor_ring_buffer_reset(sensor_ring_buffer_t* rb) {
    if (!rb || !rb->mutex) {
        return;
    }

    xSemaphoreTake(rb->mutex, portMAX_DELAY);
    rb->head = 0;
    rb->tail = 0;
    xSemaphoreGive(rb->mutex);
}

void sensor_scheduler_get_stats(const sensor_scheduler_t* scheduler, uint32_t* sample_counts, uint32_t* dropped_samples) {
    if (!scheduler) return;
    if (sample_counts) memcpy(sample_counts, scheduler->sample_counts, sizeof(scheduler->sample_counts));
    if (dropped_samples) memcpy(dropped_samples, scheduler->dropped_samples, sizeof(scheduler->dropped_samples));
}

static void coordinator_timer_callback(void* arg) {
    sensor_scheduler_t* scheduler = (sensor_scheduler_t*)arg;
    if (!scheduler || !scheduler->coordinator_task) return;
    // ESP_TIMER_TASK dispatch: this runs in the esp_timer task, not an ISR, so the task-context
    // call is the right one (the FromISR + portYIELD_FROM_ISR pair is for interrupt context).
    xTaskNotifyGive(scheduler->coordinator_task);
}

static void coordinator_task_fn(void* arg) {
    sensor_scheduler_t* scheduler = (sensor_scheduler_t*)arg;
    sensor_sample_t sample;

    while (1) {
        ulTaskNotifyTake(pdTRUE, portMAX_DELAY);

        if (!scheduler->running) continue;

        for (int i = 0; i < SENSOR_SCHEDULER_MAX_SENSORS; i++) {
            sensor_ring_buffer_t* rb = &scheduler->buffers[i];
            while (sensor_ring_buffer_pop(rb, &sample)) {
                if (xQueueSend(scheduler->ble_tx_queue, &sample, 0) != pdTRUE) {
                    scheduler->dropped_samples[i]++;
                }
            }
        }
    }
}

void sensor_task_fn(void* arg) {
    sensor_config_t* config = (sensor_config_t*)arg;
    if (!config || config->sampling_rate_hz == 0) {
        ESP_LOGE(TAG, "sensor_task_fn: invalid config");
        vTaskDelete(NULL);
        return;
    }
    // The scheduler pointer is stored in the global set during init.
    sensor_scheduler_t* scheduler = g_sensor_scheduler_ptr;
    sensor_sample_t sample = {};
    sample.type = config->type;

    uint32_t current_rate = config->sampling_rate_hz;
    if (scheduler) {
        current_rate = scheduler->rates_hz[config->type];
    }
    if (current_rate == 0) current_rate = 1;

    TickType_t period_ticks = pdMS_TO_TICKS(1000 / current_rate);
    if (period_ticks == 0) period_ticks = 1;
    TickType_t last_wake = xTaskGetTickCount();

    // Watched by the task watchdog: a driver stuck inside read() (a bus that never answers) stops this
    // task, and the TWDT then names it (bench: report; product: panic + reboot, see
    // sdkconfig.defaults.product). The reset comes before the `running` check, so a stopped scheduler
    // is not a hang. An error (TWDT not initialised) only means the task is not watched.
    (void)esp_task_wdt_add(NULL);

    while (1) {
        vTaskDelayUntil(&last_wake, period_ticks);
        (void)esp_task_wdt_reset();

        if (!scheduler || !scheduler->running) continue;

        // Check if rate changed dynamically
        uint32_t latest_rate = scheduler->rates_hz[config->type];
        if (latest_rate != 0 && latest_rate != current_rate) {
            current_rate = latest_rate;
            period_ticks = pdMS_TO_TICKS(1000 / current_rate);
            if (period_ticks == 0) period_ticks = 1;
        }

        // One read per period, plus the rest of a burst when the driver reports one (the PPG FIFO).
        // The budget bounds the time spent here if a driver keeps saying yes.
        int budget = 32;
        do {
            sample.timestamp_us = get_time_us();
            sample.lsl_timestamp_us = sample.timestamp_us;  // Initially same, corrected by sync markers

            // A failed or empty read must not become a sample: the previous values
            // would be re-sent with a fresh timestamp (or zeros for a dead sensor).
            if (config->read) {
                esp_err_t rd = config->read(&sample, config->user_ctx);
                if (rd != ESP_OK) {
                    if (rd != ESP_ERR_NOT_FOUND) {  // NOT_FOUND = nothing new to report
                        scheduler->read_errors[config->type]++;
                        // Say once that the sensor stopped answering. The wire contract keeps its meaning
                        // (sensor_health = "initialised"); the bench reads this line and read_errors.
                        if (++scheduler->consecutive_errors[config->type] == SENSOR_SCHEDULER_STALL_READS) {
                            ESP_LOGW(TAG, "%s: %u reads in a row failed (last: %s): its stream has stopped",
                                     config->name, (unsigned)SENSOR_SCHEDULER_STALL_READS, esp_err_to_name(rd));
                        }
                    }
                    break;
                }
                if (scheduler->consecutive_errors[config->type] >= SENSOR_SCHEDULER_STALL_READS) {
                    ESP_LOGI(TAG, "%s answers again", config->name);
                }
                scheduler->consecutive_errors[config->type] = 0;
            }
            // Samples the driver lost before handing this one over take their sequence numbers
            // with them: the hole is what tells the research service (and so the host) they
            // existed.
            if (config->take_lost) {
                scheduler->sample_counts[config->type] += config->take_lost(config->user_ctx);
            }
            sample.sequence = scheduler->sample_counts[config->type]++;

            // A full ring loses the sample: count it (it used to vanish without a trace).
            if (!sensor_ring_buffer_push(&scheduler->buffers[config->type], &sample)) {
                scheduler->dropped_samples[config->type]++;
            }
        } while (config->has_more && config->has_more(config->user_ctx) && --budget > 0);

    }
}

// Global pointer defined at top of file (see g_sensor_scheduler_ptr).