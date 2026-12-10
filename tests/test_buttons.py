"""One press gives one event, and the right one.

On the board, 2026-09-05, pressing the centre of the d-pad on the Tools
tile moved the highlight up instead of opening Tools. The pin map was
right and no pin was stuck: a probe on the hardware showed pin 33 going
low on its own. The fault was in the reader. It walked the pin dictionary
and returned the FIRST pin it found low, and "u" is first, so any moment
where a direction contact was also closed became an up.

Run: python3 tests/test_buttons.py (no hardware needed)
"""
import sys
import threading
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "coresigner"))

LOW, HIGH = 0, 1


class FakeGPIO:
    BOARD = "board"
    IN = "in"
    PUD_UP = "pud_up"
    LOW = LOW

    def __init__(self):
        self.state = {}
        self.reads = 0
        self.release_after = None

    def setmode(self, *a): pass
    def setup(self, *a, **k): pass

    def input(self, pin):
        self.reads += 1
        if self.release_after is not None and self.reads > self.release_after:
            return HIGH
        return self.state.get(pin, HIGH)


fails = []
def ok(m): print("ok  ", m)
def bad(m): fails.append(m); print("FAIL", m)

#: THE CENTRE PRESS IS SELECT. Everywhere, with no screen excepted.
#:
#: Ben, on the board, 2026-09-18, in capitals: "the fucking center
#: fucking button on the dpad is fucking select". He had reached for it
#: to choose a character and left the screen instead, twice, a week
#: apart, because three typing branches wired "p" to FINISH while every
#: menu and action bar wired it beside "a" to CHOOSE.
#:
#: This reads main.py and refuses any branch that handles "p" without
#: also handling "a". It is a source check because the rule is about
#: EVERY screen, and a behavioural test can only ever visit the screens
#: somebody remembered to write one for. Those three branches shipped
#: with a green suite.


def check_centre_is_select():
    src = (ROOT / "coresigner" / "main.py").read_text()
    offenders = []
    # BOTH directions. A branch that handles "p" without "a" gives the
    # centre press its own meaning, which is the bug. A branch that
    # handles "a" without "p" leaves the centre press doing NOTHING,
    # which is the same promise broken the quiet way.
    for n, line in enumerate(src.splitlines(), 1):
        has_p, has_a = '"p"' in line, '"a"' in line
        if has_p == has_a:
            continue
        offenders.append((n, line.strip()[:64]))
    if offenders:
        for n, line in offenders:
            bad(f"main.py:{n} handles A and the centre press differently: "
                f"{line!r}. Centre is select, on every screen")
    else:
        ok("A and the centre press are handled together, everywhere")

