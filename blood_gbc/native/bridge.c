#include "blood.h"

__at (0xc300) uint8_t blood_entry;
__at (0xc302) int16_t *blood_state;
__at (0xc304) uint16_t blood_state_len;
__at (0xc306) int16_t *script_memory;
__at (0xc308) uint16_t blood_variable_count;
