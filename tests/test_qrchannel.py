"""QR channel roundtrip tests, no camera needed.
Run: python3 tests/test_qrchannel.py"""

import os
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "coresigner"))
import qrchannel
import base64

failures = []

# 1. Small PSBT -> single static frame
small = base64.b64encode(b"psbt\xff" + os.urandom(200)).decode()
frames = qrchannel.psbt_to_frames(small)
a = qrchannel.FrameAssembler()
done = a.feed(frames[0]) if len(frames) == 1 else None
print(f"ok   small psbt: {len(frames)} frame(s)")
if len(frames) == 1:
    assert done and a.psbt_b64 == small, "single-frame roundtrip mismatch"
    print("ok   static QR roundtrip exact")

# 2. Large PSBT -> multi-frame, delivered in order
big = base64.b64encode(b"psbt\xff" + os.urandom(20000)).decode()
frames = qrchannel.psbt_to_frames(big)
assert len(frames) > 10
a = qrchannel.FrameAssembler()
for f in frames:
    if a.feed(f):
        break
assert a.psbt_b64 == big, "multi-frame roundtrip mismatch"
print(f"ok   animated roundtrip exact ({len(frames)} frames)")

# 3. Lossy camera simulation: a live fountain stream where the camera
#    misses 40% of frames at random. Mixed parts beyond the first cycle
#    recover the gaps (fountain coding's whole job). This mirrors the real
#    device: the coordinator's QR loops forever; the camera catches what it
#    catches.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "hw" / "vendor"))
from ur2.ur import UR
from ur2.ur_encoder import UREncoder
from ur2.cbor_lite import CBOREncoder
enc = CBOREncoder()
enc.encodeBytes(base64.b64decode(big))
stream = UREncoder(UR("crypto-psbt", enc.get_bytes()),
                   max_fragment_len=qrchannel.MAX_FRAGMENT_LEN)
a = qrchannel.FrameAssembler()
rng = random.Random(42)
shown = caught = 0
while shown < 5000:
    part = stream.next_part()
    shown += 1
    if rng.random() < 0.4:
        continue  # camera missed this frame
    caught += 1
    if a.feed(part):
        break
assert a.psbt_b64 == big, "lossy roundtrip mismatch"
print(f"ok   lossy stream roundtrip exact (caught {caught} of {shown} shown frames)")

# 4. Hostile input rejected
for bad, why in [("ur:crypto-seed/aaaa", "wrong type"),
                 ("x" * 4000, "oversized"),
                 ("ur:crypto-psbt/<script>", "bad charset")]:
    try:
        qrchannel.FrameAssembler().feed(bad)
        failures.append(f"accepted {why}")
        print(f"FAIL hostile input accepted: {why}")
    except qrchannel.QrChannelError:
        print(f"ok   hostile input rejected: {why}")

# 5. Frames render as images
imgs = qrchannel.frames_to_images(frames[:3])
assert len(imgs) == 3 and imgs[0].size[0] > 50
print(f"ok   frames render to PIL images ({imgs[0].size[0]}px)")

# 6. Boundary + validation-return mutation targets.
#    MAX_FRAGMENT_LEN feeds the encoder's fragment size: a fixed payload
#    yields a fixed frame count, so an off-by-one on the constant changes it.
frozen = base64.b64encode(bytes((i * 13 + 7) & 0xFF for i in range(1500))).decode()
nframes = len(qrchannel.psbt_to_frames(frozen))
pure = int(qrchannel.psbt_to_frames(frozen)[0].split("/")[1].split("-")[1])
# Two constants are pinned here, not one. `pure` catches MAX_FRAGMENT_LEN
# drifting; the total catches FOUNTAIN_REDUNDANCY drifting, which is what
# ticket 09 relies on to survive an unreadable frame.
assert pure == 16, f"pure cycle changed: {pure} (MAX_FRAGMENT_LEN off?)"
assert nframes == 16 * qrchannel.FOUNTAIN_REDUNDANCY, \
    f"frame count changed: {nframes} (FOUNTAIN_REDUNDANCY off?)"
print(f"ok   frozen cycle == 16 at MAX_FRAGMENT_LEN={qrchannel.MAX_FRAGMENT_LEN}, "
      f"{nframes} frames at redundancy {qrchannel.FOUNTAIN_REDUNDANCY}")

