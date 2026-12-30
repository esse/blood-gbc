#ifndef BLOOD_ENGINE_H
#define BLOOD_ENGINE_H
#include "blood.h"
#include "blood_config.h"

typedef uint8_t UBYTE, UINT8;
typedef int8_t BYTE, INT8;
typedef uint16_t UWORD, UINT16;
typedef int16_t WORD, INT16;
typedef uint32_t ULONG, UINT32;
typedef int32_t LONG, INT32;
typedef uint8_t BOOLEAN;
#define NINTENDO 1
#define TRUE 1
#define FALSE 0
#define UWORD_MAX 65535u
#define MIN(a,b) ((a) < (b) ? (a) : (b))
#define MAX(a,b) ((a) > (b) ? (a) : (b))
#define CLAMP(n,l,h) MIN(MAX(n,l),h)
#define ARRAY_LEN(a) (sizeof(a) / sizeof((a)[0]))
#define VM_CALL OLDCALL
#define VM_CALL_NONBANKED OLDCALL

typedef struct { UWORD x, y; } upoint16_t;
typedef struct { WORD x, y; } point16_t;
typedef struct { WORD left, right, top, bottom; } rect16_t;
typedef struct { UWORD bank; void *ptr; } far_ptr_t;
typedef uint16_t direction_e;
enum { DIR_DOWN, DIR_RIGHT, DIR_UP, DIR_LEFT, DIR_NONE };
#define FLIPPED_DIR(d) ((d) ^ 2)
#define IS_DIR_HORIZONTAL(d) ((d) & 1)
#define IS_DIR_VERTICAL(d) (!((d) & 1))
// GBVM measures position in 1/32 pixel units. Blood's motion controllers
// use 1/16 internally. The bridge preserves the extra bit between updates.
#define PX_TO_SUBPX(n) ((UWORD)(n) << 5)
#define SUBPX_TO_PX(n) ((UWORD)(n) >> 5)
#define TILE_TO_SUBPX(n) ((UWORD)(n) << 8)
#define SUBPX_TO_TILE(n) ((UBYTE)((UWORD)(n) >> 8))
#define SUBPX_TO_TILE16(n) ((UBYTE)((UWORD)(n) >> 9))
#define TILE_TO_PX(n) ((UWORD)(n) << 3)
#define PX_TO_TILE(n) ((UBYTE)((UWORD)(n) >> 3))
#define SUBPX_SNAP_PX(n) ((n) & 0xffe0u)
#define SUBPX_SNAP_TILE(n) ((n) & 0xff00u)
#define SUBPX_SNAP_TILE16(n) ((n) & 0xfe00u)
#define SUBPX_PX_REMAINDER(n) ((n) & 31)
#define SUBPX_TILE_REMAINDER(n) ((n) & 255)
#define EXCLUSIVE_OFFSET(n) ((n) + 1)
#define ON_8PX_GRID(p) (!(((p).x | (p).y) & 255))
#define ON_16PX_GRID(p) (!(((p).x | ((p).y - 256)) & 511))
#define ANGLE_0DEG 0
#define ANGLE_45DEG 32
#define ANGLE_90DEG 64
#define ANGLE_135DEG 96
#define ANGLE_180DEG 128
#define ANGLE_225DEG 160
#define ANGLE_270DEG 192
#define ANGLE_315DEG 224
#define SCREEN_WIDTH 160
#define SCREEN_HEIGHT 144
#define SCREEN_WIDTH_HALF 80
#define SCREEN_HEIGHT_HALF 72
#define IS_FRAME_ODD (game_time & 1)
#define IS_FRAME_EVEN (!IS_FRAME_ODD)
#define image_width_subpx TILE_TO_SUBPX(image_tile_width)
#define image_height_subpx TILE_TO_SUBPX(image_tile_height)
#define CAMERA_LOCK_X_FLAG 1
#define CAMERA_LOCK_Y_FLAG 2
#define CAMERA_LOCK_FLAG 3
extern UBYTE camera_settings, player_iframes;
extern UWORD camera_x, camera_y, scroll_x, scroll_y;

