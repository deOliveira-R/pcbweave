"""The one command names every step, and hands a step its arguments."""
import importlib
import pathlib

import pcbweave
from pcbweave.__main__ import STEPS, main


def test_every_step_is_a_module_with_a_command_line():
    for step, module in STEPS.items():
        assert callable(importlib.import_module(module).main), step


def test_a_step_gets_its_arguments(capsys):
    try:
        main(["snapshot", "--help"])
    except SystemExit as stop:
        assert stop.code == 0
    assert "validate" in capsys.readouterr().out


def test_an_unknown_step_is_refused_with_the_list(capsys):
    assert main(["no_such_step"]) == 2
    assert "route" in capsys.readouterr().err


def test_where_is_the_folder_that_holds_the_package(capsys):
    assert main(["--where"]) == 0
    assert pathlib.Path(capsys.readouterr().out.strip()) == pathlib.Path(pcbweave.__file__).resolve().parents[1]


def test_version_is_one_line(capsys):
    assert main(["--version"]) == 0
    assert len(capsys.readouterr().out.strip().splitlines()) == 1
