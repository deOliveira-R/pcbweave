"""Where a named MCU pin file is found: a file beside the board.toml or pinmap.json that names it, else one of the
package's own pin files; an absolute path stands as it is (pcbweave.snapshot.pin_file_name, schemas.load)."""
import json
import shutil

from pcbweave import schemas, snapshot as S

from .conftest import FIXTURES, INTENT, read

PACKAGE_PIN_FILE = "stm32g0b1_ufqfpn48.json"      # the pin file board1's board.toml names


def test_a_package_pin_file_keeps_its_name():
    board = schemas.load_board(INTENT)
    [mcu] = board["mcu"].values()
    assert mcu["pin_file"] == PACKAGE_PIN_FILE
    assert S.pin_file_path(mcu["pin_file"]) == S.PIN_FILES / PACKAGE_PIN_FILE


def test_a_pin_file_beside_the_board_is_found_there_and_carried_as_its_path(tmp_path):
    shutil.copyfile(INTENT, tmp_path / "board.toml")
    shutil.copyfile(S.PIN_FILES / PACKAGE_PIN_FILE, tmp_path / PACKAGE_PIN_FILE)
    for name in ("net.net", "mechanics.json"):
        shutil.copyfile(INTENT.parent / name, tmp_path / name)
    board = schemas.load_board(tmp_path / "board.toml")
    [mcu] = board["mcu"].values()
    assert mcu["pin_file"] == str((tmp_path / PACKAGE_PIN_FILE).resolve())
    assert board["netlist"] == str(tmp_path.resolve() / "net.net")


def test_a_pin_map_finds_its_pin_file_beside_it_or_by_absolute_path(tmp_path):
    pinmap = read(FIXTURES / "board1_rev_c/pinmap.json")
    local = tmp_path / "pins.json"
    shutil.copyfile(S.PIN_FILES / PACKAGE_PIN_FILE, local)
    [part] = pinmap["parts"].values()
    part["pin_file"] = local.name
    (tmp_path / "pinmap.json").write_text(json.dumps(pinmap))
    [loaded] = schemas.load("pinmap", tmp_path / "pinmap.json")["parts"].values()
    assert loaded["pin_file"] == str(local.resolve())
    assert S.pin_file_path(loaded["pin_file"]) == local.resolve()
    assert S.load_pin_file(loaded["pin_file"]) == S.load_pin_file(PACKAGE_PIN_FILE)
