#ifndef CARTAP_WIRE_H
#define CARTAP_WIRE_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

static inline char cartap_hex_digit(uint8_t v) {
    v &= 0x0FU;
    return (v < 10U) ? (char)('0' + v) : (char)('A' + (v - 10U));
}

static inline int cartap_parse_hex_nibble(char c) {
    if (c >= '0' && c <= '9') {
        return c - '0';
    }
    if (c >= 'A' && c <= 'F') {
        return 10 + (c - 'A');
    }
    return -1;
}

static inline uint8_t cartap_xor_checksum(const char *line_1_to_29, size_t len) {
    uint8_t x = 0;
    size_t i;
    if (!line_1_to_29) {
        return 0;
    }
    for (i = 0; i < len; ++i) {
        x ^= (uint8_t)line_1_to_29[i];
    }
    return x;
}

static inline void cartap_write_hex32(char dst[8], uint32_t val) {
    int i;
    for (i = 7; i >= 0; --i) {
        dst[i] = cartap_hex_digit((uint8_t)(val & 0x0FU));
        val >>= 4;
    }
}

static inline void cartap_format_frame(char out[35], char type, uint32_t id, uint8_t dlc, const uint8_t data[8]) {
    uint8_t i;
    uint8_t csum;
    if (!out) {
        return;
    }
    if (dlc > 8U) {
        dlc = 8U;
    }

    out[0] = '$';
    out[1] = type;
    out[2] = ',';
    cartap_write_hex32(&out[3], id);
    out[11] = ',';
    out[12] = (char)('0' + dlc);
    out[13] = ',';

    for (i = 0; i < 8U; ++i) {
        uint8_t b = (data && i < dlc) ? data[i] : 0U;
        out[14U + (i * 2U)] = cartap_hex_digit((uint8_t)(b >> 4));
        out[15U + (i * 2U)] = cartap_hex_digit((uint8_t)(b & 0x0FU));
    }

    out[30] = ',';
    csum = cartap_xor_checksum(&out[1], 29U);
    out[31] = cartap_hex_digit((uint8_t)(csum >> 4));
    out[32] = cartap_hex_digit((uint8_t)(csum & 0x0FU));
    out[33] = '\n';
    out[34] = '\0';
}

static inline void cartap_format_status(char out[35], uint32_t drops, uint8_t can_state) {
    uint8_t zeros[8] = {0};
    if (can_state > 3U) {
        can_state = 3U;
    }
    cartap_format_frame(out, 'S', drops, can_state, zeros);
}

#ifdef __cplusplus
}
#endif

#endif /* CARTAP_WIRE_H */
