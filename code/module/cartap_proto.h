#ifndef CARTAP_PROTO_H
#define CARTAP_PROTO_H

#ifdef __KERNEL__
#include <linux/types.h>
#include <linux/string.h>
#else
#include <stdint.h>
#include <stddef.h>
#include <stdbool.h>
#include <string.h>
#endif

#define CARTAP_LINE_PAYLOAD_LEN 33
#define CARTAP_WIRE_LINE_LEN    34

enum cartap_parse_res {
	CARTAP_OK_FRAME = 0,
	CARTAP_OK_STATUS,
	CARTAP_ERR_SHORT_OR_PREFIX, /* len != 33 before '\n' (too short) or buf[0] != '$' */
	CARTAP_ERR_TOO_LONG,        /* > 33 chars arrived before '\n' */
	CARTAP_ERR_FORMAT,          /* bad type char, missing commas at 2/11/13/30, lowercase or non-hex digits */
	CARTAP_ERR_DLC_OR_ID,       /* F id > 0x7FF, E id > 0x1FFFFFFF, DLC > 8, S state > 3 */
	CARTAP_ERR_CHECKSUM,        /* XOR of indices 1..29 != parsed hex at 31..32 */
};

struct cartap_parsed_line {
	char type;
	uint32_t id;
	uint8_t dlc;
	uint8_t data[8];
	uint8_t checksum;
};

static inline int cartap_hex_val(char c)
{
	if (c >= '0' && c <= '9')
		return (int)(c - '0');
	if (c >= 'A' && c <= 'F')
		return (int)(c - 'A' + 10);
	return -1;
}

static inline uint8_t cartap_xor_checksum(const char *buf, size_t start, size_t end_inclusive)
{
	uint8_t x = 0;
	size_t i;

	for (i = start; i <= end_inclusive; i++)
		x ^= (uint8_t)buf[i];
	return x;
}

/*
 * Parse a 33-char payload (or 34-char '\n'-terminated wire line).
 * Validation precedence:
 *   1. Length > 33 before '\n' -> CARTAP_ERR_TOO_LONG
 *   2. Length != 33 before '\n' OR buf[0] != '$' -> CARTAP_ERR_SHORT_OR_PREFIX
 *   3. Missing commas / unknown type / non-uppercase-hex -> CARTAP_ERR_FORMAT
 *   4. Checksum mismatch -> CARTAP_ERR_CHECKSUM
 *   5. Range check -> CARTAP_ERR_DLC_OR_ID
 */
static inline enum cartap_parse_res cartap_parse_line(const char *buf, size_t len,
						      struct cartap_parsed_line *out)
{
	size_t i;
	int nib;
	int hi;
	int lo;
	uint32_t id = 0;
	uint8_t dlc = 0;
	uint8_t csum_expected;
	uint8_t csum_actual;
	uint8_t data_tmp[8];
	char type;

	if (!buf)
		return CARTAP_ERR_SHORT_OR_PREFIX;

	if (len > 0 && buf[len - 1] == '\n')
		len--;

	/* 1. Length > 33 */
	if (len > CARTAP_LINE_PAYLOAD_LEN)
		return CARTAP_ERR_TOO_LONG;

	/* 2. Length != 33 or missing '$' prefix */
	if (len != CARTAP_LINE_PAYLOAD_LEN || buf[0] != '$')
		return CARTAP_ERR_SHORT_OR_PREFIX;

	/* 3. Format: delimiters, type char, strict uppercase hex */
	if (buf[2] != ',' || buf[11] != ',' || buf[13] != ',' || buf[30] != ',')
		return CARTAP_ERR_FORMAT;

	type = buf[1];
	if (type != 'F' && type != 'E' && type != 'S')
		return CARTAP_ERR_FORMAT;

	for (i = 3; i <= 10; i++) {
		nib = cartap_hex_val(buf[i]);
		if (nib < 0)
			return CARTAP_ERR_FORMAT;
		id = (id << 4) | (uint32_t)nib;
	}

	nib = cartap_hex_val(buf[12]);
	if (nib < 0)
		return CARTAP_ERR_FORMAT;
	dlc = (uint8_t)nib;

	for (i = 0; i < 8; i++) {
		hi = cartap_hex_val(buf[14 + i * 2]);
		lo = cartap_hex_val(buf[15 + i * 2]);
		if (hi < 0 || lo < 0)
			return CARTAP_ERR_FORMAT;
		data_tmp[i] = (uint8_t)((hi << 4) | lo);
	}

	hi = cartap_hex_val(buf[31]);
	lo = cartap_hex_val(buf[32]);
	if (hi < 0 || lo < 0)
		return CARTAP_ERR_FORMAT;
	csum_expected = (uint8_t)((hi << 4) | lo);

	/* 4. XOR Checksum over indices 1..29 */
	csum_actual = cartap_xor_checksum(buf, 1, 29);
	if (csum_actual != csum_expected)
		return CARTAP_ERR_CHECKSUM;

	/* 5. Range checks */
	if (type == 'F') {
		if (id > 0x7FFu || dlc > 8u)
			return CARTAP_ERR_DLC_OR_ID;
	} else if (type == 'E') {
		if (id > 0x1FFFFFFFu || dlc > 8u)
			return CARTAP_ERR_DLC_OR_ID;
	} else { /* 'S' */
		if (dlc > 3u)
			return CARTAP_ERR_DLC_OR_ID;
	}

	if (out) {
		memset(out, 0, sizeof(*out));
		out->type = type;
		out->id = id;
		out->dlc = dlc;
		out->checksum = csum_expected;
		if (type == 'F' || type == 'E') {
			for (i = 0; i < dlc; i++)
				out->data[i] = data_tmp[i];
		} else {
			for (i = 0; i < 8; i++)
				out->data[i] = data_tmp[i];
		}
	}

	if (type == 'S')
		return CARTAP_OK_STATUS;
	return CARTAP_OK_FRAME;
}

#endif /* CARTAP_PROTO_H */