# feed() must return True on completion, and again on every later call.
one = base64.b64encode(b"psbt\xff" + os.urandom(40)).decode()
fr = qrchannel.psbt_to_frames(one)
asm = qrchannel.FrameAssembler()
assert asm.feed(fr[0]) is True, "feed must return True on completion"
assert asm.feed(fr[0]) is True, "feed must return True after already complete"
print("ok   feed() returns True on and after completion")

# MAX_FRAME_CHARS is the hostile-QR guard. A frame one char over the cap
# must be refused SPECIFICALLY for size, even with a valid prefix/charset.
over = "ur:crypto-psbt/" + "a" * (qrchannel.MAX_FRAME_CHARS + 1 - len("ur:crypto-psbt/"))
try:
    qrchannel.FrameAssembler().feed(over)
    failures.append("oversized frame accepted")
    print("FAIL oversized frame accepted")
except qrchannel.QrChannelError as exc:
    if "too large" in str(exc):
        print("ok   frame at MAX_FRAME_CHARS+1 refused for size")
    else:
        failures.append(f"oversized frame wrong error: {exc}")
        print(f"FAIL oversized frame wrong error: {exc}")

# 7. Rejection REASON is pinned per cause, not just the exception type.
#    Each branch of feed() must raise its own exact message, so a change
#    to any one message string is caught.
reason_cases = [
    ("ur:crypto-psbt/" + "a" * (3001 - len("ur:crypto-psbt/")),
     "QR frame too large, refusing"),          # size branch, fixed 3001 len
    ("ur:crypto-seed/aaaa", "not a crypto-psbt UR frame"),   # prefix branch
    ("ur:crypto-psbt/<script>", "frame contains invalid characters"),  # charset
]
for frame, want in reason_cases:
    try:
        qrchannel.FrameAssembler().feed(frame)
        failures.append(f"reason case accepted: {want}")
        print(f"FAIL reason case accepted: {want}")
    except qrchannel.QrChannelError as exc:
        if str(exc) == want:
            print(f"ok   exact rejection message: {want}")
        else:
            failures.append(f"wrong message: got {exc!r} want {want!r}")
            print(f"FAIL wrong message: got {exc!r} want {want!r}")

# 8. A frame of length exactly MAX_FRAME_CHARS+1 = 3001 (hardcoded, not
#    derived from the constant) must be refused for size. This pins the
#    cap value itself: raising the cap by one lets this frame through.
sized = "ur:crypto-psbt/" + "a" * (3001 - len("ur:crypto-psbt/"))
assert len(sized) == 3001
try:
    qrchannel.FrameAssembler().feed(sized)
    failures.append("3001-char frame not refused (MAX_FRAME_CHARS raised?)")
    print("FAIL 3001-char frame not refused")
except qrchannel.QrChannelError as exc:
    assert "too large" in str(exc), f"3001-char frame wrong reason: {exc}"
    print("ok   3001-char frame refused for size (MAX_FRAME_CHARS==3000)")

# 9. frames_to_images defaults (box_size=4, border=2) pin the render scale.
#    Rendering with the defaults must equal an explicit box_size=4/border=2
#    render; a changed default shifts the pixel size and breaks this.
_bframe = qrchannel.psbt_to_frames(
    base64.b64encode(bytes(range(256)) * 2).decode(), max_fragment_len=400)[0]
_def = qrchannel.frames_to_images([_bframe])[0].size
_exp = qrchannel.frames_to_images([_bframe], box_size=4, border=2)[0].size
assert _def == _exp, f"default render scale changed: {_def} != {_exp}"
print(f"ok   frames_to_images defaults pin box_size=4/border=2 ({_def[0]}px)")

# --- the two things a user does that had never executed ----------------
# Audit A5, 2026-09-06: PsbtScan's skip and restart paths had never run.
# Both are ordinary user actions. A stray QR wanders into view mid-scan,
# and a user points the camera at a different transaction because they
# changed their mind. Ticket 05 wrote the rules for both and nothing
# checked them.

_a = qrchannel.psbt_to_frames(
    base64.b64encode(b"psbt\xff" + b"\x00" * 400).decode(),
    max_fragment_len=40)
_b = qrchannel.psbt_to_frames(
    base64.b64encode(b"psbt\xff" + b"\x11" * 400).decode(),
    max_fragment_len=40)

_events = []
_scan = qrchannel.PsbtScan(on_event=lambda kind, _d: _events.append(kind))
# SEVERAL frames of the first transaction, so progress has somewhere to
# fall from. Feeding one and comparing was worthless: both sequences are
# the same length, so one frame of each gives the same percentage and the
# comparison was true by coincidence. A mutation that deleted the reset
# survived it (devil's advocate on A5, 2026-09-06).
for _f in _a[:4]:
    _scan.feed(_f)
