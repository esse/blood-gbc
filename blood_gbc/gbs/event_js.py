"""Static translation of a small subset of GB Studio event modules.

Tree-sitter parses the file. Only data expressions and calls to the helpers
below are accepted in compile(). There is no JavaScript runtime or module
loader and no way to emit raw Blood or assembly from a plugin.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass

import tree_sitter_javascript
from tree_sitter import Language, Node, Parser

LANGUAGE = Language(tree_sitter_javascript.language())
UNDEFINED = object()
HELPERS = object()
MATH = object()


class PluginError(Exception):
    """The module or one use of it cannot be translated faithfully."""


class Builtin(dict):
    """Prevent a helper from calling the plugin that overrides its event ID."""


class Label:
    """A label belongs to one expansion. Editor data cannot forge it."""


@dataclass(frozen=True)
class Jump:
    target: Label


def structure_loops(events, depth=0):
    """Recognize balanced back edges, including the editor's counted-loop idiom."""
    if depth > 24:
        raise PluginError("plugin loop nesting exceeds 24 levels")
    result, labels = [], []
    for event in events:
        if isinstance(event, Label):
            labels.append((event, len(result)))
            continue
        if isinstance(event, Jump):
            if not labels or labels[-1][0] is not event.target:
                raise PluginError("unstructured plugin jump")
            _, start = labels.pop()
            body = result[start:]
            result[start:] = [Builtin(command="EVENT_LOOP", args={}, children={"true": body})]
            continue
        if isinstance(event, Builtin):
            paths = event["children"]
            yes = paths.get("true")
            if (
                labels
                and labels[-1][1] == len(result)
                and event["command"] == "EVENT_IF"
                and not paths.get("false")
                and yes
                and isinstance(yes[-1], Jump)
                and yes[-1].target is labels[-1][0]
            ):
                labels.pop()
                event["command"] = "EVENT_LOOP_WHILE"
                paths["true"] = yes[:-1]
            for key, path in paths.items():
                if not isinstance(path, list):
                    raise PluginError("expected an event list")
                paths[key] = structure_loops(path, depth + 1)
        result.append(event)
    if labels:
        raise PluginError("unpaired plugin loop label")
    return result


def children(node):
    return [child for child in node.named_children if child.type != "comment"]


def field(node, name):
    child = node.child_by_field_name(name)
    if child is None:
        raise PluginError(f"expected {name} in {node.type}")
    return child


def text(node):
    return node.text.decode("utf-8")


def string(node):
    token = text(node)
    if token.startswith("'"):
        token = '"' + token[1:-1].replace("\\'", "'").replace('"', '\\"') + '"'
    try:
        return json.loads(token)
    except ValueError as err:
        raise PluginError("unsupported string escape") from err


def properties(node):
    if node.type != "object":
        raise PluginError("expected an object literal")
    result = {}
    for entry in children(node):
        if entry.type == "pair":
            key = field(entry, "key")
            name = string(key) if key.type == "string" else text(key)
            result[name] = field(entry, "value")
        elif entry.type == "shorthand_property_identifier":
            result[text(entry)] = entry
        elif entry.type == "method_definition":
            result[text(field(entry, "name"))] = entry
        else:
            raise PluginError(f"unsupported object entry {entry.type}")
    return result


def scalar(value):
    if value is UNDEFINED:
        return "undefined"
    if isinstance(value, str):
        return value
    if value is None or type(value) in (int, float, bool):
        return json.dumps(value)
    raise PluginError("expected a scalar plugin value")


def truth(value):
    return isinstance(value, (dict, list)) or (value is not UNDEFINED and bool(value))


@dataclass(frozen=True)
class Helper:
    name: str


@dataclass
class Local:
    """A lexical let binding, shared by nested blocks but never by invocations."""

    value: object


class BreakSwitch(Exception):
    pass


def convert(name, args):
    if len(args) > 1:
        raise PluginError(f"extra arguments to {name}")
    value = args[0] if args else ""
    if name == "Boolean":
        return truth(value)
    if name == "String":
        if type(value) is float and value.is_integer():
            return str(int(value))
        return scalar(value)
    if isinstance(value, str):
        token = value.strip()
        if not token:
            return 0
        if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", token):
            raise PluginError("Number expects a decimal number")
        value = float(token)
    elif value is None or type(value) is bool:
        return int(bool(value))
    if type(value) not in (int, float) or not abs(value) <= 2**53 - 1:
        raise PluginError("Number argument is out of range")
    return int(value) if int(value) == value else value


@dataclass(frozen=True)
class MathCall:
    name: str

    def apply(self, args):
        if not args or any(type(n) not in (float, int) or not abs(n) <= 2**53 - 1 for n in args):
            raise PluginError(f"invalid numeric arguments for Math.{self.name}")
        if self.name in ("min", "max"):
            return min(args) if self.name == "min" else max(args)
        if len(args) != 1:
            raise PluginError(f"expected one argument for Math.{self.name}")
        if self.name == "round":
            # JavaScript resolves ties toward +infinity, even for negatives.
            whole = math.floor(args[0])
            return whole + int(args[0] - whole >= 0.5)
        return {"abs": abs, "ceil": math.ceil, "floor": math.floor}[self.name](args[0])


