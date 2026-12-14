"""Which pin may carry which signal: the MCU's pin file (what each pin can do) against the board's intent (what each
signal needs). Used by the escape planner to build its choices and by the pin_access check to verify a pin map.

The pin file (`pcbweave/mcu/<part>.json`) gives, per pad number: `port` (a general I/O pin), `adc` (an ADC input
channel), `timer` (some timer channel), `exti` (the interrupt line it would use), `role` (supply, reset: not an I/O
pin), `drive` (a limit on its output drive) and `also` (a fixed extra function: crystal, debug, bootloader UART); and
`fdcan_pairs` ([rx, tx] pads that form one CAN controller's pins).

The board's intent (`board.toml [mcu.REF]`, docs/CONTRACTS.md section 5) lists each signal with its `function`,
optional `also` functions, an optional `pin` (fixed), its FDCAN `pair`, and the `avoid_pins`.

Rules, each one checked by `violations()`:
- a fixed signal sits on its pin;
- adc: the pin has an ADC channel; timer: a timer channel; exti and gpio: the pin is an I/O pin;
- fdcan_rx / fdcan_tx: the two nets of a pair sit on the rx and tx pads of one FDCAN pair, in that order;
- exti (as function or in `also`): no two such signals share an EXTI line number;
- functions that only one pin offers (crystal, reset, debug, UART) are always fixed in the intent;
- no signal on an avoided pin; no two signals on one pin; no signal on a supply or reset pin unless fixed there;
- a pin whose pin-file entry carries a `drive` limit is not offered to a chosen signal: the pin file's own note keeps
  those pins (backup-domain pins, weak and slow) for spare inputs. A board that wants one fixes it by hand;
- every net the board has on an I/O pin of the part is a signal of the intent (`pcbweave.snapshot.unlisted()`): a net the intent
  forgets would otherwise lose its pin without a word.
"""
from __future__ import annotations


# functions a pin file names only in free text (`also`, `role`): the intent must fix them to a pin
FIXED_ONLY = ("uart_tx", "uart_rx", "swdio", "swclk", "hse_in", "hse_out", "reset")
ANY_IO = ("gpio", "exti")                 # functions any I/O pin offers
PAIR_FUNCTIONS = ("fdcan_rx", "fdcan_tx")
PAIR_SIDE = {"fdcan_rx": 0, "fdcan_tx": 1}   # index in a pin file's fdcan_pairs entry [rx, tx]


def functions(signal):
    """Every function a signal needs: its function and its `also` list."""
    return [signal["function"]] + list(signal.get("also", []))


def offers(pin_entry, function):
    """Does a pin (its pin-file entry) offer this function on its own? (FDCAN pairs are judged as pairs.)"""
    if "port" not in pin_entry:
        return False
    if function in ANY_IO or function in PAIR_FUNCTIONS:
        return True
    if function == "adc":
        return "adc" in pin_entry
    if function == "timer":
        return bool(pin_entry.get("timer"))
    return False


def pair_pins(pin_file, function):
    """The pads of every FDCAN pair that serve this side (rx or tx), as strings."""
    side = PAIR_SIDE[function]
    return {str(p[side]) for p in pin_file["fdcan_pairs"]}


def allowed_pins(pin_file, mcu, signal):
    """The pad numbers (strings) a signal may take, judged pin by pin (the pair and EXTI-line rules couple signals
    and are the planner's constraints). A fixed signal may take only its pin."""
    if "pin" in signal:
        return [signal["pin"]]
    if signal["function"] in FIXED_ONLY:
        raise ValueError("signal %s: function %s must be fixed to a pin in the intent" % (signal["net"],
                                                                                       signal["function"]))
    avoid = {a["pin"] for a in mcu.get("avoid_pins", [])}
    out = []
    for number, entry in pin_file["pins"].items():
        if number in avoid or "drive" in entry:
            continue
        if all(offers(entry, f) for f in functions(signal)):
            if signal["function"] in PAIR_FUNCTIONS and number not in pair_pins(pin_file, signal["function"]):
                continue
            out.append(number)
    return sorted(out, key=int)


def exti_line(pin_file, pin):
    return pin_file["pins"][pin].get("exti")


def violations(pin_file, mcu, assignment):
    """Every broken rule of a pin map: assignment {net: pin}. Returns a list of (net, message)."""
    out = []
    signals = {s["net"]: s for s in mcu["signals"]}
    avoid = {a["pin"] for a in mcu.get("avoid_pins", [])}
    for net in signals:
        if net not in assignment:
            out.append((net, "has no pin"))
    on_pin = {}
    for net, pin in assignment.items():
        if net not in signals:
            out.append((net, "is not a signal of the intent"))
            continue
        s = signals[net]
        entry = pin_file["pins"].get(pin)
        if entry is None:
            out.append((net, "pin %s is not in the pin file" % pin))
            continue
        if pin in on_pin:
            out.append((net, "shares pin %s with %s" % (pin, on_pin[pin])))
        on_pin[pin] = net
        if "pin" in s:
            if pin != s["pin"]:
                out.append((net, "is fixed to pin %s but sits on %s" % (s["pin"], pin)))
            continue
        if pin in avoid:
            out.append((net, "sits on avoided pin %s" % pin))
        if "drive" in entry:
            out.append((net, "sits on pin %s, kept for spare inputs (%s)" % (pin, entry["drive"])))
        for f in functions(s):
            if f in FIXED_ONLY:
                out.append((net, "function %s is not fixed to a pin" % f))
            elif not offers(entry, f):
                out.append((net, "pin %s does not offer %s" % (pin, f)))
    # FDCAN pairs: rx and tx of one pair, in order
    for net, s in signals.items():
        if s["function"] == "fdcan_rx" and net in assignment:
            mate = s.get("pair")
            if mate is None or mate not in assignment:
                out.append((net, "its FDCAN pair partner has no pin"))
                continue
            pair = [assignment[net], assignment[mate]]
            if pair not in [[str(a), str(b)] for a, b in pin_file["fdcan_pairs"]]:
                out.append((net, "pins %s/%s with %s are not one FDCAN pair [rx, tx]" % (pair[0], pair[1], mate)))
    # one EXTI line per interrupt signal
    lines = {}
    for net, s in signals.items():
        if "exti" in functions(s) and net in assignment and assignment[net] in pin_file["pins"]:
            line = exti_line(pin_file, assignment[net])
            if line in lines:
                out.append((net, "shares EXTI line %s with %s" % (line, lines[line])))
            lines[line] = net
    return out
