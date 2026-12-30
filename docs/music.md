# Tracker music and sound effects on Game Boy Color

An imported scene can play a saved [GB Studio music track](https://www.gbstudio.dev/docs/assets/music/) through the four hardware voices. You can also compile a track for a hand-written Blood game.

## Add a track to a Blood package

Start in the repository after `make setup`. This example uses [Aerogram](../samples/sky-relay/plugins/Relay/music/aerogram.uge), the original score for [Sky Relay](../samples/sky-relay/README.md).

```sh
source .venv/bin/activate
blood-gbc new sound-check
blood-gbc music samples/sky-relay/plugins/Relay/music/aerogram.uge -o sound-check/song.blood --namespace game.song
```

Replace the starter's `main.blood` with the following code.

```blood
namespace game

pub fn main() {
    provide { gbc.Console } {
        game.song.play(1)
        loop {
            gbc.Console.present()
            if gbc.Console.buttons() & gbc.START != 0 { break }
        }
        gbc.Console.music_stop()
    }
}
```

Build with `blood-gbc build sound-check --mbc5` and play with `pyboy build/sound-check.gbc`. The top-level `play` function takes a repeat flag. Pass `0` for one pass through the reachable sequence, or `1` to return to the loop point. To edit the arrangement, change the tracker file and regenerate the module. Use `--check` to detect stale output and `--strict` to reject conversion warnings. The command refuses to overwrite a hand-written module.

## Import from GB Studio

Keep music assets and their metadata with the project. Each referenced track becomes one `trackN.blood` module, even when several scenes play it. The `music` entries of `import.json` identify the source ID, module, title, format, duration in display frames, player ticks, timer divider, compiled byte count and warnings. For a timer-based track the frame count is a wall-time estimate.

| GB Studio command | Cartridge behavior |
| --- | --- |
| `EVENT_MUSIC_PLAY` | Select `musicId` and start at the beginning. An explicit `loop` flag requests repetition. |
| `EVENT_MUSIC_STOP` | Stop the tracker. A timed effect already playing can finish. |
| `EVENT_MUTE_CHANNEL` | The `channels` array lists active voices numbered 0–3. The mask applies to both speakers and survives track changes. |
| `EVENT_SET_MUSIC_ROUTINE` | Register the child script for a tracker routine number from 0 to 3. Effect 6 sets a pending bit for that routine. The scene loop runs pending scripts in registration order. |

Playback continues through dialogue, menus and busy game code. Script callbacks run on the next available game update. Repeated signals for the same routine before that update coalesce. A new play or explicit stop clears pending signals. Tracker routine source embedded in a file is never executed.

## Sound effects

`EVENT_SOUND_PLAY_EFFECT` accepts the built-in beep, crash and tone effects. Tone frequency is in Hz and beep pitch runs from 1 to 8. Duration is in seconds up to 4.25. The optional wait pauses the script for that many display frames.

From Blood, `gbc.Console.effect(1, 1849, 30, 1)` borrows pulse 1 for 30 VBlanks. The second argument is a hardware period from 0 to 2047, or the noise polynomial byte for channel 4. A single effect can play at a time. Priority 2 wins over 1 and 0, and a new effect wins a tie.

The [effect player](../blood_gbc/effects.asm) reserves 24 bytes at `$C0D8–$C0EF` in programs that use it. It keeps a copy of the tracker's latest voice settings while the effect owns the channel. The sequencer advances normally. On release the tracker voice is retriggered with those settings, which can restart an envelope. A new song or `silence()` cancels any timed effect. The [audio tests](../tests/test_effects.py) measure the pulse frequency before, during and after the interruption in PyBoy, mGBA and Gambatte.

### Play a sound file

Use a [GB Studio sound asset](https://www.gbstudio.dev/docs/assets/sound-effects/) as the event's `type`. The importer finds sound IDs in the project and in plugin packs, and converts only the requested effects. It records the format, duration in timer ticks, channel mask and byte count in `import.json` under `sounds`. A file effect starts asynchronously and shares the same priority rules as the built-in effects. Its duration comes from the file.

In a Blood project, generate a module for each effect and call `game.radio.play(1)` to start the radio sound at medium priority.

```sh
blood-gbc sound samples/sky-relay/plugins/Relay/sounds/radio.wav \
  --namespace game.radio -o sound-check/radio.blood --strict
```

| Source | Conversion |
| --- | --- |
| `.wav` | Mono or stereo 8, 16, 24 or 32-bit integer PCM up to 384 kHz and 60 seconds. Channels are averaged and resampled to 8192 Hz. The wave channel plays four-bit samples in blocks of 32. Each second costs 4608 ROM bytes plus bank links. |
| `.vgm`, `.vgz` | [VGM 1.61 or later](https://github.com/vgmrips/vgmplay-legacy/blob/master/VGMPlay/vgmspec171.txt) with Game Boy writes (`B3`), waits (`61`, `62`, `63`, `70–7F`) and end (`66`). Waits round against the cumulative time. Plays once. Loops and nonstandard master volume produce warnings. Commands for other chips are rejected. |
| FX HAMMER `.sav` | Select a populated slot from 0 to 59 with `--effect` or the event's `effect` field. The default is slot 0. A slot can use pulse 2, noise or both, with stereo routing. |

The [clip player](../blood_gbc/clips.asm) reserves the [hardware timer](https://gbdev.io/pandocs/Timer_and_Divider_Registers.html) at 256 Hz. The reload value adjusts to the CGB CPU speed. It saves the ROM bank, writes only the borrowed voices and restores tracker settings and wave RAM when finished. Timing is quantized to one tick and can vary around sprite DMA and interrupt handling. A clip can continue during a scene upload. The compiler caps files at 16 MiB including decompressed VGM data, encoded streams at 2 MiB, and playback at ten minutes. The [clip tests](../tests/test_clips.py) measure pitch, stereo routing, priority, restoration and bank switching.

## Formats and conversion

### UGE

[UGE](https://www.gbstudio.dev/docs/assets/music/music-huge/) versions 0–6 use two pulse voices, a wave voice and noise. The converter reads each channel’s order list, instrument lengths, envelopes, sweep, duty, wave RAM, noise width, legacy noise offsets and instrument subpatterns. A note with no instrument changes pitch without restarting the instrument.

| Command | Behavior |
| --- | --- |
| `0xy`, `1xx`, `2xx`, `3xx`, `4xy` | Arpeggio, slides up and down, tone portamento and vibrato. Arpeggio and vibrato follow the wrapping eight-bit counter across rows. |
| `5xx`, `6xx`, `7xx`, `8xx` | Master volume, routine cue 0–3, delayed trigger and stereo routing. A delayed instrument loads at row start. |
| [`9xx`](https://github.com/chrismaltby/gb-studio/blob/f80ab72b5813650bde7451ef7c6c04d0414d7da5/src/components/music/helpers/hUGEDriver/hUGEDriver.asm#L764) | Pulse duty and length on channels 1 and 2, waveform 0–15 on channel 3, noise counter mode on channel 4. |
| `Axy`, `Cxy`, `Exx` | Apply a volume slide on the first tick, set level and envelope, or cut the note at the selected tick. Wave levels use the four NR32 settings. |
| `Bxx`, `Dxx`, `Fxx` | One-based order jump, one-based row break and ticks per row. `F00` lasts 256 ticks. |

On a row, `700` and delays at least as long as the row skip the trigger entirely. Empty rows after a skipped note preserve the last audible pitch. A later slide uses the stored pitch of the skipped note. Instrument subpatterns still run during the delay and can change pitch before the trigger.

Instrument steps run after the channel’s row effect on each tick. They can apply note offsets, jump within the table, slide pitch or volume, change the waveform, set routing, issue a cue or change the song position and speed. In an instrument subpattern, `7xx` retriggers when the current tick within the row equals `xx`, including tick zero. An instrument `Exx` cuts only on tick zero regardless of its parameter. Use a row `Exx` to cut at a particular tick.

Keep pulse and wave offsets within the 72-note range. The converter clamps their periods to 0–2047. A wave volume slide reads back the two level bits and the fixed bits of NR32 before applying the slide. On the noise channel the driver converts a byte to an NR43 polynomial. Ordinary slides change the noise output temporarily, while tone portamento also moves the saved period.

A normal track runs at one tick per VBlank. For [timer-based tempo](https://eldred.fr/fortISSimO/rgbds.html), the UGE 6 divider selects `4096 / (256 - divider)` ticks per second. Dividers 0–240 cover 16–256 Hz. A higher value fails conversion. The [timer handler](../blood_gbc/audio_timer.asm) shares the clip player’s 256 Hz clock and accumulates the fractional tick phase in two bytes at `$C2F8–$C2F9`. For example, a divider of 211 alternates two- and three-interrupt intervals to average about 91 Hz. A timer-driven song can continue with the LCD off. Interrupt latency and very dense register updates can affect timing.

### Four-channel MOD

[GBT MOD](https://www.gbstudio.dev/docs/assets/music/music-gbt/) uses 31 instrument slots. Pulse instruments use slots 1–4, wave instruments 8–15 and noise instruments 16–31. MOD sample bytes are ignored. Wave and noise timbres are approximations. The interpreter retains 0–64 volume and Amiga periods while applying effects, then maps each update to Game Boy hardware.

| Command | Behavior |
| --- | --- |
| `0`–`4` | Arpeggio, slides up and down, tone portamento and vibrato. |
| `5`, `6`, `7`, `8` | Portamento or vibrato with a volume slide, tremolo, and stereo routing. Continuous pan becomes left, center or right. |
| `A`–`D`, `F` | Volume slide, order jump, volume, decimal row break, and speed or BPM. |
| `E1`–`E5`, `E7`, `E8` | Fine pitch slides, glissando, vibrato shape, finetune, tremolo shape and panning. |
| `E6`, `E9`–`EE` | Counted pattern loop, retrigger, fine volume up and down, note cut, note delay and pattern delay. |

Effects run on the original MOD ticks. The converter carries fractional frame time between rows when converting 50 Hz to the display rate. Use `--no-speed-conversion` or the asset setting `disableSpeedConversion` to retain tick counts at 125 BPM. Use `--strict` to reject sample offsets, Amiga filters and sample inversion, which all produce warnings.

## Loops and the native player

The first repeated position after counted loops marks the end of one-shot playback. For a looping track the compiler follows subsequent passes until the channel, effect and timing state repeats. It drops byte-identical passes. This allows a note carried into a loop to keep fading, for example. An unusually long or nonrepeating state cycle produces a warning and repeats the last complete pass. The converter limits source files to 16 MiB, expanded tracks to two hours and encoded register data to 2 MiB per track. The ROM limit still applies.

The generated Blood literal encodes a compact sequence of timed writes. The compiler checks packet lengths, loop and stop boundaries, timer rates and permitted registers before placing data in ROM. Existing `BGM1` modules still work. `BGM2` adds a first-pass end offset and clock divisor when needed. No song buffer is allocated on the heap. Under MBC5 the linker can split the stream at packet boundaries, including across the ninth bank bit.

The [player](../blood_gbc/music.asm) uses ten bytes at `$C0F0–$C0F9`. Interrupts preserve registers and the ROM bank. Sprite DMA and scrolling have priority. A VBlank-driven sequence needs a screen enabled with `present()` and pauses during long LCD-off uploads. Use `music_active()` to poll playback and `music_cues()` to consume the pending routine mask from Blood. `music_channels(15)` enables all four voices. The direct `pulse` and `noise` effects share channels 2 and 4 with the tracker and can replace a note until the next trigger. `silence()` also stops music.

## Verify the conversion

The [emulator tests](../tests/test_music.py) capture stereo samples, check an isolated voice against its expected frequency, measure [waveform changes](../tests/test_timbre.py), verify silence after stop and run a multi-bank stream while Blood is busy. The [clock tests](../tests/test_audio_timer.py) cover shared timer ownership, CPU speed changes and a fade sustained across a loop. If libopenmpt is installed, [MOD checks](../tests/test_openmpt.py) compare the duration of original control sequences against its interpreter.

For a separate [hUGEDriver comparison](../tests/check_huge.py), point the following command at a local copy of the [GB Studio driver directory](https://github.com/chrismaltby/gb-studio/tree/f80ab72b5813650bde7451ef7c6c04d0414d7da5/src/components/music/helpers/hUGEDriver).

```sh
.venv/bin/python tests/check_huge.py /path/to/hUGEDriver
```

The check assembles the supplied driver in a temporary cartridge and steps original test patterns in PyBoy. It compares pitch or noise polynomial, trigger timing, envelopes, duty or waveform, panning and master volume tick by tick. It covers all 72 note indices on each of the four channels, instrument effects and a counter wrap. This tests register state and key-ons. Audible results can still differ with other instruments, playback timing and driver versions.
