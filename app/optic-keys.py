#!/usr/bin/python3 -I
"""optic-keys: copy the CardputerZero's keypad onto a virtual keyboard while Optic Retro runs.

The stock image puts the keypad (tca8418, on i2c) on udev seat "seat1" so the desktop behind the
launcher doesn't type with it. cage only reads seat0, so without this copy the app gets no keys.
The copy is named "optic-keys"; optic-pad already skips that name, so game keys don't double.
Reads without grabbing (the launcher keeps reading the real keypad) and ends with its parent.
"""
import fcntl, glob, os, select, struct, sys

EV_KEY, EV_SYN, EV_MSC, EV_REP = 1, 0, 4, 0x14
KEY_MAX = 0x2ff
EVIOCGBIT_KEY = lambda n: 0x80004521 | (n << 16)   # _IOC(_IOC_READ, 'E', 0x20 + EV_KEY, n)
EVIOCGNAME = lambda n: 0x80004506 | (n << 16)
UI_SET_EVBIT, UI_SET_KEYBIT, UI_DEV_CREATE, UI_DEV_DESTROY = 0x40045564, 0x40045565, 0x5501, 0x5502
EV_SIZE = struct.calcsize("llHHi")


def seat_of(dev):
    try:
        with open(f"/run/udev/data/c{os.major(os.stat(dev).st_rdev)}:{os.minor(os.stat(dev).st_rdev)}") as f:
            for line in f:
                if line.startswith("E:ID_SEAT="):
                    return line.strip().split("=", 1)[1]
    except OSError:
        pass
    return "seat0"


def keypads():
    """Keyboards udev keeps off seat0 (the CardputerZero's own keypad)."""
    out = []
    for dev in sorted(glob.glob("/dev/input/event*")):
        if seat_of(dev) == "seat0":
            continue
        try:
            fd = os.open(dev, os.O_RDONLY | os.O_NONBLOCK)
        except OSError:
            continue
        bits = bytearray(KEY_MAX // 8 + 1)
        try:
            fcntl.ioctl(fd, EVIOCGBIT_KEY(len(bits)), bits)
        except OSError:
            os.close(fd)
            continue
        has = lambda k: bits[k // 8] >> (k % 8) & 1
        if has(1) and (has(30) or has(28)):        # Esc and A or Enter: a keyboard
            out.append((fd, [k for k in range(KEY_MAX + 1) if has(k)]))
        else:
            os.close(fd)
    return out


def main():
    pads = keypads()
    if not pads:
        return 0
    ui = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
    fcntl.ioctl(ui, UI_SET_EVBIT, EV_KEY)
    fcntl.ioctl(ui, UI_SET_EVBIT, EV_REP)
    for k in sorted({k for _, keys in pads for k in keys}):
        fcntl.ioctl(ui, UI_SET_KEYBIT, k)
    # struct uinput_user_dev: name[80], id (bustype vendor product version), ff_effects_max, abs arrays
    os.write(ui, b"optic-keys".ljust(80, b"\0") + struct.pack("HHHHi", 0x19, 0x4f50, 0x4b59, 1, 0) + b"\0" * (4 * 64 * 4))
    fcntl.ioctl(ui, UI_DEV_CREATE)
    parent = os.getppid()
    fds = [fd for fd, _ in pads]
    try:
        while os.getppid() == parent:
            ready, _, _ = select.select(fds, [], [], 1.0)
            for fd in ready:
                try:
                    data = os.read(fd, EV_SIZE * 64)
                except OSError:
                    return 0
                out = bytearray()
                for i in range(0, len(data) - EV_SIZE + 1, EV_SIZE):
                    _, _, t, c, v = struct.unpack("llHHi", data[i:i + EV_SIZE])
                    if t in (EV_KEY, EV_SYN):
                        out += struct.pack("llHHi", 0, 0, t, c, v)
                if out:
                    os.write(ui, bytes(out))
    finally:
        fcntl.ioctl(ui, UI_DEV_DESTROY)
    return 0


if __name__ == "__main__":
    sys.exit(main())
