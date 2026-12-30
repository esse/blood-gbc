# Sky Relay Crosswind

Fly through a mountain pass in shifting wind. This shorter route through [Sky Relay](../sky-relay/README.md) combines an imported JavaScript event, a patched native controller and a timer-driven tracker. It uses the original project's artwork and score without changing the source project.

<img src="../../docs/crosswind/prompt.png" width="240" height="216" alt="The Crosswind drill explains the flight controls."> <img src="../../docs/crosswind/signal.png" width="240" height="216" alt="The plane approaches a beacon above the mountain city."> <img src="../../docs/sky-relay/delivered.png" width="240" height="216" alt="The pilot delivers the letter with three beacons lit.">

## Play

Run these commands from the repository root. This example opts into the bundled C and JavaScript plugins. The [native toolchain](../../docs/native.md#setup) uses SDCC.

```sh
make setup
make crosswind
.venv/bin/pyboy build/crosswind.gbc
```

1. Press **Start** or **A** at the title, then **A** to close the briefing.
2. Steer with **Up** and **Down**. Hold **B** to slow down while lining up a signal. The wind keeps pushing the plane.
3. Press **A** to send a pulse when a beacon comes into view. The first is straight ahead, the second is higher and the last is lower. A successful hit makes the beacon disappear.
4. After landing, walk right to the postmaster. Press **A** to deliver the letter and see your score. Advance the dialogue to fly again.

Press **Select** during flight to save. A short beep confirms the checkpoint. Press **Select** on the title screen to resume, even after restarting the emulator. Keep the emulator’s battery file alongside the cartridge. **Start** and **A** still begin a fresh flight.

## Make a change

Export a new, editable GB Studio project and import a standalone Blood package.

```sh
.venv/bin/python samples/crosswind/prepare.py --export build/drill
.venv/bin/blood-gbc import-gbs build/drill/project.gbsproj build/drill-port --native --javascript --strict
.venv/bin/blood-gbc build build/drill-port --mbc5 --title CROSSWIND -o build/drill.gbc
```

* [The event](plugins/Flight/events/eventWindProfile.js) loads [eight wind values](plugins/Flight/events/profiles.json), checks that they sum to zero and scales them into signed native arguments. Its load callback rebuilds the C weather table and restarts the music. Change the flight scene's `profile` value to `calm` to remove the gusts.
* [The controller](plugins/Flight/engine/src/states/shmup.c) sets the plane's speed, applies the gusts and moves the camera. The wind phase lives in saved project variable 2. [Airbrake](plugins/Airbrake/engine/src/states/shmup.c.patch) changes the speed with **B** held from 24 to 4 subpixels per update. Remove the Airbrake plugin from the exported project to compare.
* [The preparation script](prepare.py) sets the practice copy of Aerogram to a 64 Hz tracker clock. Only the timer fields change. Music continues while Blood handles the projectile and the beacon's sound effect.
* [The emulator route](../../tests/test_crosswind.py) checks the speed change, wind drift, all three hits, delivery and replay in PyBoy, mGBA and Gambatte.

For edits to the merged C source in `build/drill-port/native`, run `blood-gbc native build/drill-port` and rebuild the package. Changes to source plugins require a fresh import. Keep your edited project outside `build` if you clean that directory.
