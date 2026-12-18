#include <assert.h>
#include <stdio.h>
#include <string.h>

#include "cartap_proto.h"

static void make_signed_line(char out[35], const char body29[30])
{
	static const char hex[] = "0123456789ABCDEF";
	uint8_t csum = cartap_xor_checksum(body29, 0, 28);

	out[0] = '$';
	memcpy(&out[1], body29, 29);
	out[30] = ',';
	out[31] = hex[(csum >> 4) & 0x0F];
	out[32] = hex[csum & 0x0F];
	out[33] = '\n';
	out[34] = '\0';
}

static void test_valid_standard_frame(void)
{
	const char *exact = "$F,000001C4,8,07D0120000000000,54\n";
	struct cartap_parsed_line p;
	enum cartap_parse_res res;
	char line[35];

	/* 34-char with trailing '\n' */
	res = cartap_parse_line(exact, strlen(exact), &p);
	assert(res == CARTAP_OK_FRAME);
	assert(p.type == 'F');
	assert(p.id == 0x1C4u);
	assert(p.dlc == 8);
	assert(p.checksum == 0x54);
	assert(p.data[0] == 0x07 && p.data[1] == 0xD0 && p.data[2] == 0x12);
	for (int i = 3; i < 8; i++)
		assert(p.data[i] == 0x00);

	/* 33-char without trailing '\n' */
	res = cartap_parse_line(exact, 33, &p);
	assert(res == CARTAP_OK_FRAME);
	assert(p.id == 0x1C4u);

	/* Max 11-bit ID 0x7FF, DLC=4 with trailing bytes zeroed */
	make_signed_line(line, "F,000007FF,4,11223344AABBCCDD");
	res = cartap_parse_line(line, 34, &p);
	assert(res == CARTAP_OK_FRAME);
	assert(p.id == 0x7FFu);
	assert(p.dlc == 4);
	assert(p.data[0] == 0x11 && p.data[1] == 0x22 &&
	       p.data[2] == 0x33 && p.data[3] == 0x44);
	assert(p.data[4] == 0 && p.data[5] == 0 &&
	       p.data[6] == 0 && p.data[7] == 0);

	/* DLC=0 */
	make_signed_line(line, "F,00000000,0,0000000000000000");
	res = cartap_parse_line(line, 34, &p);
	assert(res == CARTAP_OK_FRAME);
	assert(p.id == 0);
	assert(p.dlc == 0);
}

static void test_valid_extended_frame(void)
{
	struct cartap_parsed_line p;
	char line[35];

	make_signed_line(line, "E,1FFFFFFF,8,0123456789ABCDEF");
	assert(cartap_parse_line(line, 34, &p) == CARTAP_OK_FRAME);
	assert(p.type == 'E');
	assert(p.id == 0x1FFFFFFFu);
	assert(p.dlc == 8);
	assert(p.data[0] == 0x01 && p.data[7] == 0xEF);

	make_signed_line(line, "E,12345678,3,AABBCC0000000000");
	assert(cartap_parse_line(line, 34, &p) == CARTAP_OK_FRAME);
	assert(p.id == 0x12345678u);
	assert(p.dlc == 3);
	assert(p.data[2] == 0xCC && p.data[3] == 0x00);
}

static void test_valid_status_frames(void)
{
	struct cartap_parsed_line p;
	char line[35];

	for (int s = 0; s <= 3; s++) {
		char body[30];
		snprintf(body, sizeof(body), "S,0000002A,%d,0000000000000000", s);
		make_signed_line(line, body);
		assert(cartap_parse_line(line, 34, &p) == CARTAP_OK_STATUS);
		assert(p.type == 'S');
		assert(p.id == 0x2Au);
		assert(p.dlc == (uint8_t)s);
	}

	make_signed_line(line, "S,FFFFFFFF,2,0000000000000000");
	assert(cartap_parse_line(line, 34, &p) == CARTAP_OK_STATUS);
	assert(p.id == 0xFFFFFFFFu);
	assert(p.dlc == 2);
}

