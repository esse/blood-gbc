"""Scrolling strip wrap, metasprites and LCD window in the native console ABI."""

import io

from conftest import DEBUG, STATUS, TRAP, pyboy


def test_window_shadow_sprites_and_blit(rom):
    with pyboy(rom("checks.scene_io")) as emu:
        mem = emu.memory
        assert mem[DEBUG] == ord("2")
        assert mem[0xFE98:0xFEA0] == [24, 14, 77, 0, 22, 22, 78, 32]
        assert mem[0xFF40] == 0xF3
        assert mem[0xFF4A:0xFF4C] == [128, 7]
        assert bytes(mem[0x9C00:0x9C14]) == b"   WINDOW IS OPEN   "
        assert bytes(mem[0x9C20:0x9C34]) == b"PRESS A TO CONTINUE "
        for i, address in enumerate((0x9BFF, 0x9BE0, 0x981F, 0x9800)):
            assert mem[0, address] == ord("A") + i
            assert mem[1, address] == 1 + i
        mem[DEBUG + 254] = 1
        emu.tick(4, True, False)
        assert mem[0xFF40] == 0x93
        mem[DEBUG + 254] = 7
        emu.tick(4, True, False)
        assert not any(mem[0xFE00:0xFEA0])
        assert mem[TRAP] == 0


def test_invalid_scene_arguments_trap(rom):
    with pyboy(rom("checks.scene_io")) as emu:
        state = io.BytesIO()
        emu.save_state(state)
        for mode in range(2, 7):
            state.seek(0)
            emu.load_state(state)
            emu.memory[DEBUG + 254] = mode
            emu.tick(8, True, False)
            assert emu.memory[STATUS : TRAP + 1] == [255, 6]
