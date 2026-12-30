"""Engine manifest values, compile-time switches and live C global variables."""

from __future__ import annotations

import re

from .. import CompileError
from .project import number, objects

# Core field defaults for standalone state sources that lack engine.json.
# A supplied engine manifest overrides these values and can add more fields.
DEFAULTS = {
    "topdown_grid": 8,
    "shooter_scroll_speed": 32,
    "adv_walk_vel": 4096,
    "adv_walk_acc": 1024,
    "adv_dec": 1024,
    "adv_turn_acc": 712,
    "adv_run_vel": 6144,
    "adv_run_acc": 512,
    "adv_knockback_vel_x": 6144,
    "adv_knockback_vel_y": 6144,
    "adv_knockback_frames": 10,
    "adv_dash_active": 1,
    "adv_dash_mask": 255,
    "adv_dash_dist": 2048,
    "adv_dash_frames": 15,
    "adv_dash_ready_frames": 10,
    "adv_dash_deadzone": 32,
    "adv_push_delay_frames": 5,
    "plat_walk_vel": 6400,
    "plat_walk_acc": 152,
    "plat_min_vel": 304,
    "plat_turn_acc": 712,
    "plat_dec": 208,
    "plat_grav": 1792,
    "plat_max_fall_vel": 20000,
    "plat_air_dec": 208,
    "plat_air_control": 1,
    "plat_turn_control": 1,
    "plat_run_vel": 10496,
    "plat_run_acc": 228,
    "plat_jump_vel": 16384,
    "plat_hold_grav": 512,
    "plat_jump_hold_frames": 1,
    "plat_coyote_frames": 2,
    "plat_jump_buffer_frames": 2,
    "plat_extra_jumps": 1,
    "plat_wall_jump_max": 1,
    "plat_wall_kick": 600,
    "plat_wall_slide_vel": 1792,
    "plat_drop_through_active": 1,
    "plat_float_active": 1,
    "plat_float_vel": 912,
    "plat_climb_vel": 4000,
    "plat_dash_active": 1,
    "plat_dash_from": 3,
    "plat_dash_mask": 255,
    "plat_dash_dist": 2048,
    "plat_dash_frames": 15,
    "plat_dash_ready_frames": 10,
}
FEATURES = {
    "PLATFORM": (
        "RUN",
        "JUMP",
        "COYOTE_TIME",
        "DROP_THROUGH",
        "LADDERS",
        "LADDERS_HOP",
        "LADDERS_DROP",
        "LADDERS_WALK_OFF",
        "SLOPES",
        "KNOCKBACK",
        "BLANK",
    ),
    "ADVENTURE": ("KNOCKBACK", "BLANK"),
}
TYPES = {
    "BYTE": (-128, 127),
    "INT8": (-128, 127),
    "int8_t": (-128, 127),
    "UBYTE": (0, 255),
    "UINT8": (0, 255),
    "uint8_t": (0, 255),
    "WORD": (-32768, 32767),
    "INT16": (-32768, 32767),
    "int16_t": (-32768, 32767),
    "UWORD": (0, 65535),
    "UINT16": (0, 65535),
    "uint16_t": (0, 65535),
}
SYMBOL = re.compile(r"[A-Za-z_]\w{0,79}", re.ASCII)
DECL = re.compile(r"^(?:" + r"|".join(TYPES) + r")\s+([A-Za-z_]\w*)\s*(?:;|=)", re.MULTILINE)


def numeric(value):
    return type(value) in (bool, int, float) or (
        isinstance(value, str) and re.fullmatch(r"-?\d{1,5}", value)
    )


class Fields:
    def __init__(self, project, sources, controllers, manifests):
        values = dict(DEFAULTS)
        definitions = {
            f"FEAT_{mode}_{name}": 1
            for mode, names in FEATURES.items()
            if mode in controllers
            for name in names
        }
        # Only bind globals actually defined by a selected C translation unit.
        globals_ = {}
        for filename, text in sources.items():
            if filename.endswith(".c"):
                for m in DECL.finditer(text):
                    globals_[m[1]] = m[0].split()[0]
        for spec in manifests:
            for field in objects(spec.get("fields", []), "engine fields"):
                key = field.get("key")
                if not key or field.get("sceneType") and field["sceneType"] not in controllers:
                    continue
                if not isinstance(key, str) or not SYMBOL.fullmatch(key):
                    raise CompileError(f"invalid engine field name {key!r}")
                default = field.get("defaultValue", 0)
                if field.get("cType") == "define":
                    definitions[key] = default
                elif numeric(default):
                    values[key] = default
        for key, value in project.engine_fields.items():
            if not SYMBOL.fullmatch(key):
                continue
            if key.isupper() and key.startswith(
                ("INPUT_", "FEAT_", "SHOOTER_", "PLATFORM_", "ADVENTURE_")
            ):
                definitions[key] = value
            if key in globals_ and numeric(value):
                values[key] = value
        self.defines = []
        for key, default in sorted(definitions.items()):
            val = project.engine_fields.get(key, default)
            if val is None or val == "" or (key.startswith("FEAT_") and val in (0, False, "0")):
                continue
            if numeric(val):
                val = number(int(val) if isinstance(val, bool) else val, key, 65535, -32768)
            elif not isinstance(val, str) or not SYMBOL.fullmatch(val):
                raise CompileError(
                    f"expected a numeric value or identifier for native define {key}"
                )
            self.defines.append(f"#define {key} {val}")
        self.fields = {}
        for key, default in sorted(values.items()):
            if key in globals_:
                kind = globals_[key]
                low, high = TYPES[kind]
                value = project.engine_fields.get(key, default)
                if not numeric(value):
                    continue
                value = number(int(value) if isinstance(value, bool) else value, key, high, low)
                self.fields[key] = (kind, value)
        self.access = {}

    def event(self, events, key, read, value):
        index = self.access.setdefault(key, len(self.access))
        body = [f"g.native_data[16] = {index}"]
        if not read:
            if value is None:
                value = self.fields[key][1]
                if value > 32767:
                    value -= 65536
            body.append(f"g.native_data[17] = {events.expr(value)}")
        entry = 254 if read else 255
        body.append(f"game.engine_code.invoke({entry}, mut g.native_data, mut g.vars)")
        if read:
            body.append(f"{events.variable(value)} = g.native_data[17]")
        return body

    def declarations(self):
        return [f"extern {kind} {key};" for key, (kind, _) in self.fields.items()]

    def dispatch(self):
        if not self.fields:
            return []
        lines = ["    static UBYTE fields_ready;", "    if (!fields_ready) {"]
        for key, (_, value) in self.fields.items():
            lines.append(f"        {key} = {value};")
        lines.extend(["        fields_ready = 1;", "    }"])
        if self.access:
            lines += ["    if (blood_entry >= 254) {", "        switch (blood_state[16]) {"]
            for key, index in self.access.items():
                kind = self.fields[key][0]
                lines += [
                    f"        case {index}:",
                    f"            if (blood_entry == 254) blood_state[17] = (WORD){key};",
                    f"            else {key} = ({kind})blood_state[17];",
                    "            break;",
                ]
            lines += ["        }", "        return;", "    }"]
        return lines
