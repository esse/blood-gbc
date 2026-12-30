"""Optional independent MOD timing oracle. All fixtures contain control data only."""

import ctypes
import ctypes.util

import pytest
from tracker import mod

from blood_gbc.music.formats import read_mod
from blood_gbc.music.render import render


@pytest.fixture(scope="module")
def openmpt():
    name = ctypes.util.find_library("openmpt")
    if not name:
        pytest.skip("install libopenmpt for the independent timing comparison")
    lib = ctypes.CDLL(name)
    ptr = ctypes.c_void_p
    lib.openmpt_module_create_from_memory.argtypes = [
        ctypes.c_char_p,
        ctypes.c_size_t,
        ptr,
        ptr,
        ptr,
    ]
    lib.openmpt_module_create_from_memory.restype = ptr
    lib.openmpt_module_get_duration_seconds.argtypes = [ptr]
    lib.openmpt_module_get_duration_seconds.restype = ctypes.c_double
    lib.openmpt_module_destroy.argtypes = [ptr]
    lib.openmpt_module_destroy.restype = None
    return lib


@pytest.mark.parametrize(
    "speed,tempo,count,hold",
    [
        (6, 125, 0, 0),
        (6, 125, 2, 0),
        (6, 125, 2, 3),
        (4, 150, 0, 0),
        (5, 125, 6, 0),
        (3, 180, 4, 7),
        (15, 100, 15, 15),
        (9, 144, 3, 7),
        (2, 125, 1, 1),
    ],
)
def test_mod_pass_duration(openmpt, speed, tempo, count, hold):
    data = mod(
        {
            0: {0: (0, 0, 15, speed), 1: (0, 0, 15, tempo)},
            1: {0: (0, 0, 14, 0x60)},
            3: {0: (0, 0, 14, 0x60 + count)},
            4: {0: (0, 0, 14, 0xE0 + hold)},
            6: {0: (0, 0, 11, 0)},
        }
    )
    reference = openmpt.openmpt_module_create_from_memory(data, len(data), None, None, None)
    assert reference
    try:
        seconds = openmpt.openmpt_module_get_duration_seconds(reference)
    finally:
        openmpt.openmpt_module_destroy(reference)
    assert abs(render(read_mod(data))[1] - seconds * 60) < 1.00001
