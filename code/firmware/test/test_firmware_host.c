#include <assert.h>
#include <stdio.h>
#include <string.h>

#include "cartap_wire.h"
#include "toyota_scenes.h"

static void test_wire_format_and_xor(void) {
    char out[35];
    const uint8_t sample_data[8] = {0x07, 0xD0, 0x12, 0x00, 0x00, 0x00, 0x00, 0x00};
    cartap_format_frame(out, 'F', 0x000001C4U, 8U, sample_data);
    assert(strlen(out) == 34U);
    assert(strcmp(out, "$F,000001C4,8,07D0120000000000,54\n") == 0);

    /* DLC=7 must zero-pad byte 7 even if input data[7] is non-zero */
    const uint8_t dlc7_data[8] = {0x11, 0x22, 0x33, 0x04, 0x55, 0x66, 0x77, 0xFF};
    cartap_format_frame(out, 'F', CAN_ID_BRAKE_2, 7U, dlc7_data);
    assert(strlen(out) == 34U);
    assert(out[12] == '7');
    assert(strncmp(&out[14], "1122330455667700", 16) == 0);

    /* Extended 29-bit frame */
    const uint8_t ext_data[8] = {0xDE, 0xAD, 0xBE, 0xEF, 0x00, 0x00, 0x00, 0x00};
    cartap_format_frame(out, 'E', 0x18DAF110U, 4U, ext_data);
    assert(strlen(out) == 34U);
    assert(strncmp(out, "$E,18DAF110,4,DEADBEEF00000000,", 31) == 0);
    assert(out[33] == '\n');

    /* Status heartbeat */
    cartap_format_status(out, 0x00000005U, 2U);
    assert(strlen(out) == 34U);
    assert(strncmp(out, "$S,00000005,2,0000000000000000,", 31) == 0);
    assert(out[33] == '\n');
}

static void test_all_5_scenes(void) {
    struct cartap_vehicle_state st;
    uint32_t t;
    int saw_pos_steer = 0, saw_neg_steer = 0, saw_left = 0, saw_right = 0;
    int saw_high_speed = 0, saw_brake = 0, saw_doors = 0;

    /* SCENE_IDLE */
    cartap_scene_step(&st, SCENE_IDLE, 1000U);
    assert(st.speed_kph == 0.0f);
    assert(st.gear == TOYOTA_GEAR_P);
    assert(st.parking_brake == 1U);
    assert(st.rpm >= 700.0f && st.rpm <= 800.0f);

    /* SCENE_ACCEL */
    for (t = 0; t < 8000U; t += 200U) {
        cartap_scene_step(&st, SCENE_ACCEL, t);
        assert(st.speed_kph >= 0.0f && st.speed_kph <= 250.0f);
        assert(st.gear == TOYOTA_GEAR_D);
        assert(st.drive_engaged == 1U);
        if (st.speed_kph > 80.0f) saw_high_speed = 1;
    }
    assert(saw_high_speed);

    /* SCENE_BRAKE */
    for (t = 0; t < 6000U; t += 200U) {
        cartap_scene_step(&st, SCENE_BRAKE, t);
        if (st.brake_pressed && st.brake_force_n > 2000U) saw_brake = 1;
    }
    assert(saw_brake);

    /* SCENE_TURN */
    for (t = 0; t < 6000U; t += 100U) {
        cartap_scene_step(&st, SCENE_TURN, t);
        if (st.steer_angle_deg > 50.0f) saw_pos_steer = 1;
        if (st.steer_angle_deg < -50.0f) saw_neg_steer = 1;
        if (st.turn_signals == TOYOTA_TURN_LEFT) saw_left = 1;
        if (st.turn_signals == TOYOTA_TURN_RIGHT) saw_right = 1;
    }
    assert(saw_pos_steer && saw_neg_steer && saw_left && saw_right);

    /* SCENE_DOORS */
    for (t = 0; t < 5000U; t += 1000U) {
        cartap_scene_step(&st, SCENE_DOORS, t);
        assert(st.hazard_light == 1U);
        if (st.door_fl && st.door_fr && st.door_rl && st.door_rr) saw_doors = 1;
    }
    assert(saw_doors);
}

