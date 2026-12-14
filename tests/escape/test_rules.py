"""Pin rules: which pins a signal may take, and every broken rule found in a pin map."""
import pytest

from pcbweave import snapshot as S
from pcbweave.escape import rules as R

from .conftest import QFN16, qfn16_intent


@pytest.fixture
def pf():
    return S.load_pin_file(qfn16_intent()["mcu"][QFN16]["pin_file"])


@pytest.fixture
def mcu():
    return qfn16_intent()["mcu"][QFN16]


def sig(mcu, net):
    return next(s for s in mcu["signals"] if s["net"] == net)


def test_allowed_pins(pf, mcu):
    assert R.allowed_pins(pf, mcu, sig(mcu, "A1")) == ["1", "2", "4", "8", "12"]          # ADC channels
    assert R.allowed_pins(pf, mcu, sig(mcu, "B3")) == ["1", "6", "10"]                    # timer channels
    assert R.allowed_pins(pf, mcu, sig(mcu, "D1")) == ["5", "13"]                         # FDCAN rx
    assert R.allowed_pins(pf, mcu, sig(mcu, "D2")) == ["6", "14"]                         # FDCAN tx
    assert R.allowed_pins(pf, mcu, sig(mcu, "D4")) == ["16"]                              # fixed
    gpio = R.allowed_pins(pf, mcu, sig(mcu, "C2"))
    assert "16" not in gpio and "3" not in gpio and "9" not in gpio                       # drive limit, supply pins
    with_avoid = dict(mcu, avoid_pins=[{"pin": "7", "kind": "hand", "why": "test"}])
    assert "7" not in R.allowed_pins(pf, with_avoid, sig(mcu, "C2"))


def test_fixed_only_function_must_be_fixed(pf, mcu):
    with pytest.raises(ValueError):
        R.allowed_pins(pf, mcu, {"net": "TX", "function": "uart_tx", "why": "test"})


GOOD = {"A1": "1", "A2": "2", "A4": "4", "D1": "5", "D2": "6", "B1": "7", "B3": "10", "B2": "11", "C2": "8",
        "C3": "12", "C4": "13", "D3": "14", "B4": "15", "D4": "16"}


def test_a_good_map_has_no_violation(pf, mcu):
    assert R.violations(pf, mcu, GOOD) == []


@pytest.mark.parametrize("change, words", [
    ({"A1": "7", "B1": "1"}, "does not offer adc"),             # ADC signal on a pin without a channel
    ({"B3": "11", "B2": "10"}, "does not offer timer"),
    ({"D1": "13"}, "not one FDCAN pair"),                       # rx on the other pair's pin
    ({"C3": "4", "A4": "12"}, "shares EXTI line"),              # C3 on pin 4 (line 2), B1 on pin 7 (line 2)
    ({"D4": "15", "B4": "16"}, "fixed to pin 16"),
    ({"C2": "1", "A1": "8"}, None),                              # a legal swap
    ({"C4": "3", "C2": "8"}, "does not offer gpio"),             # supply pin
    ({"A2": "4"}, "shares pin 4"),
])
def test_each_rule_is_found(pf, mcu, change, words):
    m = dict(GOOD, **change)
    found = R.violations(pf, mcu, m)
    if words is None:
        assert found == []
    else:
        assert any(words in msg for _, msg in found), found