// Each actor occupies 14 words. C and Blood share this layout only while
// blood_dispatch is running. Actor zero is the player.
typedef struct {
    upoint16_t pos;
    direction_e dir;
    UWORD move_speed, hidden, collision_enabled;
    rect16_t bounds;
    UWORD collision_group;
    far_ptr_t script;
    UWORD flags;
} actor_t;
typedef char blood_actor_size[(sizeof(actor_t) == 28) ? 1 : -1];
extern actor_t *actors;
#define PLAYER (actors[0])
extern UBYTE player_moving;
extern actor_t *player_collision_actor;
#define joy ((UBYTE)blood_state[0])
#define last_joy ((UBYTE)blood_state[2])
#define game_time (*(UBYTE *)(blood_state + 3))
#define blood_scene ((UBYTE)blood_state[4])
#define image_tile_width ((UBYTE)blood_state[5])
#define image_tile_height ((UBYTE)blood_state[6])
#define image_width ((UWORD)image_tile_width << 3)
#define image_height ((UWORD)image_tile_height << 3)
#define actors_len ((UBYTE)blood_state[7])
#define blood_vx blood_state[8]
#define blood_vy blood_state[9]
#define blood_dx blood_state[10]
#define blood_dy blood_state[11]
#define blood_interact() (blood_state[12] = 1)
#define blood_change_scene(n) (blood_state[13] = (n))
#define blood_argc ((UBYTE)blood_state[15])
#define blood_arg(n) (blood_state[16 + (n)])
#define camera_offset_x blood_state[24]
#define camera_offset_y blood_state[25]
#define camera_deadzone_x blood_state[26]
#define camera_deadzone_y blood_state[27]

#define J_RIGHT 1
#define J_LEFT 2
#define J_UP 4
#define J_DOWN 8
#define J_A 16
#define J_B 32
#define J_SELECT 64
#define J_START 128
#define INPUT_DPAD 15
#define INPUT_RIGHT (joy & J_RIGHT)
#define INPUT_LEFT (joy & J_LEFT)
#define INPUT_UP (joy & J_UP)
#define INPUT_DOWN (joy & J_DOWN)
#define INPUT_A (joy & J_A)
#define INPUT_B (joy & J_B)
#define INPUT_SELECT (joy & J_SELECT)
#define INPUT_START (joy & J_START)
#define INPUT_PRESSED(mask) (blood_state[1] & (mask))
#define INPUT_A_PRESSED INPUT_PRESSED(J_A)
#define INPUT_B_PRESSED INPUT_PRESSED(J_B)
#define INPUT_SELECT_PRESSED INPUT_PRESSED(J_SELECT)
#define INPUT_START_PRESSED INPUT_PRESSED(J_START)
#define INPUT_UP_PRESSED INPUT_PRESSED(J_UP)
#define INPUT_RIGHT_PRESSED INPUT_PRESSED(J_RIGHT)
#define INPUT_DOWN_PRESSED INPUT_PRESSED(J_DOWN)
#define INPUT_LEFT_PRESSED INPUT_PRESSED(J_LEFT)
#define INPUT_RECENT_LEFT (blood_recent & J_LEFT)
#define INPUT_RECENT_RIGHT (blood_recent & J_RIGHT)
#define INPUT_RECENT_UP (blood_recent & J_UP)
#define INPUT_RECENT_DOWN (blood_recent & J_DOWN)
extern UBYTE blood_recent;

typedef struct SCRIPT_CTX { WORD *stack_ptr; } SCRIPT_CTX;
extern SCRIPT_CTX blood_context;
#define FN_ARG0 (-1)
#define FN_ARG1 (-2)
#define FN_ARG2 (-3)
#define FN_ARG3 (-4)
#define FN_ARG4 (-5)
#define FN_ARG5 (-6)
#define FN_ARG6 (-7)
#define FN_ARG7 (-8)
#define VM_REF_TO_PTR(i) ((void *)((i) < 0 ? THIS->stack_ptr + (i) : script_memory + (i)))

