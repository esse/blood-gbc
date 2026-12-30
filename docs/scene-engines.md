# GB Studio scene controllers

The [importer](gb-studio.md) chooses a controller for each scene. The generated Blood package contains the controllers that the project uses. An event can switch between different types of rooms in one ROM. [Sky Relay](../samples/sky-relay/README.md) visits these six in order.

| Scene | GB Studio type | Controller behavior |
| --- | --- | --- |
| Title | `LOGO` | Hide the player. Run the scene script, input bindings and timers. Use a scene switch to leave. |
| Terminal | `ADVENTURE` | Accelerate and slow down with the D-pad. Four- or eight-way movement, optional horizontal facing, running, a push pose and dashing. **A** interacts by default. |
| Gantry | `PLATFORM` | Walk with **Left/Right**, jump with **A** and run with **B**. Gravity, ladders, ramps, one-way platforms and optional movement abilities are described below. |
| Radio chart | `POINTNCLICK` | Move a cursor with the D-pad. The hotspot checks an exact pixel against actors and the current tile against triggers. Hover over an interactive actor or trigger and press **A** to run its script. Trigger leave scripts are unsupported here. |
| Flight | `SHMUP` | Scroll in the starting direction. Move freely or lock movement to the perpendicular axis. Attach a [projectile](#actors-and-projectiles) to an input script to fire. |
| Summit | `TOPDOWN` | Move one grid cell at a time. **A** interacts with the actor in front. `topdown_grid` can be 8 or 16 pixels. A 16-pixel move checks both tiles and can activate an intermediate trigger. |

<img src="sky-relay/jump.png" width="288" height="259" alt="The player above the gantry."> <img src="sky-relay/pulse.png" width="288" height="259" alt="A signal traveling toward a beacon in the scrolling flight scene.">

For a new scene type supplied by a plugin, choose a [base controller and hooks](plugins.md#custom-scene-types-and-event-adapters). In a permissive import an unknown type falls back to top-down movement with a warning. Use `--strict` to catch those cases before building a cartridge.

## Movement and collisions

Scene positions use 8-pixel tiles. The player's origin is at the left of the row containing the feet. Directional collision bits block individual tile edges. A cursor tests the tile under its hotspot. Controllers with continuous motion track positions in sixteenths of a pixel. They stream an extra row and column of tiles during partial scrolls. Complex projects enable CGB double speed automatically. Updates can take multiple display frames in a busy scene.

The importer reads saved `engineFieldValues`. [The controller generator](../blood_gbc/gbs/engines.py) lists the settings it consumes and their defaults. Check these against the [GB Studio engine definitions](https://github.com/chrismaltby/gb-studio/blob/f80ab72b5813650bde7451ef7c6c04d0414d7da5/appData/engine/engine.json) when bringing in a project from a different version. Unused settings and native engine patches do not change the generated code. The conversion rounds adventure and platformer speeds and acceleration from 1/4096 to 1/16 of a pixel per update.

### Collision boxes

The importer reads `boundsX`, `boundsY`, `boundsWidth` and `boundsHeight` from the saved sprite sheet. Offsets are in pixels from the actor's origin. A walking sprite with `(0, 0, 16, 8)` can pass behind another character. A box of `(0, -8, 16, 16)` also blocks the head. [Kite Harbor](../samples/harbor/assets/sprites/runner.png.gbsres) uses the smaller footprint to fit the pier. The [Sky Relay jumper](../samples/sky-relay/assets/sprites/jumper.png.gbsres) uses the taller one to clear the cargo.

Use `EVENT_ACTOR_SET_COLLISION_BOX` to change `x`, `y`, `width` and `height` for `actorId` during play. The event also accepts script values. The [plugin helper](plugins.md) takes the same arguments in that order after the actor ID. Offsets clamp to −96 through 96, and sizes to 0 through 128. A zero width or height set by an event disables the rectangle. Room setup restores the saved boxes. Missing bounds use 16×8 at the feet, a full 16×16 click target, or a centered 8×8 shot.

The [collision tests](../tests/test_hitboxes.py) cover directional walls, ceilings, ladders, ramps, actor contact, point-and-click targets, projectiles and scripted movement. Movement checks the crossed edges, including narrow obstacles between updates. Actor contact and projectile hits sample the current rectangles. Touching edges alone do not count as overlap. Very small, fast projectiles can skip a target. Scene triggers and the outer movement limits still use the controller's original grid or viewport.

### Platformer and adventure

* In a platformer, the jump buffer remembers a recent press before landing. Coyote time permits a jump just after stepping from an edge. Holding jump can change gravity and boost velocity. `FEAT_PLATFORM_DOUBLE_JUMP` enables `plat_extra_jumps`, with 255 for unlimited jumps. Jump reduction, air control, maximum fall speed and walk/run acceleration are adjustable.
* Drop through a one-way floor with **Down + Jump** by default. The project can select a tap or hold with or without the jump button. Ladders use `0x10`. Options control jumping, dropping or walking off a ladder. The supported slope tiles run from `0x20` to `0x70` and cover both directions of 45° and shallow two-tile ramps. Special corner shapes need manual review.
* `FEAT_PLATFORM_WALL_JUMP` enables a kick away from the contacted wall, a short input lock and a jump counter. `plat_wall_slide` limits descent. `FEAT_PLATFORM_FLOAT` permits gliding by holding jump or **Up**. `EVENT_PLAYER_BOUNCE` supplies low, medium and high bounces.
* `FEAT_ADVENTURE_PUSH` selects a push animation after pressing against a wall for `adv_push_delay_frames`. To actually move an object, put a push or movement event on the actor.
* `FEAT_ADVENTURE_DASH` and `FEAT_PLATFORM_DASH` enable dashing by double-tapping a direction or using the configured button or chord. The `adv_dash_` and `plat_dash_` settings control distance, duration, recovery and collision mask. A dash that can cross walls still needs clear space to land. Platformers can choose where a dash can start, when a jump may interrupt it and whether gravity applies.

### Shooter

`shooter_scroll_speed` ranges from 0 to 128 in sixteenths of a pixel per update. A value of 32 moves the camera two pixels. `SHOOTER_MOVEMENT_TYPE` selects free or perpendicular movement. `SHOOTER_TRIGGER_ACTIVATION` selects player contact or entry into the visible screen. `SHOOTER_WALL_COLLISION_GROUP` can route a wall impact to a player hit script in group 1, 2 or 3. Repeated impacts have a 20-update cooldown. A scene switch or script controls what happens at the scroll limit.

### Runtime state

Use `EVENT_ENGINE_FIELD_STORE` to copy a supported field to a variable and `EVENT_ENGINE_FIELD_SET` to change a writable field. These names are scoped to the current controller.

| Type | Read and write | Read only |
| --- | --- | --- |
| Adventure | `adv_vel_x`, `adv_vel_y`, `adv_dash_active` | `adv_state`, `adv_next_state` |
| Platformer | `plat_vel_x`, `plat_vel_y`, `plat_extra_jumps_counter`, `plat_wall_jump_counter`, `plat_float_active`, `plat_drop_through_active`, `plat_dash_active` | `plat_grounded`, `plat_wall_col`, `plat_jump_type`, `plat_state`, `plat_next_state` |
| Shooter | `shooter_scroll_speed` | — |

The `*_active` switches gate abilities compiled into the project. Enabling one at runtime requires the corresponding feature in the project settings. Adventure and platformer velocity fields use the editor's 1/4096 units with the rounding described above. Wall contact reads −1, 0 or 1. Jump type reads 0 for none, 1 for a ground jump, 2 for an extra jump, 3 for a wall jump and 4 for a float.

Use `EVENT_PLATFORMER_STATE_SET` or `EVENT_ADVENTURE_STATE_SET` to request a state on the next update. The controller checks the requested ability and physical conditions such as ladder or wall contact. Numeric state IDs start at zero in the following order.

| Platformer | Adventure |
| --- | --- |
| fall, ground, jump, dash, ladder, wall, knockback, blank, run, float | ground, dash, knockback, blank, run, push |

The corresponding `EVENT_SET_PLATFORMER_CALLBACK_SCRIPT` or `EVENT_SET_ADVENTURE_CALLBACK_SCRIPT` takes an event such as `groundEnd`, `fallStart` or `dashReady` and a `script` child. The previous state's exit handler runs before the new state's entry handler. Switching rooms ends the dispatch. Use the matching `EVENT_REMOVE_…_CALLBACK_SCRIPT` to detach a handler. Knockback has configurable X and Y velocity and duration. Blank mode suspends ordinary controls and can apply `plat_blank_grav`.

## Actors and projectiles

Actor and player events select a sprite state by ID or name, change a frame, control looping and adjust animation speed. A speed mask of 255 pauses animation. Supported movement-state settings can select run, dash, push, jump, fall, ladder, glide, wall-slide, knockback and blank poses. Only referenced states are packed into the scene.

Use `EVENT_ACTOR_SET_SPRITE` or `EVENT_PLAYER_SET_SPRITE` to replace a sheet while the scene is running. A replacement restores the new sheet's default animation, frame and [collision bounds](https://github.com/chrismaltby/gbvm/blob/90e590ab103c626e6de871b7c5700bce5d57c732/src/core/vm_actor.c#L497). States can occupy different indices on each sheet. A state missing from the current sheet uses its default pose. A state missing from every reachable sheet fails the import. The scene keeps all referenced tiles in VRAM and counts only the largest alternative against the sprite budget. Each room in `import.json` lists the actor slots, sheet IDs and states under `sprite_states`.

`EVENT_HIDE_SPRITES` and `EVENT_SHOW_SPRITES` toggle the whole sprite layer, including projectiles. Actors retain their own visibility and continue to update. `EVENT_ACTOR_EFFECTS` supports flicker, split in and split out. Flicker runs in cycles of two hidden frames followed by two visible frames. Split alternates horizontal offsets on consecutive frames. It holds the actor's collision box and camera target still, activates the actor on entry and deactivates it after a split out. The [cartridge checks](../tests/test_sprite_events.py) measure the visible positions and the collision edge after a sheet change.

Read or set position in tiles or pixels, including relative offsets. Scripted travel can move horizontally first, vertically first or along both axes. It can respect walls or other actors and lock facing per axis. Travel uses the selected movement speed. Adventure and platformer controls retain their own acceleration settings. Push moves an actor two tiles or continues until blocked, subject to the travel limit. Direction values in scripts use down 0, right 1, up 2, left 3. Start and stop events toggle an actor's update script. Collision events can enable or disable its body.

`EVENT_ACTOR_INVOKE` calls the NPC's interaction script. It runs with the target actor's own locals and plugin metadata, then returns to the caller. Recursive interaction cycles produce a diagnostic. Hide and deactivate are independent on an NPC. Showing a deactivated actor leaves it inactive until it is activated. In this runtime either flag suppresses drawing, contact and updates. Position and direction conditions can also compare two actors. Relative direction compares pixel positions. Distance uses the straight-line distance between tile origins, with widened arithmetic for large rooms.

An actor in a collision group can run contact and player hit scripts on entry. `EVENT_LAUNCH_PROJECTILE` supports [five live projectiles](https://github.com/chrismaltby/gbvm/blob/90e590ab103c626e6de871b7c5700bce5d57c732/include/projectiles.h). Choose a sprite, animation, offset, speed (0–8 pixels per update), lifetime (0–4 seconds), and a cardinal direction, actor direction, target, fixed angle or angle variable. Angle 0 points up and 64 points right. The collision mask can name the player and groups 1, 2 and 3. A projectile's own group determines the hit script. Destroy-on-hit frees the slot immediately. A piercing shot suppresses repeat hits on the same overlapping target. A launch with all slots occupied is dropped. Projectiles share the hardware sprite budget with characters.

To change weapons during play, store a definition with `EVENT_LOAD_PROJECTILE_SLOT` and fire with `EVENT_LAUNCH_PROJECTILE_SLOT`. The five definition slots are numbered 0–4 in project JSON. They are separate from the five live projectiles. Reloading a definition changes the next shot. Shots already in flight keep their original art, behavior and collision group. An empty definition produces no shot. Scene changes clear both sets of slots.

## Color transitions

Rooms with a positive `autoFadeSpeed` enter through a five-step palette fade. The importer starts the fade before the room start script. For a manually timed reveal, set the automatic speed to null and put `EVENT_FADE_IN` in the room's start script. `EVENT_FADE_OUT` hides the scene. The `fadeSpeed` argument on scene switches and stack returns controls the outgoing transition. Missing switch speeds and zero select an instant change. Speeds 1–6 hold intermediate steps for 2, 4, 8, 16, 32 or 64 display frames.

The `fade_style` field defaults to white (0). Set it to 1 for black. Scripts can also read and change the field. The [palette service](console.md) changes the background and object palettes together at VBlank. Movement pauses during a fade and timed audio continues. Explicit fade placement and automatic transition timing can differ from GB Studio. The [emulator tests](../tests/test_fades.py) compare each intermediate color against the original RGB555 image with scanline effects and sound enabled.

`EVENT_PALETTE_SET_BACKGROUND` and `EVENT_PALETTE_SET_SPRITE` accept `palette0` through `palette7`. Supply a palette ID, `keep` to leave a slot alone or `restore` to recover the original room colors, including automatically packed colors. `EVENT_PALETTE_SET_UI` uses `palette` and updates the slot used by the dialogue window. If that slot is shared, background tiles using it change too. Games that switch palettes reserve 128 bytes in WRAM for the working colors. A change made during a blackout appears when the room fades in. Entering a new room loads that room's colors.

## Camera and parallax

`scrollBounds` gives a rectangle in tiles that must fit the 20×18-tile screen inside the map. The report's `camera_bounds` lists the resulting allowable camera origins. Set or move the camera to a top-left position in tiles or pixels. An explicit pan releases following. Speed zero jumps to the target. Lock either or both axes to follow again, with optional directional scroll restrictions. Scripts can set bounds, offsets and dead zones, and apply horizontal, vertical or diagonal shake. The shooter continues its forced scroll.

The scene's `parallax` list can have up to three horizontal bands. The first bands give their height in tiles and the final one fills the rest of the display. Speed 0 follows the camera. Each increment from 1 to 8 halves horizontal travel again. Values 127 and 128 fix the band horizontally. Upper bands keep their screen Y position. The lowest band follows vertical travel.

```json
[
  { "height": 3, "speed": 127 },
  { "height": 5, "speed": 2 },
  { "height": 0, "speed": 0 }
]
```

This keeps a three-row status strip in place while the distant skyline moves at a quarter of the foreground speed. The [display runtime](../blood_gbc/parallax.asm) changes scroll registers at scanline boundaries. The [parallax tests](../tests/test_parallax.py) compare the pixels against slices of the source image while tracker music and a sampled sound play.

## Emulator inspection

Read WRAM starting at `$C100` while playing an imported game. The following offsets are decimal. A project that never uses a field may omit the corresponding writes.

| Offset | Meaning |
| --- | --- |
| 0–3 | Scene index, player X and Y in tiles, pose direction (right 0, left 1, up 2, down 3) |
| 4–7 | Window mode, low byte of scalar slot 0, camera X and Y in tiles |
| 8–15 | Four little-endian 16-bit pixel positions for player X, player Y, camera X and camera Y, in games with continuous movement or camera controls |
| 16 | Controller ID. Top-down 0, logo 1, adventure 2, platformer 3, point and click 4, shooter 5 |
| 17–18 | Grounded and on-ladder flags for games with continuous movement |

See the [six-controller test](../tests/test_engines.py), [complete route](../tests/test_sky_relay.py), and GB Studio's [scene types](https://www.gbstudio.dev/docs/project-editor/scenes/types/), [collisions](https://www.gbstudio.dev/docs/project-editor/scenes/collisions/) and [scene settings](https://www.gbstudio.dev/docs/project-editor/scenes/).
