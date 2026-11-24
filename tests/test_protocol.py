"""协议行与路径解析的测试。不需要模拟器。"""
from __future__ import annotations

import json
import os

import pytest

from shinyrng import detect, paths, protocol


def test_make_row_normalizes_pid():
    row = protocol.make_row(100, 0x5afef9ec, [1, 2, 3, 4, 5, 6], "爽朗")
    assert row["pid"] == "5AFEF9EC"
    assert row["adv"] == 100
    assert row["ivs"] == [1, 2, 3, 4, 5, 6]
    assert row["shiny"] == 0


def test_make_row_accepts_str_pid():
    assert protocol.make_row(1, "abcd1234", [], "x")["pid"] == "ABCD1234"


def test_make_row_bool_shiny_becomes_int():
    assert protocol.make_row(1, 0, [], "x", shiny=True)["shiny"] == 1


def test_ui_mode_is_read_at_call_time(monkeypatch):
    """★ UI_MODE 以前在 import 时求值，环境变量后设无效。这里钉死行为。"""
    monkeypatch.setenv("RNG_UI", "1")
    assert protocol.ui_mode() is True
    assert bool(protocol.UI_MODE) is True
    monkeypatch.setenv("RNG_UI", "0")
    assert protocol.ui_mode() is False
    assert bool(protocol.UI_MODE) is False


def test_emit_is_silent_without_ui_mode(monkeypatch, capsys):
    monkeypatch.delenv("RNG_UI", raising=False)
    protocol.emit_point({"adv": 1})
    protocol.emit_progress(50.0, "half")
    assert capsys.readouterr().out == ""


def test_emit_point_format(monkeypatch, capsys):
    monkeypatch.setenv("RNG_UI", "1")
    protocol.emit_point({"adv": 7, "pid": "0000000A"})
    out = capsys.readouterr().out
    assert out.startswith("@@POINT ")
    assert json.loads(out[len("@@POINT "):])["adv"] == 7


def test_emit_zone_shape(monkeypatch, capsys):
    monkeypatch.setenv("RNG_UI", "1")
    protocol.emit_zone((3, 19), (20, [(19, 2, 5)]), "land",
                       name_of=lambda n: "小拉达")
    payload = json.loads(capsys.readouterr().out[len("@@ZONE "):])
    assert payload["map"] == [3, 19]
    assert payload["rate"] == 20
    assert payload["mons"] == [[19, 2, 5, "小拉达"]]


def test_paths_are_under_project():
    assert paths.PROJECT.name == "ShinyRNG"
    assert paths.ROMS.parent == paths.PROJECT
    assert paths.VAR.parent == paths.PROJECT
    assert paths.mgba_exe().parent == paths.EMULATORS / "mgba"
    assert paths.azahar_exe().parent == paths.EMULATORS / "azahar"


def test_rom_for_honours_env(monkeypatch, tmp_path):
    fake = tmp_path / "x.gba"
    fake.write_bytes(b"\0")
    monkeypatch.setenv("RNG_ROM", str(fake))
    assert paths.rom_for("FireRed") == fake


def test_detect_firered():
    rom = paths.rom_for("FireRed")
    if not rom.is_file():
        pytest.skip("没有 roms/FireRed 里的 ROM")
    info = detect.detect(rom)
    assert info is not None
    assert info["gen"] == "gen3"