@dataclass(frozen=True)
class ListSearch:
    items: list
    boolean: bool

    def find(self, args):
        if len(args) != 1 or isinstance(args[0], (dict, list)):
            raise PluginError("expected a scalar search key")
        for i, item in enumerate(self.items):
            if type(item) is type(args[0]) and item == args[0]:
                return True if self.boolean else i
        return False if self.boolean else -1


@dataclass(frozen=True)
class ProjectileRef:
    """A checked inline definition, distinct from a runtime slot number."""

    definition: dict


PROJECTILE_FIELDS = (
    "spriteSheetId spriteStateId speed animSpeed loopAnim lifeTime initialOffset "
    "destroyOnHit collisionGroup collisionMask"
)
PROJECTILE_LAUNCH = {
    "launchProjectileInDirection": ("direction", "direction"),
    "launchProjectileInAngle": ("angle", "angle"),
    "launchProjectileInAngleVariable": ("anglevar", "angleVariable"),
    "launchProjectileInActorDirection": ("actor", "otherActorId"),
    "launchProjectileInSourceActorDirection": ("actor", ""),
    "launchProjectileTowardsActor": ("target", "targetActorId"),
}


# Mapping a helper to an event keeps validation, variable ownership and
# resource lookup identical for built-in events and plugin expansions.
SIMPLE = {
    "variableInc": ("INC_VALUE", "variable"),
    "variableDec": ("DEC_VALUE", "variable"),
    "variableSetToTrue": ("SET_TRUE", "variable"),
    "variableSetToFalse": ("SET_FALSE", "variable"),
    "variablesReset": ("RESET_VARIABLES", ""),
    "arraySetToScriptValues": ("ARRAY_SET", "array values"),
    "arrayShuffle": ("ARRAY_SHUFFLE", "array"),
    "variableEvaluateExpression": ("VARIABLE_MATH_EVALUATE", "variable expression"),
    "variableDataTableLookup": ("DATA_TABLE", "indexVariable data"),
    "seedRng": ("RNG_SEED", ""),
    "dataLoad": ("LOAD_DATA", "saveSlot"),
    "dataClear": ("CLEAR_DATA", "saveSlot"),
    "dataPeek": ("PEEK_DATA", "saveSlot variableSource variableDest"),
    "variableSetToRandom": ("VARIABLE_MATH", "vectorX minValue range"),
    "variableSetToValue": ("SET_VALUE", "variable value"),
    "variableSetToScriptValue": ("SET_VALUE", "variable value"),
    "actorActivate": ("ACTOR_ACTIVATE", "actorId"),
    "actorDeactivate": ("ACTOR_DEACTIVATE", "actorId"),
    "spritesShow": ("SHOW_SPRITES", ""),
    "spritesHide": ("HIDE_SPRITES", ""),
    "playerSetSprite": ("PLAYER_SET_SPRITE", "spriteSheetId"),
    "actorSetFrameToScriptValue": ("ACTOR_SET_FRAME", "actorId frame"),
    "actorMoveToScriptValues": (
        "ACTOR_MOVE_TO",
        "actorId x y collideWith moveType units lockDirection",
    ),
    "actorMoveRelativeByScriptValues": (
        "ACTOR_MOVE_RELATIVE",
        "actorId x y collideWith moveType units lockDirection",
    ),
    "actorSetPositionRelativeByScriptValues": ("ACTOR_SET_POSITION_RELATIVE", "actorId x y units"),
    "actorSetBoundToScriptValues": ("ACTOR_SET_COLLISION_BOX", "actorId x y width height"),
    "actorSetPositionToScriptValues": ("ACTOR_SET_POSITION", "actorId x y units"),
    "actorSetDirectionToScriptValue": ("ACTOR_SET_DIRECTION", "actorId direction"),
    "sceneSwitchUsingScriptValues": ("SWITCH_SCENE", "sceneId x y direction fadeSpeed"),
    "sceneSwitch": ("SWITCH_SCENE", "sceneId x y direction fadeSpeed"),
    "timerRestart": ("TIMER_RESTART", "timer"),
    "timerDisable": ("TIMER_DISABLE", "timer"),
    "paletteSetUI": ("PALETTE_SET_UI", "palette"),
    "fadeIn": ("FADE_IN", "speed"),
    "fadeOut": ("FADE_OUT", "speed"),
    "idle": ("IDLE", ""),
    "scenePushState": ("SCENE_PUSH_STATE", ""),
    "scenePopState": ("SCENE_POP_STATE", "fadeSpeed"),
    "scenePopAllState": ("SCENE_POP_ALL_STATE", "fadeSpeed"),
    "sceneResetState": ("SCENE_RESET_STATE", ""),
    "sceneUpdatePause": ("SCENE_UPDATE_PAUSE", ""),
    "sceneUpdateResume": ("SCENE_UPDATE_RESUME", ""),
    "cameraMoveToScriptValues": ("CAMERA_MOVE_TO", "x y speed units"),
    "cameraSetBoundsToScriptValues": ("CAMERA_SET_BOUNDS", "x y width height units"),
    "cameraSetPropertyToScriptValue": ("CAMERA_PROPERTY_SET", "property value"),
    "cameraLock": ("CAMERA_LOCK", "speed axis preventScroll"),
    "loadProjectile": ("LOAD_PROJECTILE_SLOT", "slot " + PROJECTILE_FIELDS),
    "playerBounce": ("PLAYER_BOUNCE", "height"),
    "inputAwait": ("AWAIT_INPUT", "input"),
    "inputScriptRemove": ("REMOVE_INPUT_SCRIPT", "input"),
    "soundPlay": ("SOUND_PLAY_EFFECT", "type priority effect"),
    "musicPlay": ("MUSIC_PLAY", "musicId loop"),
    "musicStop": ("MUSIC_STOP", ""),
    "engineFieldSetToScriptValue": ("ENGINE_FIELD_SET", "engineFieldKey value"),
    "engineFieldSetToDefault": ("ENGINE_FIELD_SET", "engineFieldKey"),
    "engineFieldStoreInVariable": ("ENGINE_FIELD_STORE", "engineFieldKey value"),
    "scriptEnd": ("END", ""),
}


