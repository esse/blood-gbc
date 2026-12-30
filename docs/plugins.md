# GB Studio plugins

Run `blood-gbc import-gbs path/to/project.gbsproj port --strict` to check a project and produce editable Blood source. The importer looks under the project's [GB Studio plugins directory](https://www.gbstudio.dev/docs/extending-gbstudio/plugins/). By default it treats plugin files as data. Use the optional modes below only after reviewing the project. The generated package can be moved away from the original project.

Check `port/import.json` for the plugin folders, versions, imported asset IDs, event implementations, scene mappings and warnings. Omit `--strict` to inspect a partial conversion. Unknown commands are skipped with a warning and an unknown scene type uses top-down movement. A malformed resource, an ambiguous ID or an escaping path stops the import in either mode.

## Asset packs

An asset pack can be nested, for example `plugins/studio/flight kit/backgrounds/dock.png`. Save the project in GB Studio so the corresponding `.png.gbsres` sidecar and scene references exist. The importer uses the actual relative asset path and the ID from the sidecar. In single-file projects a resource can instead specify `"plugin": "studio/flight kit"` and `"filename": "dock.png"`.

The supported asset folders are `backgrounds`, `sprites`, `tilesets`, `music` and `sounds`. The usual [graphics limits](gb-studio.md) and [music and sound formats](music.md) apply. Palette, actor and trigger prefab and custom script resources can also live in plugins. Relative paths cannot contain parent references. Symlinks may not take the importer outside the project.

## Run JavaScript during import

Use the default static importer for projects you have not reviewed. For an event that computes fields, loads data, defines classes, iterates, or uses other JavaScript features, enable the [QuickJS worker](../blood_gbc/gbs/js_runtime.py) explicitly. `make setup` installs the runtime. When installing the Python package independently, include the `javascript` extra.

```sh
blood-gbc import-gbs samples/sky-relay relay --javascript --strict
blood-gbc build samples/sky-relay/project.gbsproj --javascript --strict --mbc5 -o build/relay.gbc
```

The importer loads each `event*.js`, `event*.cjs` or `event*.mjs` handler once in its own JavaScript realm. JavaScript runs on the build machine during import. Its helper calls become Blood source. The generated game has no JavaScript dependency.

Use CommonJS `require()`, static ES imports or dynamic `import()` for relative JavaScript and JSON files inside the event directory. An ES module can use top-level `await`. For example, `const { default: scores } = await import("./scores.json")` loads a local JSON file. Dependencies are cached per handler. `import.meta.url` names a virtual location under `plugin://events/`. Handlers can return promises that settle through microtasks. Branch callbacks must finish synchronously.

Named and namespace imports are read-only live bindings. For example, after `import { count, increment } from "./counter.js"`, a call to `increment()` can change the value you read from `count`. Re-exports preserve that behavior. Explicit exports take priority over `export *`. Access circular dependencies inside functions after the modules finish loading. Reading an export during cyclic initialization can fail. Use `import()` to load an asynchronous module from CommonJS.

For example, save a JSON array of numbers in `events/rewards.json` next to this `events/eventRewards.js` module.

```js
import { readJSON } from "plugin-api";
const rewards = readJSON("rewards.json");
export const id = "EVENT_REWARDS";
export const fields = [{ key: "score", type: "variable", defaultValue: "0" }];

export function compile(input, helpers) {
  const values = rewards.filter(Number.isInteger);
  const total = values.reduce((sum, item) => sum + item, 0);
  helpers.variableAdd(input.score, total);
}
```

The worker implements `plugin-api` methods `readJSON`, `readText`, and `readFile`. Binary reads return a `Uint8Array`. The localization helper returns its key. Files are snapshots of the event directory, excluding hidden files and `node_modules`. The worker exposes no shell, host callbacks, network API or Node.js runtime. Use trusted code. Resource limits reduce the impact of faulty plugins and do not provide operating-system isolation.

