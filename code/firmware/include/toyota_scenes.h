#ifndef TOYOTA_SCENES_H
#define TOYOTA_SCENES_H

#include <stdint.h>
#include <string.h>

#ifdef __cplusplus
extern "C" {
#endif

enum cartap_scene_id {
    SCENE_IDLE = 0,
    SCENE_ACCEL = 1,
    SCENE_BRAKE = 2,
    SCENE_TURN = 3,
    SCENE_DOORS = 4,
    SCENE_COUNT = 5
};

enum cartap_toyota_can_id {
    CAN_ID_STEER_ANGLE_SENSOR = 0x025U, /* 37 */
    CAN_ID_BRAKE              = 0x0A6U, /* 166 */
    CAN_ID_WHEEL_SPEEDS       = 0x0AAU, /* 170 */
    CAN_ID_SPEED              = 0x0B4U, /* 180 */
    CAN_ID_ENGINE_RPM         = 0x1C4U, /* 452 */
    CAN_ID_BRAKE_2            = 0x230U, /* 560, DLC=7 */
    CAN_ID_AIR_CONDITIONER    = 0x382U, /* 898 */
    CAN_ID_GEAR_PACKET        = 0x3BCU, /* 956 */
    CAN_ID_BLINKERS_STATE     = 0x614U, /* 1556 */
    CAN_ID_BODY_CONTROL_STATE = 0x620U, /* 1568 */
    CAN_ID_DOOR_LOCKS         = 0x638U, /* 1592 */
    CAN_ID_UNKNOWN_SYNTHETIC  = 0x701U  /* 1793 */
};

enum cartap_toyota_gear {
    TOYOTA_GEAR_D = 0,
    TOYOTA_GEAR_S = 1,
    TOYOTA_GEAR_N = 8,
    TOYOTA_GEAR_R = 16,
    TOYOTA_GEAR_P = 32
};

enum cartap_turn_signal {
    TOYOTA_TURN_LEFT  = 1,
    TOYOTA_TURN_RIGHT = 2,
    TOYOTA_TURN_NONE  = 3
};

struct cartap_vehicle_state {
    float steer_angle_deg;
    float steer_fraction_deg;
    int16_t steer_rate_dps;

    uint8_t brake_amount;
    uint16_t brake_force_n;
    uint8_t brake_pressed;

    float speed_kph;
    float wheel_fr_kph;
    float wheel_fl_kph;
    float wheel_rr_kph;
    float wheel_rl_kph;
    uint8_t wheel_fr_fault;
    uint8_t wheel_fl_fault;
    uint8_t wheel_rr_fault;
    uint8_t wheel_rl_fault;
    uint8_t speed_encoder;

    float rpm;
    uint8_t engine_running;

    uint8_t climate_set_point;
    uint8_t ac_state;

    uint8_t gear;
    uint8_t sport_on;
    uint8_t sport_gear_on;
    uint8_t sport_gear;
    uint8_t econ_on;
    uint8_t b_gear_engaged;
    uint8_t drive_engaged;

    uint8_t blinker_button_pressed;
    uint8_t hazard_light;
    uint8_t turn_signals;

    uint8_t meter_dimmed;
    uint8_t door_rl;
    uint8_t door_rr;
    uint8_t door_fr;
    uint8_t door_fl;
    uint8_t parking_brake;
    uint8_t seatbelt_unlatched;

    uint8_t lock_status_changed;
    uint8_t lock_status;
    uint8_t locked_via_keyfob;

    uint8_t unknown_counter;
};

static inline int32_t cartap_round_i32(float x) {
    return (x >= 0.0f) ? (int32_t)(x + 0.5f) : (int32_t)(x - 0.5f);
}

static inline float cartap_clampf(float x, float lo, float hi) {
    if (x < lo) return lo;
    if (x > hi) return hi;
    return x;
}

static inline int32_t cartap_clamp_i32(int32_t x, int32_t lo, int32_t hi) {
    if (x < lo) return lo;
    if (x > hi) return hi;
    return x;
}

/* Pure-C triangle/cubic sine wave in [-1, 1] for phase t in [0, 1) */
static inline float cartap_wave_sin(float phase_0_to_1) {
    float p = phase_0_to_1 - (float)((int32_t)phase_0_to_1);
    float x;
    float s;
    if (p < 0.0f) {
        p += 1.0f;
    }
    /* Map [0, 1) -> [-1, 1) where [0, 0.5] is positive half */
    if (p <= 0.5f) {
        x = (p * 4.0f) - 1.0f; /* -1 .. +1 */
        /* Smooth parabola 1 - x^2 */
        s = 1.0f - (x * x);
        return s;
    } else {
        x = ((p - 0.5f) * 4.0f) - 1.0f;
        s = -(1.0f - (x * x));
        return s;
    }
}

static inline void cartap_vehicle_state_init(struct cartap_vehicle_state *st) {
    if (!st) return;
    memset(st, 0, sizeof(*st));
    st->rpm = 750.0f;
    st->engine_running = 1U;
    st->climate_set_point = 22U;
    st->ac_state = 1U;
    st->gear = TOYOTA_GEAR_P;
    st->turn_signals = TOYOTA_TURN_NONE;
    st->parking_brake = 1U;
    st->lock_status = 0U;
}

static inline void cartap_scene_step(struct cartap_vehicle_state *st, uint8_t scene, uint32_t elapsed_ms) {
    float t_sec;
    float phase;
    float wave;
    if (!st) return;

    cartap_vehicle_state_init(st);
    t_sec = (float)elapsed_ms / 1000.0f;
    st->speed_encoder = (uint8_t)((elapsed_ms / 40U) & 0xFFU);
    st->unknown_counter = (uint8_t)((elapsed_ms / 1000U) & 0xFFU);

    switch (scene % SCENE_COUNT) {
    case SCENE_IDLE:
        phase = t_sec / 4.0f;
        wave = cartap_wave_sin(phase);
        st->gear = TOYOTA_GEAR_P;
        st->drive_engaged = 0U;
        st->parking_brake = 1U;
        st->speed_kph = 0.0f;
        st->rpm = 740.0f + 25.0f * wave;
        st->steer_angle_deg = 0.0f;
        st->steer_fraction_deg = 0.0f;
        st->steer_rate_dps = 0;
        st->climate_set_point = 22U;
        st->ac_state = 1U;
        break;

    case SCENE_ACCEL: {
        /* 8-second cycle: ramp 0 -> 115 km/h then coast down slightly */
        float cyc = (float)(elapsed_ms % 8000U) / 8000.0f;
        float kph;
        if (cyc < 0.7f) {
            float u = cyc / 0.7f;
            kph = 115.0f * u;
            st->rpm = 1400.0f + 3400.0f * u;
        } else {
            float u = (cyc - 0.7f) / 0.3f;
            kph = 115.0f - 35.0f * u;
            st->rpm = 4800.0f - 2100.0f * u;
        }
        st->gear = TOYOTA_GEAR_D;
        st->drive_engaged = 1U;
        st->sport_on = 1U;
        st->parking_brake = 0U;
        st->speed_kph = kph;
        st->steer_angle_deg = 4.5f * cartap_wave_sin(t_sec / 3.0f);
        st->steer_rate_dps = (int16_t)(8.0f * cartap_wave_sin((t_sec / 3.0f) + 0.25f));
        break;
    }

    case SCENE_BRAKE: {
        /* 6-second cycle: cruise 80 km/h -> hard brake to 0 km/h */
        float cyc = (float)(elapsed_ms % 6000U) / 6000.0f;
        st->gear = TOYOTA_GEAR_D;
        st->drive_engaged = 1U;
        st->parking_brake = 0U;
        if (cyc < 0.25f) {
            st->speed_kph = 80.0f;
            st->rpm = 2200.0f;
            st->brake_pressed = 0U;
            st->brake_amount = 0U;
            st->brake_force_n = 0U;
        } else if (cyc < 0.80f) {
            float u = (cyc - 0.25f) / 0.55f;
            st->speed_kph = 80.0f * (1.0f - u);
            st->rpm = 2200.0f - 1400.0f * u;
            st->brake_pressed = 1U;
            st->brake_amount = (uint8_t)(80U + (uint32_t)(130.0f * u));
            st->brake_force_n = (uint16_t)(2400U + (uint32_t)(4400.0f * u));
        } else {
            st->speed_kph = 0.0f;
            st->rpm = 760.0f;
            st->brake_pressed = 1U;
            st->brake_amount = 140U;
            st->brake_force_n = 3600U;
        }
        break;
    }

    case SCENE_TURN: {
        /* 6-second sinusoidal steering left/right +/-180 deg with turn signals */
        phase = (float)(elapsed_ms % 6000U) / 6000.0f;
        wave = cartap_wave_sin(phase);
        float deriv = cartap_wave_sin(phase + 0.25f);
        st->gear = TOYOTA_GEAR_D;
        st->drive_engaged = 1U;
        st->parking_brake = 0U;
        st->speed_kph = 42.0f;
        st->rpm = 1950.0f;
        st->steer_angle_deg = 180.0f * wave;
        st->steer_fraction_deg = 0.4f * wave;
        st->steer_rate_dps = (int16_t)(190.0f * deriv);
        if (st->steer_angle_deg > 15.0f) {
            st->turn_signals = TOYOTA_TURN_LEFT;
            st->blinker_button_pressed = 1U;
        } else if (st->steer_angle_deg < -15.0f) {
            st->turn_signals = TOYOTA_TURN_RIGHT;
            st->blinker_button_pressed = 1U;
        } else {
            st->turn_signals = TOYOTA_TURN_NONE;
            st->blinker_button_pressed = 0U;
        }
        break;
    }

    case SCENE_DOORS: {
        uint32_t step = (elapsed_ms / 1000U) % 5U;
        st->gear = TOYOTA_GEAR_P;
        st->drive_engaged = 0U;
        st->parking_brake = 1U;
        st->speed_kph = 0.0f;
        st->rpm = 750.0f;
        st->hazard_light = 1U;
        st->turn_signals = TOYOTA_TURN_NONE;
        st->seatbelt_unlatched = 1U;
        st->lock_status = 1U; /* unlocked */
        st->lock_status_changed = (step == 0U) ? 1U : 0U;
        st->door_fl = (step >= 1U) ? 1U : 0U;
        st->door_fr = (step >= 2U) ? 1U : 0U;
        st->door_rl = (step >= 3U) ? 1U : 0U;
        st->door_rr = (step >= 4U) ? 1U : 0U;
        st->climate_set_point = 57U; /* CLIMATE OFF */
        st->ac_state = 20U;          /* CLIMATE OFF */
        break;
    }
    }

    /* Wheel speeds with slight differential when turning */
    {
        float diff = cartap_clampf(st->steer_angle_deg / 180.0f, -1.0f, 1.0f) * 3.5f;
        if (st->speed_kph < 0.5f) {
            st->wheel_fl_kph = 0.0f;
            st->wheel_fr_kph = 0.0f;
            st->wheel_rl_kph = 0.0f;
            st->wheel_rr_kph = 0.0f;
        } else {
            st->wheel_fl_kph = cartap_clampf(st->speed_kph - diff, 0.0f, 250.0f);
            st->wheel_fr_kph = cartap_clampf(st->speed_kph + diff, 0.0f, 250.0f);
            st->wheel_rl_kph = cartap_clampf(st->speed_kph - diff * 0.8f, 0.0f, 250.0f);
            st->wheel_rr_kph = cartap_clampf(st->speed_kph + diff * 0.8f, 0.0f, 250.0f);
        }
    }
}

/* ID 37 (0x025) STEER_ANGLE_SENSOR, DLC 8 */
static inline void cartap_encode_steer(const struct cartap_vehicle_state *st, uint8_t data[8]) {
    int32_t raw_angle;
    int32_t raw_frac;
    int32_t raw_rate;
    uint16_t u_angle;
    uint8_t u_frac;
    uint16_t u_rate;

    memset(data, 0, 8);
    if (!st) return;

    raw_angle = cartap_clamp_i32(cartap_round_i32(cartap_clampf(st->steer_angle_deg, -500.0f, 500.0f) / 1.5f), -2048, 2047);
    raw_frac  = cartap_clamp_i32(cartap_round_i32(cartap_clampf(st->steer_fraction_deg, -0.7f, 0.7f) / 0.1f), -8, 7);
    raw_rate  = cartap_clamp_i32((int32_t)st->steer_rate_dps, -2000, 2000);

    u_angle = (uint16_t)(raw_angle & 0xFFF);
    u_frac  = (uint8_t)(raw_frac & 0xF);
    u_rate  = (uint16_t)(raw_rate & 0xFFF);

    /* STEER_ANGLE 3|12@0-: (0,3)..(1,0) */
    data[0] = (uint8_t)((u_angle >> 8) & 0x0FU);
    data[1] = (uint8_t)(u_angle & 0xFFU);

    /* STEER_FRACTION 39|4@0-: (4,7)..(4,4); STEER_RATE 35|12@0-: (4,3)..(5,0) */
    data[4] = (uint8_t)(((u_frac & 0x0FU) << 4) | ((u_rate >> 8) & 0x0FU));
    data[5] = (uint8_t)(u_rate & 0xFFU);
}

/* ID 166 (0x0A6) BRAKE, DLC 8 */
static inline void cartap_encode_brake(const struct cartap_vehicle_state *st, uint8_t data[8]) {
    int32_t raw_force;
    memset(data, 0, 8);
    if (!st) return;

    data[0] = st->brake_amount;
    raw_force = cartap_clamp_i32(cartap_round_i32((float)st->brake_force_n / 40.0f), 0, 255);
    data[2] = (uint8_t)raw_force;
}

static inline void cartap_pack_wheel_speed(float kph, uint8_t fault, uint8_t *hi_byte, uint8_t *lo_byte) {
    int32_t raw = cartap_clamp_i32(cartap_round_i32((kph + 67.67f) * 100.0f), 0, 32767);
    uint16_t u = (uint16_t)raw;
    *hi_byte = (uint8_t)((fault ? 0x80U : 0x00U) | ((u >> 8) & 0x7FU));
    *lo_byte = (uint8_t)(u & 0xFFU);
}

/* ID 170 (0x0AA) WHEEL_SPEEDS, DLC 8 */
static inline void cartap_encode_wheel_speeds(const struct cartap_vehicle_state *st, uint8_t data[8]) {
    memset(data, 0, 8);
    if (!st) return;

    cartap_pack_wheel_speed(st->wheel_fr_kph, st->wheel_fr_fault, &data[0], &data[1]);
    cartap_pack_wheel_speed(st->wheel_fl_kph, st->wheel_fl_fault, &data[2], &data[3]);
    cartap_pack_wheel_speed(st->wheel_rr_kph, st->wheel_rr_fault, &data[4], &data[5]);
    cartap_pack_wheel_speed(st->wheel_rl_kph, st->wheel_rl_fault, &data[6], &data[7]);
}

/* ID 180 (0x0B4) SPEED, DLC 8 */
static inline void cartap_encode_speed(const struct cartap_vehicle_state *st, uint8_t data[8]) {
    int32_t raw_spd;
    uint16_t u_spd;
    uint32_t sum = 0U;
    uint8_t i;

    memset(data, 0, 8);
    if (!st) return;

    raw_spd = cartap_clamp_i32(cartap_round_i32(cartap_clampf(st->speed_kph, 0.0f, 250.0f) * 100.0f), 0, 65535);
    u_spd = (uint16_t)raw_spd;

    data[4] = st->speed_encoder;
    data[5] = (uint8_t)((u_spd >> 8) & 0xFFU);
    data[6] = (uint8_t)(u_spd & 0xFFU);

    for (i = 0U; i < 7U; ++i) {
        sum += data[i];
    }
    data[7] = (uint8_t)((0xB4U + 8U + sum) & 0xFFU);
}

/* ID 452 (0x1C4) ENGINE_RPM, DLC 8 */
static inline void cartap_encode_rpm(const struct cartap_vehicle_state *st, uint8_t data[8]) {
    int32_t raw_rpm;
    uint16_t u_rpm;

    memset(data, 0, 8);
    if (!st) return;

    raw_rpm = cartap_clamp_i32(cartap_round_i32(st->rpm / 0.78125f), -32768, 32767);
    u_rpm = (uint16_t)(raw_rpm & 0xFFFF);

    data[0] = (uint8_t)((u_rpm >> 8) & 0xFFU);
    data[1] = (uint8_t)(u_rpm & 0xFFU);
    if (st->engine_running) {
        data[3] |= 0x08U; /* (3,3) */
    }
}

/* ID 560 (0x230) BRAKE_2, DLC 7 */
static inline void cartap_encode_brake2(const struct cartap_vehicle_state *st, uint8_t data[8]) {
    memset(data, 0, 8);
    if (!st) return;

    if (st->brake_pressed) {
        data[3] |= 0x04U; /* (3,2) */
    }
}

/* ID 898 (0x382) AIR_CONDITIONER, DLC 8 */
static inline void cartap_encode_climate(const struct cartap_vehicle_state *st, uint8_t data[8]) {
    memset(data, 0, 8);
    if (!st) return;

    /* CLIMATE_SET_POINT 5|6@0+ */
    data[0] = (uint8_t)(st->climate_set_point & 0x3FU);
    /* AIR_CONDITIONER_STATE 48|7@1+ */
    data[6] = (uint8_t)(st->ac_state & 0x7FU);
}

/* ID 956 (0x3BC) GEAR_PACKET, DLC 8 */
static inline void cartap_encode_gear(const struct cartap_vehicle_state *st, uint8_t data[8]) {
    memset(data, 0, 8);
    if (!st) return;

    if (st->sport_on) {
        data[0] |= 0x04U; /* (0,2) */
    }
    data[1] = (uint8_t)(st->gear & 0x3FU); /* 13|6@0+ -> (1,5)..(1,0) */
    if (st->sport_gear_on) {
        data[4] |= 0x02U; /* (4,1) */
    }
    data[4] |= (uint8_t)((st->sport_gear & 0x07U) << 4); /* (4,6)..(4,4) */

    if (st->econ_on) {
        data[5] |= 0x01U; /* (5,0) */
    }
    if (st->b_gear_engaged) {
        data[5] |= 0x02U; /* (5,1) */
    }
    if (st->drive_engaged) {
        data[5] |= 0x80U; /* (5,7) */
    }
}

/* ID 1556 (0x614) BLINKERS_STATE, DLC 8 */
static inline void cartap_encode_blinkers(const struct cartap_vehicle_state *st, uint8_t data[8]) {
    memset(data, 0, 8);
    if (!st) return;

    if (st->blinker_button_pressed) {
        data[1] |= 0x80U; /* (1,7) */
    }
    if (st->hazard_light) {
        data[3] |= 0x08U; /* (3,3) */
    }
    data[3] |= (uint8_t)((st->turn_signals & 0x03U) << 4); /* (3,5)..(3,4) */
}

/* ID 1568 (0x620) BODY_CONTROL_STATE, DLC 8 */
static inline void cartap_encode_body(const struct cartap_vehicle_state *st, uint8_t data[8]) {
    memset(data, 0, 8);
    if (!st) return;

    if (st->meter_dimmed) {
        data[4] |= 0x40U; /* (4,6) */
    }
    if (st->door_rl) {
        data[5] |= 0x04U; /* (5,2) */
    }
    if (st->door_rr) {
        data[5] |= 0x08U; /* (5,3) */
    }
    if (st->door_fr) {
        data[5] |= 0x10U; /* (5,4) */
    }
    if (st->door_fl) {
        data[5] |= 0x20U; /* (5,5) */
    }
    if (st->parking_brake) {
        data[7] |= 0x10U; /* (7,4) */
    }
    if (st->seatbelt_unlatched) {
        data[7] |= 0x40U; /* (7,6) */
    }
}

/* ID 1592 (0x638) DOOR_LOCKS, DLC 8 */
static inline void cartap_encode_door_locks(const struct cartap_vehicle_state *st, uint8_t data[8]) {
    memset(data, 0, 8);
    if (!st) return;

    if (st->lock_status_changed) {
        data[1] |= 0x80U; /* (1,7) */
    }
    if (st->lock_status) {
        data[2] |= 0x10U; /* (2,4) */
    }
    if (st->locked_via_keyfob) {
        data[2] |= 0x80U; /* (2,7) */
    }
}

/* ID 1793 (0x701) Synthetic Unknown Frame, DLC 8 */
static inline void cartap_encode_unknown(const struct cartap_vehicle_state *st, uint8_t data[8]) {
    memset(data, 0, 8);
    if (!st) return;

    data[0] = st->unknown_counter;
    data[1] = 0xCAU;
    data[2] = 0x54U;
    data[3] = 0xA9U;
    data[4] = 0x01U;
    data[5] = 0x00U;
    data[6] = (uint8_t)(st->unknown_counter ^ 0x5AU);
    data[7] = 0x7FU;
}

#ifdef __cplusplus
}
#endif

#endif /* TOYOTA_SCENES_H */