ACTIVE_ACTOR = {
    "actorInvoke": ("INVOKE", ""),
    "actorSetDirection": ("SET_DIRECTION", "direction"),
    "actorSetPosition": ("SET_POSITION", "x y units"),
    "actorSetState": ("SET_STATE", "spriteStateId loopAnim"),
    "actorSetSprite": ("SET_SPRITE", "spriteSheetId"),
    "actorGetDirection": ("GET_DIRECTION", "direction"),
    "actorGetPosition": ("GET_POSITION", "vectorX vectorY units"),
    "actorPush": ("PUSH", "continue"),
    "actorStartUpdate": ("START_UPDATE", ""),
    "actorStopUpdate": ("STOP_UPDATE", ""),
    "actorSetMovementSpeed": ("SET_MOVEMENT_SPEED", "speed"),
    "actorSetAnimationSpeed": ("SET_ANIMATION_SPEED", "speed"),
    "actorSetAnimate": ("SET_ANIMATE", "animate"),
    "actorSetFrame": ("SET_FRAME", "frame"),
}


class Expansion:
    def __init__(self, definitions, context=None):
        self.definitions = definitions
        self.context = context or {}
        self.env = {"undefined": UNDEFINED, "Math": MATH}
        self.actor = "$self$"
        self.events = []
        self.labels = set()
        self.remaining = 4096

    def emit(self, cmd, branches=None, **args):
        args = {k: v for k, v in args.items() if v is not UNDEFINED}
        self.events.append(Builtin(command="EVENT_" + cmd, args=args, children=branches or {}))

    def path(self, value):
        if not isinstance(value, Node):
            if not isinstance(value, list):
                raise PluginError("expected an event list or a branch callback")
            return value
        if children(field(value, "parameters")) or value.children[0].type == "async":
            raise PluginError("expected a synchronous callback without parameters")
        # A helper builds the branch once. The cartridge evaluates the
        # condition each time through it. Keep outer bindings read-only.
        saved = self.env, self.actor, self.events
        self.env = {k: v.value if isinstance(v, Local) else v for k, v in self.env.items()}
        self.events = []
        try:
            body = field(value, "body")
            if body.type == "statement_block":
                self.statement(body)
            else:
                self.expression(body)
            return self.events
        finally:
            self.env, self.actor, self.events = saved

    def call(self, name, args):
        def arg(i, default=UNDEFINED):
            return args[i] if i < len(args) and args[i] is not UNDEFINED else default

        def paths(i):
            return {"true": self.path(arg(i, [])), "false": self.path(arg(i + 1, []))}

        if name == "nativeCall":
            if not self.context.get("nativeEnabled"):
                raise PluginError("nativeCall requires --native and an engine source")
            self.emit("NATIVE_CALL", function=arg(0), values=arg(1, []))
        elif name in SIMPLE:
            command, names = SIMPLE[name]
            if len(args) > len(names.split()):
                raise PluginError(f"extra arguments to {name}")
            self.emit(command, **{k: arg(i) for i, k in enumerate(names.split())})
        elif name in ("paletteSetBackground", "paletteSetSprite"):
            ids = arg(0)
            if not isinstance(ids, list) or len(ids) > 8:
                raise PluginError("expected up to eight palette IDs")
            cmd = "PALETTE_SET_BACKGROUND" if name.endswith("Background") else "PALETTE_SET_SPRITE"
            self.emit(cmd, **{f"palette{i}": value for i, value in enumerate(ids)})
        elif name == "getProjectileIndex":
            keys = PROJECTILE_FIELDS.split()
            if len(args) > len(keys):
                raise PluginError("extra arguments to getProjectileIndex")
            return ProjectileRef({key: arg(i) for i, key in enumerate(keys)})
        elif name in PROJECTILE_LAUNCH:
            mode, key = PROJECTILE_LAUNCH[name]
            if len(args) > (4 if key else 3):
                raise PluginError(f"extra arguments to {name}")
            ref = arg(0)
            if isinstance(ref, ProjectileRef):
                cmd, values = "LAUNCH_PROJECTILE", ref.definition.copy()
            elif type(ref) is int:
                cmd, values = "LAUNCH_PROJECTILE_SLOT", {"slot": ref}
            else:
                raise PluginError("expected a projectile definition or slot")
            if key:
                values[key] = arg(3)
            self.emit(cmd, **values, actorId=self.actor, x=arg(1), y=arg(2), directionType=mode)
        elif name == "callScript":
            values = arg(1, {})
            if not isinstance(values, dict):
                raise PluginError("callScript expects an argument object")
            self.emit("CALL_CUSTOM_EVENT", **{**values, "customEventId": arg(0)})
        elif name == "compileEvents":
            events = arg(0, [])
            if not isinstance(events, list) or len(self.events) + len(events) > 16384:
                raise PluginError("invalid or oversized compileEvents block")
            self.events.extend(events)
        elif name in ("wait", "waitScriptValue"):
            if arg(1) == "time":
                self.emit("WAIT", time=arg(0))
            else:
                self.emit("WAIT", units="frames", frames=arg(0))
        elif name == "textDialogue":
            self.emit(
                "TEXT", text=arg(0, " "), avatarId=arg(1), closeWhen=arg(12), closeButton=arg(13)
            )
        elif name == "textChoice":
            labels = arg(1, {})
            if not isinstance(labels, dict):
                raise PluginError("textChoice expects a pair of labels")
            self.emit(
                "CHOICE",
                variable=arg(0),
                trueText=labels.get("trueText"),
                falseText=labels.get("falseText"),
            )
        elif name == "textMenu":
            choices = arg(1)
            if not isinstance(choices, list) or not 2 <= len(choices) <= 8:
                raise PluginError("textMenu expects two to eight labels")
            self.emit(
                "MENU",
                variable=arg(0),
                items=len(choices),
                layout=arg(2),
                cancelOnLastOption=arg(3),
                cancelOnB=arg(4),
                **{f"option{i}": value for i, value in enumerate(choices, 1)},
            )
        elif name == "arrayForEach":
            self.emit(
                "ARRAY_FOR_EACH",
                {"true": self.path(arg(2, []))},
                variable=arg(0),
                array=arg(1),
            )
        elif name == "caseVariableConstValue":
            options = arg(1)
            if not isinstance(options, list) or not 1 <= len(options) <= 16:
                raise PluginError("expected one to sixteen switch cases")
            values = {}
            branches = {"false": self.path(arg(2, []))}
            for i, option in enumerate(options):
                if not isinstance(option, dict) or "value" not in option:
                    raise PluginError("invalid switch case")
                values[f"value{i}"] = option["value"]
                branches[f"true{i}"] = self.path(option.get("branch", []))
            self.emit("SWITCH", branches, variable=arg(0), choices=len(options), **values)
        elif name == "getNextLabel":
            return Label()
        elif name in ("labelDefine", "labelGoto"):
            label = arg(0)
            if not isinstance(label, Label) or len(args) != 1:
                raise PluginError("expected a local plugin label")
            if name == "labelDefine":
                if label in self.labels:
                    raise PluginError("duplicate plugin loop label")
                self.labels.add(label)
                self.events.append(label)
            elif label not in self.labels:
                raise PluginError("unsupported forward plugin jump")
            else:
                self.events.append(Jump(label))
        elif name in (
            "variablesScriptValueOperation",
            "variablesOperation",
            "variableValueOperation",
            "variableRandomOperation",
        ):
            op = arg(1)
            if op not in (".ADD", ".SUB", ".MUL", ".DIV", ".MOD"):
                raise PluginError("unsupported variable operation")
            if name == "variableRandomOperation":
                values = {"other": "rnd", "minValue": arg(2), "range": arg(3), "clamp": arg(4)}
            elif name == "variablesOperation":
                values = {"other": "var", "vectorY": arg(2), "clamp": arg(3)}
            else:
                values = {"value": arg(2), "clamp": arg(3)}
            self.emit("VARIABLE_MATH", vectorX=arg(0), operation=op[1:].lower(), **values)
        elif name == "variableAdd":
            self.emit("VARIABLE_MATH", vectorX=arg(0), value=arg(1), operation="add")
        elif name in ("variableAddFlags", "variableClearFlags"):
            flags = arg(1)
            if type(flags) is not int or not 0 <= flags <= 65535:
                raise PluginError("expected a 16-bit flag mask")
            self.emit(
                "ADD_FLAGS" if name == "variableAddFlags" else "CLEAR_FLAGS",
                variable=arg(0),
                **{f"flag{i + 1}": bool(flags & (1 << i)) for i in range(16)},
            )
        elif name == "variableCopy":
            self.emit("VARIABLE_MATH", vectorX=arg(0), other="var", vectorY=arg(1))
        elif name in ("actorSetActive", "actorSetById"):
            self.actor = arg(0)
        elif name == "actorFXFlicker":
            self.emit(
                "ACTOR_EFFECTS",
                actorId=arg(0),
                effect="flicker",
                timeUnits="frames",
                frames=arg(1, 30),
            )
        elif name in ("actorFXSplitIn", "actorFXSplitOut"):
            self.emit(
                "ACTOR_EFFECTS",
                actorId=arg(0),
                effect="splitIn" if name.endswith("In") else "splitOut",
                distance=arg(1, 20),
                speed=arg(2, 2),
                units=arg(3, "pixels"),
            )
        elif name in ("actorHide", "actorShow"):
            self.emit(
                "ACTOR_HIDE" if name == "actorHide" else "ACTOR_SHOW", actorId=arg(0, self.actor)
            )
        elif name == "actorSetCollisions":
            suffix = "ENABLE" if truth(arg(0)) else "DISABLE"
            self.emit("ACTOR_COLLISIONS_" + suffix, actorId=self.actor)
        elif name in ("actorSetPositionToVariables", "actorMoveToVariables"):
            self.emit(
                "ACTOR_MOVE_TO" if name == "actorMoveToVariables" else "ACTOR_SET_POSITION",
                actorId=self.actor,
                x={"type": "variable", "value": arg(0)},
                y={"type": "variable", "value": arg(1)},
                units=arg(2, "tiles"),
            )
        elif name == "actorSetFrameToVariable":
            self.emit(
                "ACTOR_SET_FRAME", actorId=self.actor, frame={"type": "variable", "value": arg(0)}
            )
        elif name in ACTIVE_ACTOR:
            command, names = ACTIVE_ACTOR[name]
            if len(args) > len(names.split()):
                raise PluginError(f"extra arguments to {name}")
            self.emit(
                "ACTOR_" + command,
                actorId=self.actor,
                **{k: arg(i) for i, k in enumerate(names.split())},
            )
        elif name == "ifActorAtPositionByScriptValues":
            self.emit(
                "IF_ACTOR_AT_POSITION", paths(3), actorId=arg(0), x=arg(1), y=arg(2), units=arg(5)
            )
        elif name == "ifActorDirectionScriptValue":
            self.emit("IF_ACTOR_DIRECTION", paths(2), actorId=arg(0), direction=arg(1))
        elif name == "ifActorRelativeToActor":
            self.emit(
                "IF_ACTOR_RELATIVE_TO_ACTOR",
                paths(2),
                actorId=self.actor,
                operation=arg(0),
                otherActorId=arg(1),
            )
        elif name == "ifActorDistanceScriptValueFromActor":
            ops = {".EQ": "==", ".NE": "!=", ".GT": ">", ".LT": "<", ".GTE": ">=", ".LTE": "<="}
            comparison = arg(2, ".LTE")
            if not isinstance(comparison, str) or comparison not in ops:
                raise PluginError("invalid actor distance comparison")
            self.emit(
                "IF_ACTOR_DISTANCE_FROM_ACTOR",
                paths(4),
                actorId=arg(0),
                distance=arg(1),
                operator=ops[comparison],
                otherActorId=arg(3),
            )
        elif name == "whileScriptValue":
            self.emit("LOOP_WHILE", {"true": self.path(arg(1, []))}, condition=arg(0))
        elif name in ("ifVariableCompareScriptValue", "ifVariableCompare", "ifVariableValue"):
            op = arg(1)
            if op not in (".EQ", ".NE", ".GT", ".LT", ".GTE", ".LTE"):
                raise PluginError("unsupported variable comparison")
            var = arg(0)
            if not isinstance(var, dict):
                var = {"type": "variable", "value": var}
            right = arg(2)
            if name == "ifVariableCompare" and not isinstance(right, dict):
                right = {"type": "variable", "value": right}
            condition = {"type": op[1:].lower(), "valueA": var, "valueB": right}
            self.emit("IF", paths(3), condition=condition)
        elif name == "ifVariableBitwiseValue":
            flags = arg(2)
            if arg(1) != ".B_AND" or type(flags) is not int or not 0 <= flags <= 65535:
                raise PluginError("expected a 16-bit bitwise AND mask")
            mask = flags if flags < 32768 else flags - 65536
            var = {"type": "variable", "value": arg(0)}
            self.emit("IF", paths(3), condition={"type": "band", "valueA": var, "valueB": mask})
        elif name == "ifDeviceCGB":
            self.emit("IF_COLOR_SUPPORTED", paths(0))
        elif name == "ifDeviceSGB":
            self.emit("IF_DEVICE_SGB", paths(0))
        elif name == "ifDeviceGBA":
            self.emit("IF_DEVICE_GBA", paths(0))
        elif name == "ifCurrentSceneIs":
            self.emit("IF_CURRENT_SCENE_IS", paths(1), sceneId=arg(0))
        elif name == "ifValueInArray":
            self.emit("IF_VALUE_IN_ARRAY", paths(2), value=arg(0), array=arg(1))
        elif name == "ifScriptValue":
            self.emit("IF", paths(1), condition=arg(0))
        elif name == "ifExpression":
            self.emit("IF_EXPRESSION", paths(1), expression=arg(0))
        elif name == "ifDataSaved":
            self.emit("IF_SAVED_DATA", paths(1), saveSlot=arg(0, 0))
        elif name == "dataSave":
            branches = {"true": self.path(arg(1, [])), "load": self.path(arg(2, []))}
            self.emit("SAVE_DATA", branches, saveSlot=arg(0, 0))
        elif name == "rateLimitConstValue":
            units = arg(1, "time")
            key = "frames" if units == "frames" else "time"
            self.emit(
                "RATE_LIMIT",
                {"true": self.path(arg(3, []))},
                units=units,
                variable=arg(2),
                **{key: arg(0)},
            )
        elif name == "ifInput":
            self.emit("IF_INPUT", paths(1), input=arg(0))
        elif name in ("ifVariableTrue", "ifVariableFalse"):
            self.emit(
                "IF_TRUE" if name == "ifVariableTrue" else "IF_FALSE", paths(1), variable=arg(0)
            )
        elif name == "inputScriptSet":
            self.emit("SET_INPUT_SCRIPT", {"true": arg(2, [])}, input=arg(0), override=arg(1))
        elif name == "timerScriptSet":
            self.emit(
                "SET_TIMER_SCRIPT",
                {"script": arg(1, [])},
                frames=arg(0, 600),
                units="frames",
                timer=arg(3, 1),
            )
        elif name == "cameraShakeScriptValue":
            axes = (truth(arg(0)), truth(arg(1)))
            if any(axes):
                direction = "diagonal" if all(axes) else "horizontal" if axes[0] else "vertical"
                self.emit(
                    "CAMERA_SHAKE",
                    units="frames",
                    frames=arg(2),
                    shakeDirection=direction,
                    magnitude=arg(3),
                )
        elif name == "musicRoutineSet":
            self.emit("SET_MUSIC_ROUTINE", {"true": arg(1, [])}, routine=arg(0))
        elif name == "musicSetMuteMask":
            self.emit("MUTE_CHANNEL", channels=[i for i in range(4) if truth(arg(i))])
        elif name in ("soundStartTone", "soundPlayBeep", "soundPlayCrash"):
            kind = {"soundStartTone": "tone", "soundPlayBeep": "beep", "soundPlayCrash": "crash"}[
                name
            ]
            i = int(kind != "crash")
            options = {}
            if kind == "tone":
                options["period"] = arg(0, 1600)
            if kind == "beep":
                options["pitch"] = 9 - arg(0, 4)
            self.emit(
                "SOUND_PLAY_EFFECT",
                type=kind,
                duration=arg(i, 30) / 60,
                priority=arg(i + 1, "medium"),
                wait=False,
                **options,
            )
        else:
            raise PluginError(f"unsupported event helper {name}")

    def bind(self, node, value):
        if node.type in ("identifier", "shorthand_property_identifier_pattern"):
            self.env[text(node)] = value
        elif node.type == "object_pattern":
            for entry in children(node):
                if entry.type == "pair_pattern":
                    name, target = text(field(entry, "key")), field(entry, "value")
                elif entry.type == "shorthand_property_identifier_pattern":
                    name, target = text(entry), entry
                else:
                    raise PluginError(f"unsupported destructuring {entry.type}")
                self.bind(target, self.member(value, name))
        else:
            raise PluginError(f"unsupported binding {node.type}")

    def member(self, value, key):
        if value is MATH and key in ("round", "floor", "ceil", "abs", "min", "max"):
            return MathCall(key)
        if value is HELPERS and isinstance(key, str):
            if key in ("entity", "entityType", "scene", "sceneIndex"):
                return self.context.get(key, UNDEFINED)
            if key == "event":
                # Subscript symbols are assigned locally by the Blood emitter.
                return {"symbol": ""}
            return Helper(key)
        if isinstance(value, dict) and isinstance(key, str):
            return value.get(key, UNDEFINED)
        if isinstance(value, list) and key in ("indexOf", "includes"):
            return ListSearch(value, key == "includes")
        if isinstance(value, (list, str)):
            if key == "length":
                return len(value)
            if type(key) is int and 0 <= key < len(value):
                return value[key]
        raise PluginError("unsupported property access")

    def expression(self, node, depth=0):
        self.remaining -= 1
        if self.remaining < 0 or depth > 48:
            raise PluginError("plugin expression limit exceeded")

        def expr(child):
            return self.expression(child, depth + 1)

        kind = node.type
        if kind in ("identifier", "shorthand_property_identifier", "undefined"):
            name = text(node)
            if name in self.env:
                value = self.env[name]
                return value.value if isinstance(value, Local) else value
            if name in self.definitions:
                return expr(self.definitions[name])
            raise PluginError(f"unknown plugin binding {name}")
        if kind in ("true", "false", "null", "number"):
            token = text(node)
            value = int(token, 16) if token.lower().startswith("0x") else json.loads(token)
            if type(value) in (float, int) and not abs(value) <= 2**53 - 1:
                raise PluginError("plugin number is out of range")
            return value
        if kind == "string":
            return string(node)
        if kind == "object":
            return {k: expr(v) for k, v in properties(node).items()}
        if kind == "array":
            return [expr(n) for n in children(node)]
        if kind in ("parenthesized_expression", "template_substitution"):
            return expr(children(node)[0])
        if kind == "template_string":
            chunks = []
            for part in children(node):
                if part.type == "string_fragment":
                    chunks.append(text(part))
                elif part.type == "template_substitution":
                    chunks.append(scalar(expr(part)))
                else:
                    raise PluginError("unsupported template escape")
            if sum(map(len, chunks)) > 65536:
                raise PluginError("oversized plugin string")
            return "".join(chunks)
        if kind in ("member_expression", "subscript_expression"):
            obj = expr(field(node, "object"))
            if kind == "member_expression":
                key = text(field(node, "property"))
            else:
                key = expr(field(node, "index"))
            return self.member(obj, key)
        if kind == "ternary_expression":
            branch = "consequence" if truth(expr(field(node, "condition"))) else "alternative"
            return expr(field(node, branch))
        if kind == "unary_expression":
            op = text(field(node, "operator"))
            val = expr(field(node, "argument"))
            if op == "!":
                return not truth(val)
            if op == "typeof":
                if val is UNDEFINED:
                    return "undefined"
                return {bool: "boolean", int: "number", float: "number", str: "string"}.get(
                    type(val), "object"
                )
            if op == "-" and type(val) in (int, float):
                return -val
        if kind == "binary_expression":
            op = text(field(node, "operator"))
            a = expr(field(node, "left"))
            if (
                (op == "&&" and not truth(a))
                or (op == "||" and truth(a))
                or (op == "??" and a is not UNDEFINED and a is not None)
            ):
                return a
            b = expr(field(node, "right"))
            if op in ("&&", "||", "??"):
                return b
            return binary(op, a, b)
        if kind == "assignment_expression":
            target = field(node, "left")
            binding = self.env.get(text(target)) if target.type == "identifier" else None
            if not isinstance(binding, Local):
                raise PluginError("assignment requires a local let binding")
            binding.value = expr(field(node, "right"))
            return binding.value
        if kind == "call_expression":
            callee = field(node, "function")
            if callee.type == "identifier" and text(callee) in ("Number", "String", "Boolean"):
                name = text(callee)
                if name in self.env or name in self.definitions:
                    raise PluginError(f"shadowed plugin conversion {name}")
                return convert(name, [expr(n) for n in children(field(node, "arguments"))])
            helper = expr(callee)
            args = []
            for n in children(field(node, "arguments")):
                if (
                    n.type == "arrow_function"
                    and isinstance(helper, Helper)
                    and (
                        helper.name.startswith("if")
                        or helper.name in ("whileScriptValue", "arrayForEach")
                    )
                ):
                    args.append(n)
                else:
                    args.append(expr(n))
            if isinstance(helper, MathCall):
                return helper.apply(args)
            if isinstance(helper, ListSearch):
                self.remaining -= len(helper.items)
                if self.remaining < 0:
                    raise PluginError("plugin list search limit exceeded")
                return helper.find(args)
            if not isinstance(helper, Helper):
                raise PluginError("calls must target a supported event helper")
            result = self.call(helper.name, args)
            return UNDEFINED if result is None else result
        raise PluginError(f"unsupported plugin expression {kind}")

    def statement(self, node):
        self.remaining -= 1
        if self.remaining < 0:
            raise PluginError("plugin statement limit exceeded")
        kind = node.type
        if kind == "statement_block":
            saved = self.env.copy()
            try:
                return any(self.statement(child) for child in children(node))
            finally:
                self.env = saved
        if kind == "if_statement":
            if truth(self.expression(field(node, "condition"))):
                return self.statement(field(node, "consequence"))
            if alternative := node.child_by_field_name("alternative"):
                return self.statement(children(alternative)[0])
        elif kind == "switch_statement":
            return self.switch(node)
        elif kind == "break_statement" and not children(node):
            raise BreakSwitch
        elif kind in ("lexical_declaration", "variable_declaration"):
            mutable = node.children[0].type == "let"
            for decl in children(node):
                name = field(decl, "name")
                expr = decl.child_by_field_name("value")
                value = self.expression(expr) if expr else UNDEFINED
                if mutable and name.type == "identifier":
                    value = Local(value)
                self.bind(name, value)
        elif kind in ("expression_statement", "return_statement"):
            for expression in children(node):
                self.expression(expression)
            return kind == "return_statement"
        elif kind != "empty_statement":
            raise PluginError(f"unsupported plugin statement {kind}")
        return False

    def switch(self, node):
        value = self.expression(field(node, "value"))
        cases = children(field(node, "body"))
        self.remaining -= len(cases)
        if self.remaining < 0:
            raise PluginError("plugin switch limit exceeded")
        start = len(cases)
        for i, case in enumerate(cases):
            if case.type == "switch_default":
                start = i
            elif binary("===", value, self.expression(field(case, "value"))):
                start = i
                break
        saved = self.env.copy()
        try:
            # Consecutive labels share a body. Fall through until break or return.
            for case in cases[start:]:
                for item in case.children_by_field_name("body"):
                    if self.statement(item):
                        return True
        except BreakSwitch:
            pass
        finally:
            self.env = saved
        return False


