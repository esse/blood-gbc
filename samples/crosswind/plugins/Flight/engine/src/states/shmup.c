#include "actor.h"
#include "input.h"

#define CRUISE_SPEED 24
#define BRAKE_SPEED 24

static BYTE wind[8];

void set_weather(void) {
    for (UBYTE i = 0; i != 8; ++i) wind[i] = (BYTE)blood_arg(i);
}

void shmup_init(void) BANKED {
    script_memory[2] = 0;
    PLAYER.dir = DIR_RIGHT;
    camera_offset_x = -48;
}

void shmup_update(void) BANKED {
    // Keep the gust phase in a saved project variable. The load callback
    // reconstructs the wind table from the JavaScript event parameters.
    UBYTE phase = (UBYTE)script_memory[2];
    WORD y = PLAYER.pos.y + wind[phase >> 5];
    script_memory[2] = (UBYTE)(phase + 1);
    if (INPUT_UP) y -= PX_TO_SUBPX(2);
    if (INPUT_DOWN) y += PX_TO_SUBPX(2);
    if (y < 256) y = 256;
    if (y > 4096) y = 4096;
    PLAYER.pos.y = y;
    PLAYER.pos.x += INPUT_B ? BRAKE_SPEED : CRUISE_SPEED;
    if (PLAYER.pos.x >= TILE_TO_SUBPX(52)) {
        PLAYER.pos.x = TILE_TO_SUBPX(5);
        PLAYER.pos.y = TILE_TO_SUBPX(12);
        blood_change_scene(2);
    }
}
