#ifndef BLOOD_GBC_NATIVE_H
#define BLOOD_GBC_NATIVE_H

#include <stdint.h>
#include <stddef.h>
#include <stdbool.h>

// Each call runs within the selected controller bank and its shared prefix.
#define BANKED
#define NONBANKED
#define OLDCALL __sdcccall(0)
#define BANKREF(name)
#define BANKREF_EXTERN(name)

extern __at (0xc300) uint8_t blood_entry;
extern __at (0xc302) int16_t *blood_state;
extern __at (0xc304) uint16_t blood_state_len;
extern __at (0xc306) int16_t *script_memory;
extern __at (0xc308) uint16_t blood_variable_count;

// Implement this function in native/src. The GB Studio importer generates it.
void blood_dispatch(void);
#endif
