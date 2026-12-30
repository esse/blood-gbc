#include "blood_engine.h"

actor_t *actors;
actor_t *player_collision_actor;
UBYTE player_moving, blood_recent, tile_hit_x, tile_hit_y;
SCRIPT_CTX blood_context;
UBYTE camera_settings, player_iframes, triggers_len;
UWORD camera_x, camera_y, scroll_x, scroll_y;
const trigger_t *triggers;
static UBYTE previous_trigger;

void blood_prepare(void) {
    actors = (actor_t *)(blood_state + 32);
    blood_context.stack_ptr = blood_state + 16 + blood_argc;
    player_collision_actor = NULL;
    if (blood_entry == 0) {
        player_moving = blood_recent = player_iframes = 0;
        previous_trigger = NO_TRIGGER_COLLISON;
        blood_set_triggers();
        camera_settings = CAMERA_LOCK_FLAG;
        camera_x = PLAYER.pos.x + PX_TO_SUBPX(8);
        camera_y = PLAYER.pos.y;
        camera_offset_x = camera_offset_y = 0;
        camera_deadzone_x = camera_deadzone_y = 0;
    }
    if (blood_entry == 1) {
        if (player_iframes) --player_iframes;
        blood_recent &= joy;
        if (blood_state[1] & 15) blood_recent = blood_state[1] & 15;
        if (!blood_recent) blood_recent = joy & 15;
    }
}

// Native engines write camera centers in subpixels. Return a bounded viewport
// origin in pixels. Keep fractional state in C for slow scrolling.
static UWORD camera_axis(UWORD pos, UWORD focus, WORD offset, WORD zone,
                         UWORD half, UWORD dimension, UBYTE follow) {
    UWORD result = pos;
    if (follow) {
        WORD delta = (WORD)(focus - pos) - (offset << 5);
        WORD band = zone << 5;
        if (delta > band) result = pos + delta - band;
        else if (delta < -band) result = pos + delta + band;
    }
    if (dimension <= half * 2 || result < half) return half;
    if (result > dimension - half) return dimension - half;
    return result;
}

void blood_complete(void) {
    camera_x = camera_axis(camera_x, PLAYER.pos.x + PX_TO_SUBPX(8), camera_offset_x,
                           camera_deadzone_x, PX_TO_SUBPX(80), image_width_subpx,
                           camera_settings & CAMERA_LOCK_X_FLAG);
    camera_y = camera_axis(camera_y, PLAYER.pos.y, camera_offset_y,
                           camera_deadzone_y, PX_TO_SUBPX(72), image_height_subpx,
                           camera_settings & CAMERA_LOCK_Y_FLAG);
    blood_state[30] = scroll_x = SUBPX_TO_PX(camera_x) - 80;
    blood_state[31] = scroll_y = SUBPX_TO_PX(camera_y) - 72;
}

UBYTE tile_at(UBYTE x, UBYTE y) {
    if (x >= image_tile_width || y >= image_tile_height) return COLLISION_ALL;
    return blood_tile(x, y);
}

UBYTE tile_col_test_range_x(UBYTE mask, UBYTE y, UBYTE start, UBYTE end) {
    for (;;) {
        if (tile_at(start, y) & mask) {
            tile_hit_x = start;
            tile_hit_y = y;
            return TRUE;
        }
        if (start >= end) return FALSE;
        ++start;
    }
}

UBYTE tile_col_test_range_y(UBYTE mask, UBYTE x, UBYTE start, UBYTE end) {
    for (;;) {
        if (tile_at(x, start) & mask) {
            tile_hit_x = x;
            tile_hit_y = start;
            return TRUE;
        }
        if (start >= end) return FALSE;
        ++start;
    }
}

void point_translate_dir(upoint16_t *pos, direction_e dir, UWORD distance) {
    switch (dir) {
    case DIR_RIGHT: pos->x += distance; break;
    case DIR_LEFT: pos->x -= distance; break;
    case DIR_UP: pos->y -= distance; break;
    case DIR_DOWN: pos->y += distance; break;
    }
}

void actor_set_dir(actor_t *actor, direction_e dir, UBYTE moving) {
    actor->dir = dir;
    if (actor == actors) player_moving = moving;
}
void actor_set_anim_idle(actor_t *actor) {
    if (actor == actors) player_moving = FALSE;
}
void actor_set_anim_moving(actor_t *actor) {
    if (actor == actors) player_moving = TRUE;
}

