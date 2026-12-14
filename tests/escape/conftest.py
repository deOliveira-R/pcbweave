"""Inputs of the escape planner's tests: board1 (stripped, its intent, its floor plan) and the synthetic QFN-16 board
with a small made-up pin file and intent (tests/escape/data)."""
import json
import pathlib

import pytest

from pcbweave import schemas, snapshot as S, templates
from pcbweave.escape import planner

ROOT = pathlib.Path(__file__).resolve().parents[2]          # the tool's folder
FIXTURES = ROOT / "fixtures"
DATA = pathlib.Path(__file__).resolve().parent / "data"
BOARD1_INTENT = ROOT / "fixtures/board1/board.toml"
BOARD1_MCU = "U201"
BOARD1_TEMPLATE = "qfn48_7x7_p05"
QFN16 = "U1"
# The escape planner's target, in the solver's own measure of work: a plan is found within half of the limit the
# solver is given. Measured on 2026-12-14: 36.5 for board1's plan, 22.7 beside its pre-routes and other vias.
PLAN_WORK = 0.5 * planner.SOLVE_WORK


def read(path):
    return json.loads(pathlib.Path(path).read_text())


def qfn16_intent():
    """A board intent for the synthetic QFN-16 (only what the planner reads: [mcu.U1] and no routes). Signals cover
    every rule: ADC, timer, EXTI lines, an FDCAN pair and a signal fixed by hand on a limited-drive pin."""
    sig = [("A1", "adc"), ("A2", "adc"), ("A4", "adc"), ("B1", "exti"), ("B2", "exti"), ("B3", "timer"),
           ("B4", "gpio"), ("C2", "gpio"), ("C3", "exti"), ("C4", "gpio"), ("D3", "gpio")]
    signals = [{"net": n, "function": f, "why": "test"} for n, f in sig]
    signals += [{"net": "D1", "function": "fdcan_rx", "pair": "D2", "why": "test"},
                {"net": "D2", "function": "fdcan_tx", "pair": "D1", "why": "test"},
                {"net": "D4", "function": "gpio", "pin": "16", "fixed": "hand", "why": "test: fixed on the spare pin"}]
    return {"mcu": {QFN16: {"pin_file": str(DATA / "qfn16_pins.json"), "signals": signals}}, "routes": []}


@pytest.fixture(scope="session")
def board1_placed():
    return S.load(FIXTURES / "board1_placed/snapshot.json")


@pytest.fixture(scope="session")
def board1_board():
    return schemas.load_board(BOARD1_INTENT)


@pytest.fixture(scope="session")
def board1_template():
    return templates.available()[BOARD1_TEMPLATE]


@pytest.fixture(scope="session")
def qfn16():
    return S.load(FIXTURES / "synthetic/qfn16_lower_face.json")