def binary(op, a, b):
    # GB Studio event modules commonly guard a resolved projectile with
    # "index < 0". The backend binds its ID later, during scene compilation.
    if isinstance(a, ProjectileRef):
        if b == 0 and op in ("<", ">="):
            return op == ">="
        if b == -1 and op in ("==", "===", "!=", "!=="):
            return op.startswith("!")
        raise PluginError("projectile references can only be checked for availability")
    numeric = type(a) in (int, float) and type(b) in (int, float)
    if (
        op in ("===", "!==", "==", "!=")
        and not isinstance(a, (dict, list))
        and not isinstance(b, (dict, list))
    ):
        if not (numeric or type(a) is type(b)) and op in ("==", "!="):
            raise PluginError("loose comparison between different types")
        return ((numeric or type(a) is type(b)) and a == b) != op.startswith("!")
    if op == "+" and (isinstance(a, str) or isinstance(b, str)):
        string = scalar(a) + scalar(b)
        if len(string) > 65536:
            raise PluginError("oversized plugin string")
        return string
    if numeric:
        if op in ("<", ">", "<=", ">="):
            return {"<": a < b, ">": a > b, "<=": a <= b, ">=": a >= b}[op]
        if op in ("+", "-", "*", "/"):
            value = {
                "+": lambda: a + b,
                "-": lambda: a - b,
                "*": lambda: a * b,
                "/": lambda: a / b,
            }[op]()
            if math.isfinite(value) and abs(value) <= 2**53 - 1:
                return value
    raise PluginError(f"unsupported plugin operation {op}")


