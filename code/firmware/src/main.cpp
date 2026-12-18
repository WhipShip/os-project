#include <Arduino.h>
#include <driver/twai.h>

#include "cartap_wire.h"
#include "toyota_scenes.h"

namespace {

constexpr int PIN_TWAI_TX = 4;
constexpr int PIN_TWAI_RX = 5;
constexpr int PIN_BATT_ADC = 32;
constexpr int PIN_BOOT_BTN = 0;
constexpr int PIN_LED_MODE = 26;
constexpr int PIN_LED_ACT = 27;

constexpr uint32_t BATT_CAR_THRESHOLD_MV = 1200U;
constexpr uint8_t BATT_ADC_SAMPLES = 16U;
constexpr uint8_t BATT_CONFIRM_COUNT = 3U;

constexpr uint32_t BATT_CHECK_INTERVAL_MS = 100U;
constexpr uint32_t STATUS_INTERVAL_MS = 500U;
constexpr uint32_t DEMO_STEP_INTERVAL_MS = 20U;
constexpr uint32_t DEBOUNCE_MS = 50U;
constexpr uint32_t ACT_LED_PULSE_MS = 25U;

struct cartap_vehicle_state g_vehicle;

bool g_car_mode = false;
bool g_twai_installed = false;
uint8_t g_demo_scene = SCENE_IDLE;
uint8_t g_car_confirm_streak = 0;

uint8_t g_last_can_state = 0;
uint32_t g_last_drops = 0;
uint32_t g_last_status_ms = 0;
uint32_t g_last_batt_check_ms = 0;
uint32_t g_last_demo_step_ms = 0;
uint32_t g_demo_tick = 0;

bool g_btn_last_raw = true;
bool g_btn_stable = true;
uint32_t g_btn_last_change_ms = 0;

uint32_t g_act_led_until_ms = 0;

uint32_t readBatteryPinMilliVolts() {
    uint32_t sum = 0;
    for (uint8_t i = 0; i < BATT_ADC_SAMPLES; ++i) {
        sum += static_cast<uint32_t>(analogReadMilliVolts(PIN_BATT_ADC));
    }
    return sum / BATT_ADC_SAMPLES;
}

bool installTwai(twai_mode_t mode) {
    twai_general_config_t g_config = TWAI_GENERAL_CONFIG_DEFAULT(
        static_cast<gpio_num_t>(PIN_TWAI_TX),
        static_cast<gpio_num_t>(PIN_TWAI_RX),
        mode
    );
    g_config.rx_queue_len = 32;
    g_config.tx_queue_len = 16;

    twai_timing_config_t t_config = TWAI_TIMING_CONFIG_500KBITS();
    twai_filter_config_t f_config = TWAI_FILTER_CONFIG_ACCEPT_ALL();

    if (twai_driver_install(&g_config, &t_config, &f_config) != ESP_OK) {
        return false;
    }
    if (twai_start() != ESP_OK) {
        twai_driver_uninstall();
        return false;
    }
    g_twai_installed = true;
    return true;
}

void switchToPermanentCarMode() {
    if (g_twai_installed) {
        twai_stop();
        twai_driver_uninstall();
        g_twai_installed = false;
    }
    g_car_mode = true;
    installTwai(TWAI_MODE_LISTEN_ONLY);
    digitalWrite(PIN_LED_MODE, HIGH);
}

void sendDemoCanFrame(uint32_t id, uint8_t dlc, const uint8_t data[8]) {
    if (!g_twai_installed || g_car_mode) {
        return;
    }
    twai_message_t msg = {};
    msg.identifier = id;
    msg.data_length_code = dlc;
    msg.flags = TWAI_MSG_FLAG_SELF;
    for (uint8_t i = 0; i < dlc && i < 8U; ++i) {
        msg.data[i] = data[i];
    }
    twai_transmit(&msg, 0);
}

void stepAndSendDemoFrames(uint32_t now_ms) {
    uint8_t data[8];
    cartap_scene_step(&g_vehicle, g_demo_scene, now_ms);

    /* 50 Hz core dynamic frames */
    cartap_encode_steer(&g_vehicle, data);
    sendDemoCanFrame(CAN_ID_STEER_ANGLE_SENSOR, 8, data);

    cartap_encode_wheel_speeds(&g_vehicle, data);
    sendDemoCanFrame(CAN_ID_WHEEL_SPEEDS, 8, data);

    cartap_encode_speed(&g_vehicle, data);
    sendDemoCanFrame(CAN_ID_SPEED, 8, data);

    cartap_encode_rpm(&g_vehicle, data);
    sendDemoCanFrame(CAN_ID_ENGINE_RPM, 8, data);

    /* 25 Hz brake & gearbox frames */
    if ((g_demo_tick % 2U) == 0U) {
        cartap_encode_brake(&g_vehicle, data);
        sendDemoCanFrame(CAN_ID_BRAKE, 8, data);

        cartap_encode_brake2(&g_vehicle, data);
        sendDemoCanFrame(CAN_ID_BRAKE_2, 7, data);

        cartap_encode_gear(&g_vehicle, data);
        sendDemoCanFrame(CAN_ID_GEAR_PACKET, 8, data);
    }

    /* 5 Hz body & climate frames */
    if ((g_demo_tick % 10U) == 0U) {
        cartap_encode_climate(&g_vehicle, data);
        sendDemoCanFrame(CAN_ID_AIR_CONDITIONER, 8, data);

        cartap_encode_blinkers(&g_vehicle, data);
        sendDemoCanFrame(CAN_ID_BLINKERS_STATE, 8, data);

        cartap_encode_body(&g_vehicle, data);
        sendDemoCanFrame(CAN_ID_BODY_CONTROL_STATE, 8, data);

        cartap_encode_door_locks(&g_vehicle, data);
        sendDemoCanFrame(CAN_ID_DOOR_LOCKS, 8, data);
    }

    /* 1 Hz synthetic unmapped frame */
    if ((g_demo_tick % 50U) == 0U) {
        cartap_encode_unknown(&g_vehicle, data);
        sendDemoCanFrame(CAN_ID_UNKNOWN_SYNTHETIC, 8, data);
    }

    ++g_demo_tick;
}

void drainTwaiRx(uint32_t now_ms) {
    if (!g_twai_installed) {
        return;
    }
    twai_message_t rx_msg;
    char wire_line[35];
    while (twai_receive(&rx_msg, 0) == ESP_OK) {
        if (rx_msg.rtr) {
            continue;
        }
        bool is_ext = (rx_msg.extd != 0);
        uint8_t dlc = (rx_msg.data_length_code <= 8U) ? rx_msg.data_length_code : 8U;
        cartap_format_frame(wire_line, is_ext ? 'E' : 'F', rx_msg.identifier, dlc, rx_msg.data);
        Serial.write(reinterpret_cast<const uint8_t *>(wire_line), 34);
        digitalWrite(PIN_LED_ACT, HIGH);
        g_act_led_until_ms = now_ms + ACT_LED_PULSE_MS;
    }
}

void pollStatusAndEmit(uint32_t now_ms) {
    if (!g_twai_installed) {
        return;
    }
    twai_status_info_t status = {};
    if (twai_get_status_info(&status) != ESP_OK) {
        return;
    }

    uint8_t can_state = 0U;
    if (status.state == TWAI_STATE_BUS_OFF) {
        can_state = 3U;
    } else if (status.tx_error_counter >= 128U || status.rx_error_counter >= 128U) {
        can_state = 2U;
    } else if (status.tx_error_counter >= 96U || status.rx_error_counter >= 96U) {
        can_state = 1U;
    }

    uint32_t drops = status.rx_missed_count + status.rx_overrun_count;
    bool changed = (can_state != g_last_can_state) || (drops != g_last_drops);
    bool periodic = (now_ms - g_last_status_ms) >= STATUS_INTERVAL_MS;

    if (changed || periodic) {
        char status_line[35];
        cartap_format_status(status_line, drops, can_state);
        Serial.write(reinterpret_cast<const uint8_t *>(status_line), 34);
        g_last_can_state = can_state;
        g_last_drops = drops;
        g_last_status_ms = now_ms;
    }
}

void pollBootButton(uint32_t now_ms) {
    if (g_car_mode) {
        return;
    }
    bool raw = (digitalRead(PIN_BOOT_BTN) == HIGH);
    if (raw != g_btn_last_raw) {
        g_btn_last_raw = raw;
        g_btn_last_change_ms = now_ms;
    }
    if ((now_ms - g_btn_last_change_ms) >= DEBOUNCE_MS && raw != g_btn_stable) {
        g_btn_stable = raw;
        if (!g_btn_stable) {
            g_demo_scene = static_cast<uint8_t>((g_demo_scene + 1U) % SCENE_COUNT);
        }
    }
}

void updateLeds(uint32_t now_ms) {
    if (g_car_mode) {
        digitalWrite(PIN_LED_MODE, HIGH);
    } else {
        /* Slow heartbeat in Demo Mode, blink count hints scene */
        uint32_t period = 1200U;
        uint32_t phase = now_ms % period;
        uint32_t pulses = static_cast<uint32_t>(g_demo_scene) + 1U;
        uint32_t slot = phase / 150U;
        bool on = (slot < pulses * 2U) && ((slot & 1U) == 0U);
        digitalWrite(PIN_LED_MODE, on ? HIGH : LOW);
    }

    if (static_cast<int32_t>(now_ms - g_act_led_until_ms) >= 0) {
        digitalWrite(PIN_LED_ACT, LOW);
    }
}

} /* namespace */

