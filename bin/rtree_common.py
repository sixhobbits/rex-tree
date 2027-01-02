"""What rtree and rtree-map share."""
import os
import re
import unicodedata

SLOTS = "erdf"
STATE = os.path.join(
    os.environ.get("REX_TREE_STATE_DIR") or os.path.expanduser("~/.local/state/rex-tree"),
    "tree.json",
)
REPORT = os.path.join(os.path.dirname(STATE), "cleanup.md")  # from the last clean-up
RESET, BOLD, DIM, REVERSE = "\x1b[0m", "\x1b[1m", "\x1b[2m", "\x1b[7m"
# How each state a program reports is colored. Others are dim.
STATE_COLORS = {"working": "\x1b[34m", "running": "\x1b[34m", "waiting": "\x1b[33m",
                "blocked": "\x1b[33m", "needs_input": "\x1b[33m", "done": "\x1b[32m", "error": "\x1b[31m"}


def width(text):
    return sum(0 if unicodedata.combining(c) or c in "\u200d\ufe0f"
               else 2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


def fit(text, columns):
    """Text cut to at most this many columns, with an ellipsis if cut."""
    if width(text) <= columns:
        return text
    out, used = "", 0
    for c in text:
        used += width(c)
        if used > columns - 1:
            break
        out += c
    return out + "…" if columns > 0 else ""


def pad(text, columns):
    text = fit(text, columns)
    return text + " " * (columns - width(text))


def clean(text):
    """One line, without the spinner that programs put before their title."""
    text = "".join(c if c.isprintable() else " " for c in text or "")
    return re.sub(r"^[\s✳✻✽✶✢·*\u2800-\u28ff]+", "", text).strip()


def report():
    """What the last clean-up said, or None."""
    try:
        with open(REPORT) as f:
            return f.read()
    except FileNotFoundError:
        return None
