"""Pin rules written again for the tests, from the pin file and the intent alone, without pcbweave.escape.rules: a
test that used the planner's own rule code would only check that the code agrees with itself."""


def assert_pin_rules(pin_file, mcu, assignments):
    """Assert every pin rule on a pin map's assignments (a list of {net, pin, ...}) and return how many checks ran."""
    pins = pin_file["pins"]
    signals = {s["net"]: s for s in mcu["signals"]}
    on = {a["net"]: a["pin"] for a in assignments}
    checks = 0
    assert sorted(on) == sorted(signals), "every signal has exactly one pin"
    assert len(set(on.values())) == len(on), "no pin carries two signals"
    avoid = {a["pin"] for a in mcu.get("avoid_pins", [])}
    for net, pin in on.items():
        s = signals[net]
        entry = pins[pin]
        if "pin" in s:
            assert pin == s["pin"], "%s is fixed to %s" % (net, s["pin"])
            checks += 1
            continue
        assert pin not in avoid, "%s on avoided pin %s" % (net, pin)
        assert "drive" not in entry, "%s on limited-drive pin %s" % (net, pin)
        assert "port" in entry, "%s on non-I/O pin %s" % (net, pin)
        needs = [s["function"]] + list(s.get("also", []))
        if "adc" in needs:
            assert entry.get("adc"), "%s needs an ADC channel, pin %s has none" % (net, pin)
        if "timer" in needs:
            assert entry.get("timer") is True, "%s needs a timer channel, pin %s has none" % (net, pin)
        checks += 4
    for net, s in signals.items():
        if s["function"] == "fdcan_rx":
            pair = [int(on[net]), int(on[s["pair"]])]
            assert pair in pin_file["fdcan_pairs"], "%s/%s on %s: not one FDCAN pair [rx, tx]" % (net, s["pair"], pair)
            checks += 1
    lines = [pins[on[n]]["exti"] for n, s in signals.items() if "exti" in [s["function"]] + list(s.get("also", []))]
    assert len(set(lines)) == len(lines), "two interrupt signals share an EXTI line: %s" % lines
    return checks + 1
