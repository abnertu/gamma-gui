"""The key codes of the game. They are the DirectInput codes, with extra codes for the mouse."""

UNBOUND = -1

# Up to this code, Linux and DirectInput use the same numbers.
_LAST_SHARED = 88

_FROM_LINUX = {
    96: 156, 97: 157, 98: 181, 99: 183, 100: 184, 102: 199, 103: 200, 104: 201, 105: 203,
    106: 205, 107: 207, 108: 208, 109: 209, 110: 210, 111: 211, 119: 197,
}  # fmt: skip

# The menu of the game refuses Caps Lock and the three main mouse buttons.
_CAPS_LOCK = 58

# GTK button numbers.
_FROM_MOUSE = {8: 340, 9: 341}

_NAMES = {
    UNBOUND: "—", 1: "Esc", 12: "-", 13: "=", 14: "Backspace", 15: "Tab", 26: "[", 27: "]", 28: "Enter",
    29: "Left Ctrl", 39: ";", 40: "'", 41: "`", 42: "Left Shift", 43: "\\", 51: ",", 52: ".", 53: "/",
    54: "Right Shift", 55: "Num *", 56: "Left Alt", 57: "Space", 58: "Caps Lock", 69: "Num Lock",
    70: "Scroll Lock", 71: "Num 7", 72: "Num 8", 73: "Num 9", 74: "Num -", 75: "Num 4", 76: "Num 5",
    77: "Num 6", 78: "Num +", 79: "Num 1", 80: "Num 2", 81: "Num 3", 82: "Num 0", 83: "Num .",
    87: "F11", 88: "F12", 156: "Num Enter", 157: "Right Ctrl", 181: "Num /", 183: "Print Screen",
    184: "Right Alt", 197: "Pause", 199: "Home", 200: "Up", 201: "Page Up", 203: "Left", 205: "Right",
    207: "End", 208: "Down", 209: "Page Down", 210: "Insert", 211: "Delete", 337: "Mouse 1", 338: "Mouse 2",
    339: "Mouse 3", 340: "Mouse 4", 341: "Mouse 5",
    **dict(zip(range(2, 12), "1234567890", strict=True)),
    **dict(zip(range(16, 26), "QWERTYUIOP", strict=True)),
    **dict(zip(range(30, 39), "ASDFGHJKL", strict=True)),
    **dict(zip(range(44, 51), "ZXCVBNM", strict=True)),
    **{code: f"F{code - 58}" for code in range(59, 69)},
}  # fmt: skip


def key_name(code: str | None) -> str:
    """Return the name of a stored key code."""
    try:
        return _NAMES.get(int(code or UNBOUND), str(code))
    except ValueError:
        return str(code)


def key_from_linux(code: int) -> int | None:
    """Return the game code of a Linux input code, or None if the game cannot use the key."""
    if code == _CAPS_LOCK:
        return None

    return code if 1 <= code <= _LAST_SHARED else _FROM_LINUX.get(code)


def key_from_button(button: int) -> int | None:
    """Return the game code of a mouse button, or None."""
    return _FROM_MOUSE.get(button)