static void test_error_categories_and_precedence(void)
{
	char line[40];
	struct cartap_parsed_line p;

	/* 1. TOO_LONG takes precedence over prefix/format/checksum */
	assert(cartap_parse_line("X_INVALID_34_CHARS_NO_NEWLINE_AAAA", 34, &p) == CARTAP_ERR_TOO_LONG);
	assert(cartap_parse_line("$F,000001C4,8,07D0120000000000,54X\n", 35, &p) == CARTAP_ERR_TOO_LONG);

	/* 2. SHORT_OR_PREFIX takes precedence over format/checksum */
	assert(cartap_parse_line(NULL, 10, &p) == CARTAP_ERR_SHORT_OR_PREFIX);
	assert(cartap_parse_line("", 0, &p) == CARTAP_ERR_SHORT_OR_PREFIX);
	assert(cartap_parse_line("\n", 1, &p) == CARTAP_ERR_SHORT_OR_PREFIX);
	assert(cartap_parse_line("$F,000001C4,8,07D0120000000000,5", 32, &p) == CARTAP_ERR_SHORT_OR_PREFIX);
	assert(cartap_parse_line("$F,000001C4,8,07D0120000000000,5\n", 33, &p) == CARTAP_ERR_SHORT_OR_PREFIX);
	assert(cartap_parse_line("#F,000001C4,8,07D0120000000000,54\n", 34, &p) == CARTAP_ERR_SHORT_OR_PREFIX);

	/* 3. FORMAT: bad type, bad commas, lowercase hex, non-hex (even if checksum matches) */
	make_signed_line(line, "X,000001C4,8,07D0120000000000");
	assert(cartap_parse_line(line, 34, &p) == CARTAP_ERR_FORMAT);

	make_signed_line(line, "F;000001C4,8,07D0120000000000");
	assert(cartap_parse_line(line, 34, &p) == CARTAP_ERR_FORMAT);
	make_signed_line(line, "F,000001C4;8,07D0120000000000");
	assert(cartap_parse_line(line, 34, &p) == CARTAP_ERR_FORMAT);
	make_signed_line(line, "F,000001C4,8;07D0120000000000");
	assert(cartap_parse_line(line, 34, &p) == CARTAP_ERR_FORMAT);
	memcpy(line, "$F,000001C4,8,07D0120000000000;54\n", 34);
	assert(cartap_parse_line(line, 34, &p) == CARTAP_ERR_FORMAT);

	/* Lowercase hex rejected as FORMAT even with matching checksum */
	make_signed_line(line, "F,000001c4,8,07D0120000000000");
	assert(cartap_parse_line(line, 34, &p) == CARTAP_ERR_FORMAT);
	make_signed_line(line, "F,000001C4,a,07D0120000000000");
	assert(cartap_parse_line(line, 34, &p) == CARTAP_ERR_FORMAT);
	make_signed_line(line, "F,000001C4,8,07d0120000000000");
	assert(cartap_parse_line(line, 34, &p) == CARTAP_ERR_FORMAT);
	memcpy(line, "$F,000001C4,8,07D0120000000000,5a\n", 34);
	assert(cartap_parse_line(line, 34, &p) == CARTAP_ERR_FORMAT);
	make_signed_line(line, "F,000001G4,8,07D0120000000000");
	assert(cartap_parse_line(line, 34, &p) == CARTAP_ERR_FORMAT);

	/* 4. CHECKSUM takes precedence over Range (DLC/ID) */
	memcpy(line, "$F,000001C4,8,07D0120000000000,55\n", 34);
	assert(cartap_parse_line(line, 34, &p) == CARTAP_ERR_CHECKSUM);
	memcpy(line, "$F,00000FFF,F,07D0120000000000,00\n", 34);
	assert(cartap_parse_line(line, 34, &p) == CARTAP_ERR_CHECKSUM);

	/* 5. DLC_OR_ID range errors (with valid checksums) */
	make_signed_line(line, "F,00000800,8,0000000000000000");
	assert(cartap_parse_line(line, 34, &p) == CARTAP_ERR_DLC_OR_ID);
	make_signed_line(line, "F,000001C4,9,0000000000000000");
	assert(cartap_parse_line(line, 34, &p) == CARTAP_ERR_DLC_OR_ID);
	make_signed_line(line, "F,000001C4,F,0000000000000000");
	assert(cartap_parse_line(line, 34, &p) == CARTAP_ERR_DLC_OR_ID);

	make_signed_line(line, "E,20000000,8,0000000000000000");
	assert(cartap_parse_line(line, 34, &p) == CARTAP_ERR_DLC_OR_ID);
	make_signed_line(line, "E,1FFFFFFF,9,0000000000000000");
	assert(cartap_parse_line(line, 34, &p) == CARTAP_ERR_DLC_OR_ID);

	make_signed_line(line, "S,00000000,4,0000000000000000");
	assert(cartap_parse_line(line, 34, &p) == CARTAP_ERR_DLC_OR_ID);
	make_signed_line(line, "S,00000000,A,0000000000000000");
	assert(cartap_parse_line(line, 34, &p) == CARTAP_ERR_DLC_OR_ID);

	/* Only F, E and S are accepted types */
	make_signed_line(line, "D,00000000,8,2020202020202020");
	assert(cartap_parse_line(line, 34, &p) == CARTAP_ERR_FORMAT);
}

int main(void)
{
	test_valid_standard_frame();
	test_valid_extended_frame();
	test_valid_status_frames();
	test_error_categories_and_precedence();
	printf("test_proto: ALL PASSED\n");
	return 0;
}