static actor_t *overlap(upoint16_t *p, rect16_t *bounds, UBYTE noclip, UBYTE scripted, actor_t *previous) {
    actor_t *a = previous ? previous + 1 : actors + 1;
    actor_t *end = actors + actors_len;
    for (; a < end; ++a) {
        if (a->hidden || (!noclip && !a->collision_enabled) || (scripted && !a->script.bank))
            continue;
        WORD x = a->pos.x - p->x;
        WORD y = a->pos.y - p->y;
        if (x + a->bounds.right >= bounds->left && x + a->bounds.left <= bounds->right
            && y + a->bounds.bottom >= bounds->top && y + a->bounds.top <= bounds->bottom)
            return a;
    }
    return NULL;
}
actor_t *actor_overlapping_player(void) {
    return actor_overlapping_player_from(NULL);
}
actor_t *actor_overlapping_player_from(actor_t *previous) {
    return overlap(&PLAYER.pos, &PLAYER.bounds, FALSE, FALSE, previous);
}
static actor_t *ahead(UBYTE grid, UBYTE noclip, UBYTE scripted) {
    upoint16_t p = { PLAYER.pos.x, PLAYER.pos.y };
    point_translate_dir(&p, PLAYER.dir, PX_TO_SUBPX(grid));
    return overlap(&p, &PLAYER.bounds, noclip, scripted, NULL);
}
actor_t *actor_in_front_of_player(UBYTE grid, UBYTE noclip) {
    return ahead(grid, noclip, FALSE);
}
actor_t *actor_with_script_in_front_of_player(UBYTE grid) {
    return ahead(grid, TRUE, TRUE);
}
actor_t *actor_at_tile(UBYTE x, UBYTE y, UBYTE noclip) {
    upoint16_t p = { TILE_TO_SUBPX(x), TILE_TO_SUBPX(y) };
    rect16_t box = {0,255,0,255};
    return overlap(&p, &box, noclip, FALSE, NULL);
}

// Quarter-sine table with a scale of 128 and eight-bit turn angles.
static const UBYTE quarter[] = {0, 3, 6, 9, 13, 16, 19, 22, 25, 28, 31, 34, 37, 40, 43, 46, 49, 52, 55, 58, 60, 63, 66, 68, 71, 74, 76, 79, 81, 84, 86, 88, 91, 93, 95, 97, 99, 101, 103, 105, 106, 108, 110, 111, 113, 114, 116, 117, 118, 119, 121, 122, 122, 123, 124, 125, 126, 126, 127, 127, 127, 128, 128, 128, 128};
static WORD component(UBYTE angle, UBYTE distance) {
    UBYTE i = angle & 63;
    if (angle & 64) i = 64 - i;
    WORD n = ((UWORD)distance * quarter[i] + 64) >> 7;
    return angle & 128 ? -n : n;
}
void upoint_translate_angle(upoint16_t *pos, UBYTE angle, UBYTE distance) {
    pos->x += component(angle, distance);
    pos->y -= component(angle + 64, distance);
}
void actor_set_anim(actor_t *actor, UBYTE animation) {
    if (actor == actors && (blood_state[29] & 1)) {
        if (animation == ANIM_CURSOR_HOVER) blood_state[29] |= 2;
        else blood_state[29] &= ~2;
    }
}
UBYTE trigger_at_intersection(rect16_t *bounds, upoint16_t *pos) {
    UBYTE i;
    for (i = 0; i < triggers_len; ++i) {
        const trigger_t *t = triggers + i;
        if (pos->x + bounds->right < TILE_TO_SUBPX(t->x)) continue;
        if (pos->x + bounds->left >= TILE_TO_SUBPX(t->x + t->width)) continue;
        if (pos->y + bounds->bottom < TILE_TO_SUBPX(t->y)) continue;
        if (pos->y + bounds->top >= TILE_TO_SUBPX(t->y + t->height)) continue;
        return i;
    }
    return NO_TRIGGER_COLLISON;
}
void trigger_interact(UBYTE index) {
    if (index < triggers_len) blood_state[14] = (UWORD)index + 1;
}

// Ordinary entries run in Blood's edge detector after the controller returns.
// Direct interactions also work without crossing a tile boundary.
UBYTE trigger_activate_at_intersection(rect16_t *bounds, upoint16_t *pos, UBYTE force) {
    UBYTE index = trigger_at_intersection(bounds, pos);
    UBYTE entered = index != NO_TRIGGER_COLLISON && (force || index != previous_trigger);
    previous_trigger = index;
    if (entered && force) trigger_interact(index);
    return entered;
}
SCRIPT_CTX *script_execute(UBYTE bank, void *token, UWORD *handle, UBYTE count, ...) {
    (void)count;
    if (handle) *handle = SCRIPT_TERMINATED;
    if (!bank || !token) return NULL;
    if ((UWORD)token & 0x8000) trigger_interact((UBYTE)(UWORD)token);
    else blood_state[12] = (UWORD)token + 1;
    return &blood_context;
}