@dataclass
class Event:
    id: str
    definitions: dict
    defaults: dict
    compile: Node

    def expand(self, args, branches, context=None):
        try:
            run = Expansion(self.definitions, context)
            params = self.compile.child_by_field_name("parameters")
            bindings = children(params) if params else [field(self.compile, "parameter")]
            if len(bindings) > 2:
                raise PluginError("expected compile(input, helpers)")
            values = [{**self.defaults, **args, **branches}, HELPERS]
            for i, binding in enumerate(bindings):
                run.bind(binding, values[i])
            body = field(self.compile, "body")
            if body.type == "statement_block":
                run.statement(body)
            else:
                run.expression(body)
            return structure_loops(run.events) if run.labels else run.events
        except BreakSwitch as err:
            raise PluginError("break outside a plugin switch") from err
        except (ValueError, TypeError, ArithmeticError, RecursionError) as err:
            raise PluginError("unsupported plugin arguments or expression") from err


def read_event(path):
    if path.stat().st_size > 256 * 1024:
        raise PluginError("event module exceeds 256 KiB")
    try:
        src = path.read_text(encoding="utf-8-sig").encode()
        root = Parser(LANGUAGE).parse(src).root_node
        if root.has_error:
            raise PluginError("invalid JavaScript syntax")
        return parse_event(root)
    except (UnicodeError, ValueError, TypeError, ArithmeticError, RecursionError) as err:
        raise PluginError("invalid event module") from err