def main():
    check_centre_is_select()
    import importlib
    import hal
    sys.modules["RPi"] = types.ModuleType("RPi")
    stub = FakeGPIO()
    sys.modules["RPi.GPIO"] = stub
    sys.modules["RPi"].GPIO = stub
    importlib.reload(hal)
    PINS = hal.DeviceButtons.PINS

    def press(names, release_after=200):
        s = FakeGPIO()
        s.state = {PINS[n]: LOW for n in names}
        s.release_after = release_after
        sys.modules["RPi.GPIO"] = s
        sys.modules["RPi"].GPIO = s
        b = hal.DeviceButtons()
        b._gpio = s
        return b.pressed()

    wanted = {"u": "u", "d": "d", "l": "l", "r": "r", "press": "p",
              "a": "a", "b": "b", "c": "c"}
    wrong = {n: press([n]) for n in wanted if press([n]) != wanted[n]}
    if not wrong:
        ok(f"all {len(wanted)} controls report themselves")
    else:
        bad(f"controls misread: {wrong}")

    # 2. THE BUG. A centre press that also closes a direction is a press.
    for direction in ("u", "d", "l", "r"):
        got = press(["press", direction])
        if got != "p":
            bad(f"centre press with {direction} also closed reported {got!r}")
            break
    else:
        ok("a centre press beats a direction closed by the same movement")

    # 3. The action keys beat a direction too, for the same reason.
    if press(["a", "u"]) == "a" and press(["c", "d"]) == "c":
        ok("A and C beat a direction as well")
    else:
        bad("an action key lost to a direction")

    # 4. Nothing pressed is None, so the polling loops stay responsive.
    if press([]) is None:
        ok("nothing pressed reports None")
    else:
        bad("an idle keypad reported a press")

    # 5. One press is one event: the reader waits for EVERY contact to
    #    open, so a direction still held does not fire again immediately.
    s = FakeGPIO()
    s.state = {PINS["press"]: LOW, PINS["u"]: LOW}
    s.release_after = 6
    sys.modules["RPi.GPIO"] = s
    sys.modules["RPi"].GPIO = s
    b = hal.DeviceButtons()
    b._gpio = s
    first = b.pressed()
    second = b.pressed()
    if first == "p" and second is None:
        ok("one press gives one event, with nothing left over")
    else:
        bad(f"a held direction fired again: {first!r} then {second!r}")

    # 6. A contact that never opens is ignored, not waited on.
    #    The old wait had no bound, so a shorted or jammed button held the
    #    loop for ever and the device looked crashed while every other
    #    control still worked underneath (audit A1, 2026-09-06).
    jam = FakeGPIO()
    jam.state = {PINS["u"]: LOW}      # never released: release_after None
    sys.modules["RPi.GPIO"] = jam
    sys.modules["RPi"].GPIO = jam
    b = hal.DeviceButtons()
    b._gpio = jam
    b.STUCK_AFTER = 0.05

    t0 = time.monotonic()
    first = b.pressed()
    took = time.monotonic() - t0
    if took > 1.0:
        bad(f"a jammed contact held pressed() for {took:.1f}s")
    elif first is not None:
        bad(f"a jammed contact reported {first!r} as a press. It never "
            "opened, so it was never a press.")
    else:
        ok(f"a jammed contact reports nothing, in {took * 1000:.0f}ms, "
           "instead of hanging or firing a phantom press")

    # And it stays quiet rather than firing every time it is polled.
    if b.pressed() is not None:
        bad("a jammed contact kept firing after it was seen to be stuck")
    else:
        ok("a jammed contact is ignored once it is known to be stuck")

    # An INTERMITTENT contact is the common fault, and the first version of
    # this fix fired a phantom press on every close (devil's advocate,
    # 2026-09-06).
    flapper = hal.DeviceButtons()
    flapper._gpio = jam
    flapper.STUCK_AFTER = 0.05
    fired = []
    for _ in range(3):
        jam.state = {PINS["u"]: LOW}
        fired.append(flapper.pressed())
        jam.state = {}
        flapper.pressed()
    if any(f is not None for f in fired):
        bad(f"an intermittent contact fired phantom presses: {fired}")
    else:
        ok("an intermittent contact fires no phantom presses")

    # A healthy button, pressed and RELEASED normally, still works with a
    # contact jammed beside it. Released, because a press that is never
    # released is what "jammed" means.
    jam.state = {PINS["u"]: LOW}
    b.pressed()                       # re-learn the jam
    jam.state = {PINS["u"]: LOW, PINS["a"]: LOW}
    threading.Timer(0.02,
                    lambda: jam.state.__setitem__(PINS["a"], HIGH)).start()
    if b.pressed() != "a":
        bad("a jammed contact blocked a healthy one")
    else:
        ok("other controls keep working with one contact jammed")

    # A deliberate hold shorter than the deadline is still one press. This
    # is the property the deadline could have eaten.
    hold = hal.DeviceButtons()
    hold._gpio = jam
    hold.STUCK_AFTER = 0.30
    jam.state = {PINS["u"]: LOW}      # learn the jam with ONLY u down, or
    hold.pressed()                    # b gets marked stuck along with it
    jam.state = {PINS["u"]: LOW, PINS["b"]: LOW}
    threading.Timer(0.15,
                    lambda: jam.state.__setitem__(PINS["b"], HIGH)).start()
    if hold.pressed() != "b":
        bad("a 150ms hold against a 300ms deadline was not reported")
    else:
        ok("a deliberate hold shorter than the deadline is still one press")

    # A pin that recovers is admitted again.
    jam.state = {}
    b.pressed()
    jam.state = {PINS["u"]: LOW}
    jam.reads = 0
    jam.release_after = 12
    if b.pressed() != "u":
        bad("a recovered contact was not admitted again")
    else:
        ok("a contact that starts working again is admitted again")

    # 7. read() blocks until something is pressed. It had never executed
    #    (audit A5, 2026-09-06): every test drives pressed() directly, so
    #    the loop the DEVICE actually sits in was never entered.
    # Driven by READ COUNT, not by a timer. A first version raced: it
    # cleared the pin 20ms after pressing it while read() polls every 20ms,
    # so about one run in twelve missed the window and spun (devil's
    # advocate on A5, 2026-09-06). Counting reads is deterministic, and it
    # keeps the check in this process rather than a thread that can leak.
    class Waiter(FakeGPIO):
        """High until asked often enough, then C, then high again."""

        def __init__(self):
            super().__init__()
            self.polls = 0

        def input(self, pin):
            self.polls += 1
            if 30 <= self.polls < 40 and pin == PINS["c"]:
                return LOW
            return HIGH

    waiter = Waiter()
    sys.modules["RPi.GPIO"] = waiter
    sys.modules["RPi"].GPIO = waiter
    rb = hal.DeviceButtons()
    rb._gpio = waiter
    rb.STUCK_AFTER = 2.0
    before = waiter.polls
    got = rb.read()
    if got != "c":
        bad(f"read() returned {got!r}, expected 'c'")
    elif waiter.polls - before < 30:
        bad(f"read() returned after {waiter.polls - before} polls without "
            "waiting for anything to be pressed")
    else:
        ok(f"read() waits through {waiter.polls - before} polls, then "
           "returns the press")

    # The pin map against the document a person WIRES THE BOARD from.
    #
    # Every check above reads hal.DeviceButtons.PINS, so all of them pass
    # against any map at all. hw/HARDWARE.md carries the same map as a
    # table, and nothing compared the two: the code could move a pin and
    # the build instructions would go on naming the old one, which costs
    # a builder an afternoon and a multimeter (found reading hal.py,
    # 2026-09-08).
    import re
    doc = (ROOT / "hw" / "HARDWARE.md").read_text()
    NAMES = {"joystick up": "u", "joystick down": "d", "joystick left": "l",
             "joystick right": "r", "joystick press": "press",
             "key1 (top)": "a", "key2 (middle)": "b", "key3 (bottom)": "c"}
    documented = {}
    for label, pin in re.findall(r"^\| *([^|]+?) *\| *(\d+) *\|$",
                                 doc, re.M):
        key = NAMES.get(label.lower())
        if key:
            documented[key] = int(pin)
    if len(documented) != len(NAMES):
        missing = sorted(set(NAMES.values()) - set(documented))
        bad(f"hw/HARDWARE.md no longer gives a pin for {missing}, so this "
            "check cannot compare the two")
    elif documented != hal.DeviceButtons.PINS:
        differ = {k: (hal.DeviceButtons.PINS.get(k), documented.get(k))
                  for k in set(documented) | set(hal.DeviceButtons.PINS)
                  if documented.get(k) != hal.DeviceButtons.PINS.get(k)}
        bad(f"hal.DeviceButtons.PINS and hw/HARDWARE.md disagree about "
            f"(code, doc): {differ}")
    else:
        ok(f"all {len(documented)} pins match hw/HARDWARE.md, which is what "
           "a builder wires from")

    print()
    print("FAILED %d" % len(fails) if fails else "ALL PASS")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
