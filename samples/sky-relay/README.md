# Sky Relay

Carry a letter across the mountains and light three radio beacons. This is a small, original GB Studio 4 project with six scene types, an editable tracker score and a local event plugin. All six scenes run on one cartridge.

<img src="../../docs/sky-relay/title.png" width="240" height="216" alt="Sky Relay title screen with a plane flying over a mountain city."> <img src="../../docs/sky-relay/terminal.png" width="240" height="216" alt="Two pilots meet at the air mail terminal."> <img src="../../docs/sky-relay/jump.png" width="240" height="216" alt="A pilot jumping over the cargo on the gantry.">

<img src="../../docs/sky-relay/hover.png" width="240" height="216" alt="The cursor points to a beacon in the northeast corner of the radio chart."> <img src="../../docs/sky-relay/pulse.png" width="240" height="216" alt="The plane sends a signal toward a beacon at sunset."> <img src="../../docs/sky-relay/delivered.png" width="240" height="216" alt="A successful delivery at night with three beacons lit.">

## Play

Run these commands from the repository root. The build reads the project with strict import checks.

```sh
make setup
make sky-relay
.venv/bin/pyboy build/sky-relay.gbc
```

| Scene | Controls and route |
| --- | --- |
| Title · Logo | Press **Start** or **A**. |
| Air mail terminal · Adventure | Walk right to the dispatcher. Face them, tap **A** for the letter, release, then tap **A** to close the message. Step down one tile and walk east past them. |
| High gantry · Platform | Run right. Hold **A** just before the crates to jump over them. Keep moving right. |
| Radio chart · Point and Click | Move the cursor up and right to the flashing target on the northeast island. Press **A**. The western island gives a hint. |
| Cloud corridor · Shoot ’Em Up | Tap **A** to fire. The first target is straight ahead. Fly up four tiles for the second, then down four for the last. Fire again if you miss. Hit the final beacon to land. |
| Night delivery · Top Down | Walk right and press **A** next to the postmaster. The delivery slip shows how many beacons you lit. Advance both pages to start over. |

## Look inside

The [project](project.gbsproj) uses split resources. The [Relay plugin](plugins/Relay/plugin.json) supplies the spark and beacon sprites, the [Aerogram score](plugins/Relay/music/aerogram.uge), a [radio squelch](plugins/Relay/sounds/radio.wav) for the map lock and [Relay ping](plugins/Relay/events/eventRelayPing.js). Each hit invokes the plugin to add a point and briefly borrow pulse channel 1 for a tone. The score continues under the effect. In the [flight scene](project/scenes/flight/scene.gbsres) the control hint stays fixed, the sun and clouds scroll at quarter speed and the city moves at full speed.

To edit the generated Blood game, import once into a fresh directory.

```sh
.venv/bin/blood-gbc import-gbs samples/sky-relay relay-port --strict
.venv/bin/blood-gbc build relay-port --mbc5 --title "SKY RELAY" -o build/relay-port.gbc
```

Start with `import.json` for the asset and scene index. The flight scene is in `room4.blood`, the tracker data is in `track0.blood`, the radio effect is in `sound0.blood` and the movement and projectile code lives in `controllers.blood` and `projectiles.blood`. The [playthrough test](../../tests/test_sky_relay.py) uses only controller input and compares eleven checkpoints across PyBoy, mGBA and Gambatte.