#define COLLISION_TOP 1
#define COLLISION_BOTTOM 2
#define COLLISION_LEFT 4
#define COLLISION_RIGHT 8
#define COLLISION_ALL 15
#define TILE_PROP_LADDER 16
#define COLLISION_GROUP_NONE 0
#define COLLISION_GROUP_PLAYER 1
#define COLLISION_GROUP_1 2
#define COLLISION_GROUP_2 4
#define COLLISION_GROUP_3 8
#define ACTOR_FLAG_DISABLED 0x40
#define CHK_FLAG(value, mask) ((value) & (mask))
#define SET_FLAG(value, mask) ((value) |= (mask))
#define CLR_FLAG(value, mask) ((value) &= ~(mask))
#define COLLISION_GROUP_MASK 15
#define COLLISION_GROUP_FLAG_SOLID 128
#define COLLISION_GROUP_FLAG_PLATFORM 64
#define ANIM_JUMP_LEFT 0
#define ANIM_JUMP_RIGHT 2
#define ANIM_CLIMB 6
#define WORD_MIN (-32767 - 1)
#define WORD_MAX 32767
#define IS_NEG(n) ((UBYTE)(n) & 128)
#define DIV_2(n) ((n) >> 1)
#define SCRIPT_TERMINATED 0x8000
typedef struct { UBYTE script_bank; UBYTE *script_addr; UWORD handle; } script_event_t;
#define PLAYER_HURT_IFRAMES 30
#define NO_TRIGGER_COLLISON 255
#define NO_TRIGGER_COLLISION 255
#define ANIM_CURSOR 0
#define ANIM_CURSOR_HOVER 1
typedef struct { UBYTE x, y, width, height; far_ptr_t script; } trigger_t;
extern const trigger_t *triggers;
extern UBYTE triggers_len;
void blood_set_triggers(void);
UBYTE trigger_at_intersection(rect16_t *bounds, upoint16_t *pos);
void trigger_interact(UBYTE index);
void upoint_translate_angle(upoint16_t *pos, UBYTE angle, UBYTE distance);
void actor_set_anim(actor_t *actor, UBYTE animation);
void blood_complete(void);
extern UBYTE tile_hit_x, tile_hit_y;
void blood_prepare(void);
UBYTE blood_tile(UBYTE x, UBYTE y);
UBYTE tile_at(UBYTE x, UBYTE y);
UBYTE tile_col_test_range_x(UBYTE mask, UBYTE y, UBYTE start, UBYTE end);
UBYTE tile_col_test_range_y(UBYTE mask, UBYTE x, UBYTE start, UBYTE end);
void point_translate_dir(upoint16_t *pos, direction_e dir, UWORD distance);
void actor_set_dir(actor_t *actor, direction_e dir, UBYTE moving);
void actor_set_anim_idle(actor_t *actor);
void actor_set_anim_moving(actor_t *actor);
#define actor_stop_anim(a) actor_set_anim_idle(a)
#define player_register_collision_with(a) (player_collision_actor = (a))
actor_t *actor_overlapping_player(void);
actor_t *actor_overlapping_player_from(actor_t *previous);
actor_t *actor_in_front_of_player(UBYTE grid, UBYTE include_noclip);
actor_t *actor_with_script_in_front_of_player(UBYTE grid);
actor_t *actor_at_tile(UBYTE x, UBYTE y, UBYTE include_noclip);
UBYTE trigger_activate_at_intersection(rect16_t *bounds, upoint16_t *pos, UBYTE force);
SCRIPT_CTX *script_execute(UBYTE bank, void *token, UWORD *handle, UBYTE count, ...);
#endif