void setup() {
    Serial.begin(921600);

    pinMode(PIN_BATT_ADC, INPUT); /* External divider on shield; NEVER INPUT_PULLDOWN */
    pinMode(PIN_BOOT_BTN, INPUT_PULLUP);
    pinMode(PIN_LED_MODE, OUTPUT);
    pinMode(PIN_LED_ACT, OUTPUT);
    digitalWrite(PIN_LED_MODE, LOW);
    digitalWrite(PIN_LED_ACT, LOW);

    cartap_vehicle_state_init(&g_vehicle);

    uint32_t mv = readBatteryPinMilliVolts();
    if (mv >= BATT_CAR_THRESHOLD_MV) {
        g_car_mode = true;
        installTwai(TWAI_MODE_LISTEN_ONLY);
        digitalWrite(PIN_LED_MODE, HIGH);
    } else {
        g_car_mode = false;
        installTwai(TWAI_MODE_NO_ACK);
    }

    uint32_t now_ms = millis();
    g_last_status_ms = now_ms;
    g_last_batt_check_ms = now_ms;
    g_last_demo_step_ms = now_ms;
}

void loop() {
    uint32_t now_ms = millis();

    if (!g_car_mode && (now_ms - g_last_batt_check_ms) >= BATT_CHECK_INTERVAL_MS) {
        g_last_batt_check_ms = now_ms;
        uint32_t mv = readBatteryPinMilliVolts();
        if (mv >= BATT_CAR_THRESHOLD_MV) {
            ++g_car_confirm_streak;
            if (g_car_confirm_streak >= BATT_CONFIRM_COUNT) {
                switchToPermanentCarMode();
            }
        } else {
            g_car_confirm_streak = 0;
        }
    }

    pollBootButton(now_ms);

    if (!g_car_mode && (now_ms - g_last_demo_step_ms) >= DEMO_STEP_INTERVAL_MS) {
        g_last_demo_step_ms = now_ms;
        stepAndSendDemoFrames(now_ms);
    }

    drainTwaiRx(now_ms);
    pollStatusAndEmit(now_ms);
    updateLeds(now_ms);
}