static void test_all_11_toyota_encoders_bit_level(void) {
    struct cartap_vehicle_state st;
    uint8_t data[8];

    /* 1. ID 37 (0x025) STEER_ANGLE_SENSOR: signed negative values */
    cartap_vehicle_state_init(&st);
    st.steer_angle_deg = -150.0f;    /* raw = -100 -> 0xF9C */
    st.steer_fraction_deg = -0.5f;   /* raw = -5 -> 0xB */
    st.steer_rate_dps = -250;        /* raw = -250 -> 0xF06 */
    cartap_encode_steer(&st, data);
    assert(data[0] == 0x0FU && data[1] == 0x9CU);
    assert(data[4] == 0xBFU && data[5] == 0x06U);

    /* 2. ID 166 (0x0A6) BRAKE */
    cartap_vehicle_state_init(&st);
    st.brake_amount = 200U;
    st.brake_force_n = 4000U; /* 4000 / 40 = 100 = 0x64 */
    cartap_encode_brake(&st, data);
    assert(data[0] == 200U);
    assert(data[2] == 100U);

    /* 3. ID 170 (0x0AA) WHEEL_SPEEDS */
    cartap_vehicle_state_init(&st);
    st.wheel_fr_kph = 0.0f; /* (0 + 67.67)*100 = 6767 = 0x1A6F */
    st.wheel_fr_fault = 1U; /* + 0x80 -> 0x9A */
    st.wheel_fl_kph = 100.0f; /* (100 + 67.67)*100 = 16767 = 0x417F */
    st.wheel_rr_kph = 50.0f;  /* 11767 = 0x2DF7 */
    st.wheel_rl_kph = 25.0f;  /* 9267 = 0x2433 */
    cartap_encode_wheel_speeds(&st, data);
    assert(data[0] == 0x9AU && data[1] == 0x6FU);
    assert(data[2] == 0x41U && data[3] == 0x7FU);
    assert(data[4] == 0x2DU && data[5] == 0xF7U);
    assert(data[6] == 0x24U && data[7] == 0x33U);

    /* 4. ID 180 (0x0B4) SPEED + checksum */
    cartap_vehicle_state_init(&st);
    st.speed_encoder = 0x2AU;
    st.speed_kph = 65.43f; /* 6543 = 0x198F */
    cartap_encode_speed(&st, data);
    assert(data[4] == 0x2AU);
    assert(data[5] == 0x19U && data[6] == 0x8FU);
    {
        uint32_t sum = 0xB4U + 8U + data[0] + data[1] + data[2] + data[3] + data[4] + data[5] + data[6];
        assert(data[7] == (uint8_t)(sum & 0xFFU));
    }

    /* 5. ID 452 (0x1C4) ENGINE_RPM */
    cartap_vehicle_state_init(&st);
    st.rpm = 1562.5f; /* 1562.5 / 0.78125 = 2000 = 0x07D0 */
    st.engine_running = 1U;
    cartap_encode_rpm(&st, data);
    assert(data[0] == 0x07U && data[1] == 0xD0U);
    assert(data[3] == 0x08U);

    /* 6. ID 560 (0x230) BRAKE_2 (DLC 7) */
    cartap_vehicle_state_init(&st);
    st.brake_pressed = 1U;
    cartap_encode_brake2(&st, data);
    assert(data[3] == 0x04U);

    /* 7. ID 898 (0x382) AIR_CONDITIONER */
    cartap_vehicle_state_init(&st);
    st.climate_set_point = 24U;
    st.ac_state = 20U;
    cartap_encode_climate(&st, data);
    assert(data[0] == 24U);
    assert(data[6] == 20U);

    /* 8. ID 956 (0x3BC) GEAR_PACKET */
    cartap_vehicle_state_init(&st);
    st.sport_on = 1U;
    st.gear = TOYOTA_GEAR_R; /* 16 */
    st.sport_gear_on = 1U;
    st.sport_gear = 5U;
    st.econ_on = 1U;
    st.b_gear_engaged = 1U;
    st.drive_engaged = 1U;
    cartap_encode_gear(&st, data);
    assert(data[0] == 0x04U);
    assert(data[1] == 16U);
    assert(data[4] == ((5U << 4) | 0x02U));
    assert(data[5] == (0x80U | 0x02U | 0x01U));

    /* 9. ID 1556 (0x614) BLINKERS_STATE */
    cartap_vehicle_state_init(&st);
    st.blinker_button_pressed = 1U;
    st.hazard_light = 1U;
    st.turn_signals = TOYOTA_TURN_LEFT; /* 1 */
    cartap_encode_blinkers(&st, data);
    assert(data[1] == 0x80U);
    assert(data[3] == ((1U << 4) | 0x08U));

    /* 10. ID 1568 (0x620) BODY_CONTROL_STATE */
    cartap_vehicle_state_init(&st);
    st.meter_dimmed = 1U;
    st.door_rl = 1U;
    st.door_rr = 1U;
    st.door_fr = 1U;
    st.door_fl = 1U;
    st.parking_brake = 1U;
    st.seatbelt_unlatched = 1U;
    cartap_encode_body(&st, data);
    assert(data[4] == 0x40U);
    assert(data[5] == (0x04U | 0x08U | 0x10U | 0x20U));
    assert(data[7] == (0x10U | 0x40U));

    /* 11. ID 1592 (0x638) DOOR_LOCKS */
    cartap_vehicle_state_init(&st);
    st.lock_status_changed = 1U;
    st.lock_status = 1U;
    st.locked_via_keyfob = 1U;
    cartap_encode_door_locks(&st, data);
    assert(data[1] == 0x80U);
    assert(data[2] == (0x10U | 0x80U));

    /* 12. ID 1793 (0x701) UNKNOWN */
    cartap_vehicle_state_init(&st);
    st.unknown_counter = 0x42U;
    cartap_encode_unknown(&st, data);
    assert(data[0] == 0x42U && data[1] == 0xCAU && data[7] == 0x7FU);
}

int main(void) {
    test_wire_format_and_xor();
    test_all_5_scenes();
    test_all_11_toyota_encoders_bit_level();
    printf("test_firmware_host: ALL TESTS PASSED\n");
    return 0;
}