def parse_event(root):
    definitions = {}
    exports = {}
    for node in children(root):
        if node.type in ("lexical_declaration", "variable_declaration"):
            for decl in children(node):
                definitions[text(field(decl, "name"))] = field(decl, "value")
        elif node.type == "function_declaration":
            definitions[text(field(node, "name"))] = node
        elif node.type == "export_statement":
            exports = properties(field(node, "value"))
        elif node.type == "expression_statement":
            assignment = children(node)[0]
            if assignment.type == "string":
                continue
            if assignment.type != "assignment_expression":
                raise PluginError("unsupported top-level statement")
            name = text(field(assignment, "left"))
            value = field(assignment, "right")
            if name == "module.exports":
                exports = properties(value)
            elif name.startswith(("exports.", "module.exports.")):
                exports[name.split(".")[-1]] = value
            else:
                raise PluginError("unsupported top-level assignment")
        elif node.type != "empty_statement":
            raise PluginError(f"unsupported top-level {node.type}")

    def resolve(node):
        if node is not None and node.type in ("identifier", "shorthand_property_identifier"):
            return definitions.get(text(node), node)
        return node

    if "id" not in exports or "compile" not in exports:
        raise PluginError("expected an exported event id and compile function")
    compile_fn = resolve(exports["compile"])
    if compile_fn.type not in (
        "arrow_function",
        "method_definition",
        "function_declaration",
        "function_expression",
    ):
        raise PluginError("unsupported compile function")
    run = Expansion(definitions)
    event_id = run.expression(exports["id"])
    defaults = {}

    def fields(node, depth=0):
        node = resolve(node)
        if node is None or node.type != "array" or depth > 16:
            return
        for item in children(node):
            item = resolve(item)
            if item.type != "object":
                continue
            props = properties(item)
            if "fields" in props:
                fields(props["fields"], depth + 1)
            if "key" in props and "defaultValue" in props:
                key = run.expression(props["key"])
                if isinstance(key, str):
                    defaults[key] = run.expression(props["defaultValue"])

    fields(exports.get("fields"))
    return Event(event_id, definitions, defaults, compile_fn)