_progress_before = _scan.progress
_scan.feed("ur:crypto-psbt/a-stray-code-that-is-not-a-frame-$$$")
if _scan.skipped != 1:
    failures.append(f"a stray code was not counted as skipped: "
                    f"{_scan.skipped}")
    print(f"FAIL stray code not counted, skipped={_scan.skipped}")
elif "skipped" not in _events:
    failures.append("a stray code was skipped silently, with no event")
    print("FAIL stray code reported nothing to the screen")
else:
    print("ok   a stray code mid-scan is counted and reported, not fatal")

_scan.feed(_b[0])                       # a DIFFERENT transaction
if _progress_before <= 0:
    failures.append("the first transaction never made progress, so the "
                    "restart check has nothing to measure")
    print("FAIL no progress on the first transaction; check is vacuous")
elif "restart" not in _events:
    failures.append("a second transaction did not restart the scan")
    print("FAIL pointing the camera at another transaction did not restart")
elif _scan.progress >= _progress_before:
    failures.append(f"progress carried over a restart: "
                    f"{_progress_before} -> {_scan.progress}")
    print(f"FAIL progress {_progress_before:.2f} survived the restart "
          f"({_scan.progress:.2f})")
else:
    print(f"ok   a different transaction restarts the scan: progress falls "
          f"{_progress_before:.0%} -> {_scan.progress:.0%}, so two PSBTs "
          "cannot be mixed")

# And the assembled result must be the SECOND transaction, not a splice.
for _f in _b[1:]:
    if _scan.feed(_f):
        break
if _scan.psbt_b64 is None:
    failures.append("the restarted scan never completed the new transaction")
    print("FAIL the restarted scan did not finish")
elif _scan.psbt_b64 != base64.b64encode(b"psbt\xff" + b"\x11" * 400).decode():
    failures.append("the restarted scan assembled the wrong bytes")
    print("FAIL the restarted scan spliced two transactions together")
else:
    print("ok   the restarted scan assembles the SECOND transaction whole")

# The same rule for a SINGLE-part UR arriving mid-scan. A single-part UR
# carries no sequence, so frame_identity returns None for it, and the
# restart test used to require an identity to compare. That meant a
# one-frame PSBT wandering into view mid-scan COMPLETED the scan with the
# other transaction and reported nothing (found reading qrchannel.py,
# 2026-09-08). The review screen still showed the substituted
# transaction's own outputs, so nothing could be signed unseen, but the
# user aimed at one transaction and was handed another with no notice.
_one = qrchannel.psbt_to_frames(
    base64.b64encode(b"psbt\xff" + b"\x22" * 20).decode())
if len(_one) != 1:
    failures.append(f"the single-part fixture is {len(_one)} frames, so it "
                    "cannot test the single-part path")
    print(f"FAIL fixture is not single-part ({len(_one)} frames)")
else:
    _ev2 = []
    _s2 = qrchannel.PsbtScan(on_event=lambda kind, _d: _ev2.append(kind))
    for _f in _a[:4]:
        _s2.feed(_f)
    _done = _s2.feed(_one[0])
    if not _done:
        failures.append("a single-part UR mid-scan did not complete")
        print("FAIL the single-part UR was not assembled")
    elif "restart" not in _ev2:
        failures.append("a single-part UR replaced the transaction being "
                        "scanned and said nothing")
        print("FAIL a single-part UR substituted the transaction in silence")
    elif _s2.psbt_b64 != base64.b64encode(b"psbt\xff" + b"\x22" * 20).decode():
        failures.append("the single-part UR assembled the wrong bytes")
        print("FAIL the single-part UR spliced two transactions")
    else:
        print("ok   a single-part UR mid-scan announces the restart before "
              "handing over a different transaction")

# ...and a scan that only ever sees ONE single-part UR must not announce a
# restart, or the notice means nothing.
_ev3 = []
_s3 = qrchannel.PsbtScan(on_event=lambda kind, _d: _ev3.append(kind))
_s3.feed(_one[0])
if "restart" in _ev3:
    failures.append("a plain single-part scan announced a restart, so the "
                    "notice fires on the ordinary case too")
    print("FAIL a plain single-part scan claimed the transaction changed")
else:
    print("ok   a plain single-part scan announces no restart")


if failures:
    sys.exit(1)
print("\nQR CHANNEL PASS: static, animated, lossy-camera and hostile-input cases")