Each directory can contain up to 512 files totaling 2 MiB. A module can use up to 256 KiB of source and 24 MiB of QuickJS memory. Execution has a CPU budget and a five-second worker deadline per request. A single event can issue up to 4,096 helper calls. Errors include the plugin or event name and discard the failed expansion. Use `--strict` to make any warning abort the import.

Both translation modes share the helper interface below. The JavaScript worker also recognizes GB Studio's platformer and adventure state and callback sequences. Arbitrary access to GBVM internals is outside this interface.

## Event plugins

Place a module in `plugins/flight/events/eventReward.js`. This example gives the player a configurable reward, then runs the attached events.

```js
const id = "EVENT_REWARD";
const fields = [
  { key: "score", type: "variable", defaultValue: "0" },
  { key: "points", type: "number", defaultValue: 3 },
  { key: "true", type: "events" }
];
const compile = (input, helpers) => {
  const { variableAdd, compileEvents } = helpers;
  variableAdd(input.score, input.points);
  compileEvents(input.true || []);
};
module.exports = { id, fields, compile };
```

The default [translator](../blood_gbc/gbs/event_js.py) uses a JavaScript syntax tree. It translates a bounded subset of the [GB Studio event interface](https://github.com/chrismaltby/gb-studio/blob/f80ab72b5813650bde7451ef7c6c04d0414d7da5/src/lib/project/loadScriptEventHandlers.ts). It reads literal field defaults, input properties and child scripts. Local declarations, object destructuring, arrays and objects, simple templates, arithmetic, comparisons, short-circuit logic, early return, `if` and `switch` can depend on the editor's input values. A local `let` binding may be reassigned. Simple scalar conversions use `Number`, `String` and `Boolean`. Numeric expressions can call `Math.abs`, `Math.ceil`, `Math.floor`, `Math.max`, `Math.min` and `Math.round`. The [Relay event](../samples/sky-relay/plugins/Relay/events/eventRelayPing.js) converts a pitch to a pulse period this way. Use a helper such as `ifScriptValue` to branch on a variable at cartridge runtime.

An event can also inspect `helpers.entityType` (scene, actor or trigger), `helpers.sceneIndex` (zero-based), `helpers.entity` and `helpers.scene`. The two objects expose only saved scalar metadata, when available. This includes `id`, `name`, `type`, `x`, `y`, `width`, `height`, `direction` and `spriteSheetId`. For a live position use an actor helper. Changing the active actor only affects the current expansion. `callScript(id, input)` accepts the same parameter object as a [reusable script](gb-studio.md#scripts-and-timing).

| Purpose | Supported helpers |
| --- | --- |
| Dialogue, script flow and input | `textDialogue`, `textChoice`, `textMenu`, `waitScriptValue`, `wait` (frames), `compileEvents`, `callScript`, `scriptEnd`, `inputAwait`, `inputScriptSet`, `inputScriptRemove`, `ifInput`, `ifScriptValue`, `ifVariableTrue`, `ifVariableFalse`, `ifVariableCompareScriptValue` |
| Script loops | `whileScriptValue`, `getNextLabel`, `labelDefine`, `labelGoto` |
| Arrays and conditions | `arraySetToScriptValues`, `arrayShuffle`, `arrayForEach`, `ifValueInArray`, `caseVariableConstValue`, `ifVariableBitwiseValue`, `ifVariableCompare`, `ifVariableValue`, `ifDeviceCGB`, `ifDeviceGBA`, `ifDeviceSGB`, `ifCurrentSceneIs` |
| Variables | `variableSetToTrue`, `variableSetToFalse`, `variableAddFlags`, `variableClearFlags`, `variablesReset`, `variableSetToValue`, `variableSetToScriptValue`, `variableCopy`, `variableInc`, `variableDec`, `variableAdd`, `variablesScriptValueOperation` |
| [Expressions and data](gb-studio.md#expressions-and-data) | `variableEvaluateExpression`, `ifExpression`, `variableDataTableLookup`, `variablesOperation`, `variableValueOperation`, `variableSetToRandom`, `variableRandomOperation`, `seedRng`, `rateLimitConstValue` |
| [Battery saves](gb-studio.md#battery-saves) | `dataSave`, `dataLoad`, `dataPeek`, `dataClear`, `ifDataSaved` |
| Actor selection and movement | `actorSetActive`, `actorSetById`, `actorActivate`, `actorDeactivate`, `actorInvoke`, `actorGetPosition`, `actorSetPosition`, `actorSetPositionToScriptValues`, `actorSetPositionRelativeByScriptValues`, `actorMoveToVariables`, `actorSetPositionToVariables`, `actorSetFrameToVariable`, `actorMoveToScriptValues`, `actorMoveRelativeByScriptValues`, `actorPush`, `actorSetMovementSpeed`, `actorSetCollisions`, `actorSetBoundToScriptValues`, `playerBounce` |
| Sprite sheets and effects | `playerSetSprite`, `actorSetSprite`, `spritesHide`, `spritesShow`, `actorFXFlicker`, `actorFXSplitIn`, `actorFXSplitOut` |
| Actor conditions | `ifActorAtPositionByScriptValues`, `ifActorDirectionScriptValue`, `ifActorRelativeToActor`, `ifActorDistanceScriptValueFromActor` |
| Poses and updates | `actorGetDirection`, `actorSetDirection`, `actorSetDirectionToScriptValue`, `actorSetState`, `actorSetFrame`, `actorSetFrameToScriptValue`, `actorSetAnimate`, `actorSetAnimationSpeed`, `actorShow`, `actorHide`, `actorStartUpdate`, `actorStopUpdate` |
| Color | `fadeIn`, `fadeOut`, `paletteSetBackground`, `paletteSetSprite`, `paletteSetUI` |
| Scene, camera and timers | `idle`, `sceneSwitch`, `sceneSwitchUsingScriptValues`, `scenePushState`, `scenePopState`, `scenePopAllState`, `sceneResetState`, `sceneUpdatePause`, `sceneUpdateResume`, `cameraMoveToScriptValues`, `cameraSetBoundsToScriptValues`, `cameraSetPropertyToScriptValue`, `cameraLock`, `cameraShakeScriptValue`, `timerScriptSet`, `timerRestart`, `timerDisable` |
| Projectiles | `loadProjectile`, `getProjectileIndex`, `launchProjectileInDirection`, `launchProjectileInAngle`, `launchProjectileInAngleVariable`, `launchProjectileInSourceActorDirection`, `launchProjectileInActorDirection`, `launchProjectileTowardsActor` |
| Audio and engine | `musicPlay`, `musicStop`, `musicSetMuteMask`, `musicRoutineSet`, `soundPlay`, `soundStartTone`, `soundPlayBeep`, `soundPlayCrash`, `engineFieldSetToScriptValue`, `engineFieldSetToDefault`, `engineFieldStoreInVariable` |

Pass a [loaded slot number](scene-engines.md#actors-and-projectiles) or a reference from `getProjectileIndex` as the first argument of a launch helper. The reference supports an availability check such as `index < 0`. Use a numeric slot when the game needs to replace a definition at runtime.

Conditional helpers and `whileScriptValue` accept child event lists or inline, synchronous arrow functions with no parameters. The translator reads each branch once. The cartridge evaluates the condition at runtime. Within a branch callback you can read outer bindings and declare local variables.

```js
h.whileScriptValue(input.condition, () => {
  h.compileEvents(input.true || []);
  h.variableDec(input.counter);
});
```

Local labels can form [structured script loops](gb-studio.md#scripts-and-timing). Define a fresh `getNextLabel()` result at the start of the body and use `labelGoto` on that label at the end. The translator also recognizes a label immediately followed by a condition whose true branch ends in the matching jump and whose false branch is empty. Named, forward, crossed and unpaired jumps are rejected.

In the static translator an unsupported helper, file access or unsupported JavaScript construct in the selected code path rejects that invocation before its helper calls are emitted. Editor labels and unused declarations are ignored. Raw VM instructions, imported functions, arbitrary function calls, writes to objects or nonlocal bindings, JavaScript loops and dynamic code are outside this subset. Each module is limited to 256 KiB. Each expansion has a budget of 4,096 translation steps, and the normal 24-level and 16,384-event limits apply to generated scripts.

## Native engine plugins

After running `make setup-native`, use `--native` for trusted C and assembly
plugins. The [native engine guide](native.md) covers ordered unified patches,
local engine trees, selected scene controllers, engine fields, and
`nativeCall` or `_callNative` from JavaScript. Only the optional QuickJS mode
implements the low-level plugin stack. You can also use declarative adapters
without either toolchain extension.

## Custom scene types and event adapters

A native [engine plugin](https://github.com/chrismaltby/gb-studio/blob/f80ab72b5813650bde7451ef7c6c04d0414d7da5/src/lib/compiler/enginePlugins.ts) can declare a new scene type in `engine/engine.json`. To port its behavior, add `blood-gbc.json` at the plugin root beside `engine/` or `events/`. The following adapter maps the plugin's `GLIDER` scene type to the adventure controller, initializes a flag, and increments a counter each update. It also supplies a replacement for an event named `EVENT_BONUS`.

```json
{
  "format": 1,
  "sceneTypes": {
    "GLIDER": {
      "base": "ADVENTURE",
      "init": [
        { "command": "EVENT_SET_TRUE", "args": { "variable": "1" } }
      ],
      "update": [
        { "command": "EVENT_INC_VALUE", "args": { "variable": "2" } }
      ]
    }
  },
  "events": {
    "EVENT_BONUS": {
      "defaults": { "amount": 5 },
      "script": [
        {
          "command": "EVENT_VARIABLE_MATH",
          "args": { "vectorX": "0", "operation": "add", "value": { "$arg": "amount" } }
        },
        { "$children": "true" }
      ]
    }
  }
}
```

A scene may also map directly to a base name such as `"GLIDER": "SHMUP"`. The six [base controllers](scene-engines.md) are `TOPDOWN`, `PLATFORM`, `ADVENTURE`, `SHMUP`, `POINTNCLICK` and `LOGO`. The custom scene's own player sprite setting takes priority. The init hook runs before the scene's start script. The update hook runs after the controller and actor updates when the game loop is free. Script waits are synchronous.

An event may be a bare list of events if it has no defaults. `$arg` inserts one input value and `$children` splices a named block into an event list. Use `{"$entity": "id"}` for the event owner's ID or `{"$scene": "name"}` for a scene name. The same saved fields as in the JavaScript interface are available. Values are data and are never interpolated into Blood source. The adapter takes precedence over a JavaScript event of the same ID in the same folder. Two different plugins declaring the same event or scene type produce an error.

A mapping implements only its selected controller and explicit hooks. To apply the original replacement files, patches and version-specific engine variants, enable the native importer. Review the adapter against the original plugin and test the resulting ROM.

## Compare with GB Studio event modules

After `make setup` and `make test-all`, run the [event comparison](../tests/check_events.py) with a trusted local copy of the [GB Studio event directory](https://github.com/chrismaltby/gb-studio/tree/f80ab72b5813650bde7451ef7c6c04d0414d7da5/src/lib/events).

```sh
.venv/bin/python tests/check_events.py /path/to/gb-studio/src/lib/events --inventory
```

The check builds two small rooms twice. One build uses the built-in events and the other loads 14 original JavaScript handlers. PyBoy, mGBA and Gambatte run the same controller inputs and check scores, actor positions, sprite changes and effect timing. The optional `--inventory` flag also tries to expand each module with default inputs. That count is a diagnostic. Some events require a scene, project assets or valid references to other events.
