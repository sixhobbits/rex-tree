#!/usr/bin/env python3
"""End-to-end test of rex-tree against a throwaway Rex server.

Runs its own server, socket and state directory, so the real one is untouched.
The parts, "tree", "map", "move", "start", "install", "clean" and "fold", run at the same time.
Name one to run only that.
"""
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = tempfile.mkdtemp(prefix="rt", dir="/tmp")
SOCK = f"unix://{ROOT}/s"
ENV = {k: v for k, v in os.environ.items() if not k.startswith("REX_")}
ENV["REX_TREE_STATE_DIR"] = f"{ROOT}/tree"
ENV["REX_SERVER"] = SOCK  # panes inherit it, or their rex commands would reach the real server
PROMOTE = "shift+alt"
KEYS = {"e": ("key_e", 101), "r": ("key_r", 114), "d": ("key_d", 100), "f": ("key_f", 102),
        "v": ("key_v", 118), "s": ("key_s", 115)}


ASK_BACKGROUND = """import os, re, select, sys, termios, tty
fd = os.open("/dev/tty", os.O_RDWR)
old = termios.tcgetattr(fd)
tty.setraw(fd)
os.write(fd, b"\\x1b]11;?\\x1b\\\\")
got = b""
while select.select([fd], [], [], 1)[0] and not got.endswith((b"\\x07", b"\\x1b\\\\")):
    got += os.read(fd, 100)
termios.tcsetattr(fd, termios.TCSANOW, old)
m = re.search(rb"rgb:(..)..?/(..)..?/(..)", got)
with open(sys.argv[1] + ".tmp", "w") as f:
    f.write("#" + b"".join(m.groups()).decode() if m else repr(got))
os.rename(sys.argv[1] + ".tmp", sys.argv[1])
"""


def rex(*args, check=True, env=ENV):
    r = subprocess.run(["rex", "-S", SOCK, *args], capture_output=True, text=True, env=env)
    if check and r.returncode:
        raise SystemExit(f"rex {args}: {r.stderr or r.stdout}")
    return r.stdout


def start(own_config=True):
    with open(f"{ROOT}/init.lua", "w") as f:
        f.write('require("rex-tree")\n')
    if not os.path.lexists(f"{ROOT}/rex-tree.lua"):
        os.symlink(f"{HERE}/rex-tree.lua", f"{ROOT}/rex-tree.lua")
    log = open(f"{ROOT}/log", "a")
    p = subprocess.Popen(["rex", "server", "run", "--listen", SOCK, "--state-dir", f"{ROOT}/state",
                          *(["--config", f"{ROOT}/init.lua"] if own_config else [])], env=ENV, stdout=log, stderr=log)
    for _ in range(50):
        if subprocess.run(["rex", "-S", SOCK, "--autostart=false", "ls"], capture_output=True, env=ENV).returncode == 0:
            return p
        time.sleep(0.1)
    raise SystemExit("server did not start")


def state():
    with open(f"{ROOT}/tree/tree.json") as f:
        return json.load(f)


def view():
    return json.loads(rex("api", "call", "-s", state()["session_id"], "session.view"))


def blocks():
    out = rex("api", "call", "-s", state()["session_id"], "session.list_blocks")
    return {b["block_id"]: b for b in json.loads(out)["blocks"] if b["block_id"] != state().get("banner")}


def press(name, mods="alt", handled=True):
    key, code = KEYS[name]
    session = state()["session_id"]
    lua = f"""
      local s = "{session}"
      rex.call("session.attach", {{ session_id = s }})
      local r, err = rex.call("client.key", {{ session_id = s, key = {{ key = "{key}", mods = "{mods}",
        consumed_mods = "", text = "", unshifted_codepoint = {code}, composing = false, action = "press" }} }})
      if err then error(err, 0) end
      return r"""
    out = json.loads(rex("do", "-s", session, "-e", lua, "--json"))
    assert out["handled"] == handled, f"{name}: handled is {out['handled']}"


def label(path):
    return blocks()[block(path)].get("label", "")


def stage():
    """Block rectangles in the active window, and the focused block."""
    v = view()
    w = next(w for w in v["windows"] if w["window_id"] == v["active_window_id"])
    rects = {}

    def walk(n):
        if n.get("block_id"):
            rects[n["block_id"]] = n["rect"]
        for side in ("before", "after"):
            if n.get(side):
                walk(n[side])
        if n.get("split"):
            walk(n["split"])
    for layer in w["layers"]:
        walk(layer["layout"])
    # A parent on the stage, and only that, has the label above it.
    label_rect = rects.pop(state().get("banner"), None)
    parent = rects.get(block(state()["current"]))
    if state()["current"] == state()["group"] and parent:
        check_quietly("label above the parent", label_rect and label_rect[1] < parent[1]
                      and label_rect[0] == parent[0], (label_rect, parent))
    else:
        check_quietly("no label", label_rect is None, label_rect)
    return rects, w["focused_block_id"], w["label"], len(v["windows"])


def block(path):
    return state()["nodes"][path]["block"]


def check(what, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + what, "" if ok else detail)
    if not ok:
        raise SystemExit(1)


def check_quietly(what, ok, detail):
    if not ok:
        check(what, ok, detail)


def solo(path, what):
    rects, focus, label, windows = stage()
    check(what, set(rects) == {block(path)} and focus == block(path) and windows == 1
          and state()["current"] == path, (rects, focus, label, windows, state()))


def overview(group, focused, key, what):
    press(key)
    rects, focus, _, windows = stage()
    check(what, len(rects) == 5 and windows == 1 and state()["current"] == group
          and block(group) in rects and focus == block(focused), (rects, focus, state()))


def main():
    # A second session, as in real use: Rex only guesses the session if there is one.
    rex("new", "Other")
    rex("do", "tree_open", check=False)
    solo("/", "opens on the root alone")
    root = block("/")
    rex("block", "call", "-b", root, "write", json.dumps({"data": "cd /usr/local && MARK=root\r"}))
    time.sleep(1.5)

    press("d")
    solo("/d", "alt+d creates /d")
    press("f")
    solo("/f", "alt+f from a child switches to its sibling")
    press("d")
    press("d")
    solo("/d", "a letter pressed twice stays put")
    check("switching never nests", set(state()["nodes"]) == {"/", "/d", "/f"}, state())
    check("the title says where you are and what the keys reach",
          label("/d").startswith("Command › D local") and "S Command" in label("/d") and "F local" in label("/d"),
          label("/d"))
    press("s")
    solo("/", "alt+s goes to the parent")
    press("s")
    solo("/", "and stays at the root")

    press("v")
    rects, focus, _, windows = stage()
    check("alt+v shows five panes in one window", len(rects) == 5 and windows == 1, rects)
    check("typing still goes to the parent", focus == root)
    empties = {s: b for b, s in state()["empty"].items()}
    pos = {**{s: rects[block("/" + s)] for s in "df"}, **{s: rects[b] for s, b in empties.items()}}
    check("the grid matches the keys", pos["e"][0] == pos["d"][0] < pos["r"][0] == pos["f"][0]
          and pos["e"][1] == pos["r"][1] < pos["d"][1] == pos["f"][1], pos)
    overview("/", "/d", "d", "a letter moves to that square")
    overview("/", "/f", "f", "and to the next")
    overview("/", "/r", "r", "and fills an empty square")
    rects = stage()[0]
    check("in the right place", rects[block("/r")] == pos["r"], (rects[block("/r")], pos["r"]))
    overview("/", "/", "s", "alt+s goes back to the parent's pane")

    # Promote /d, with something running in it.
    was = block("/d")
    rex("do", "-s", state()["session_id"], "tree_name", "--args", '{"path": "/d", "name": "Docs"}')
    press("d")
    press("s", PROMOTE)
    time.sleep(1)
    check("promoting moves the running terminal to a child", block("/d/e") == was and block("/d") != was, state())
    check("its name goes with it", state()["nodes"]["/d/e"].get("name") == "Docs"
          and "name" not in state()["nodes"]["/d"], state())
    rects, focus, *_ = stage()
    check("and shows the new group, still focused on it",
          len(rects) == 5 and {block("/d"), was} <= set(rects) and focus == was and state()["current"] == "/d")
    overview("/d", "/d/r", "r", "letters now switch inside the new group")
    count = len(blocks())
    press("s")
    press("s", PROMOTE)
    check("promoting a parent does nothing", len(blocks()) == count and "already" in label("/d"), label("/d"))
    overview("/", "/", "s", "alt+s from a parent goes up a group")
    overview("/", "/d", "d", "a letter goes to that pane, even if it is a parent")
    overview("/", "/f", "f", "and the letters still mean the panes on screen")
    overview("/", "/d", "d", "going back to it")
    overview("/", "/d", "d", "and pressing its letter again changes nothing")
    overview("/d", "/d", "v", "alt+v on it opens its group")

    press("v")
    solo("/d", "alt+v again shows one terminal")
    check("empty squares are cleaned up", set(blocks()) == {n["block"] for n in state()["nodes"].values()})
    press("e")
    solo("/d/e", "letters work the same one at a time")
    press("r")
    solo("/d/r", "between siblings")
    press("s")
    press("s")
    solo("/", "and alt+s goes up level by level")
    press("d")
    press("f")
    solo("/f", "one at a time, letters also stay in the group")
    press("d")
    check("the title says how to open a parent", "⌥V opens its 2" in label("/d"), label("/d"))
    overview("/d", "/d", "v", "and alt+v opens it")
    press("s")
    press("v")
    solo("/", "back to one at a time")
    rex("block", "call", "-b", block("/d/r"), "write", json.dumps({"data": "exit\r"}))
    time.sleep(1)
    press("d")
    press("s")
    check("a closed child leaves its slot", "/d/r" not in state()["nodes"], state())

    rex("split", "-s", state()["session_id"], "-b", root)
    press("d")
    press("s")
    solo("/", "a split made by hand is taken off the stage")
    check("and becomes the first free child", "/e" in state()["nodes"], state())

    # The agent's side, as seen from /d.
    env = {**ENV, "REX_SERVER": SOCK, "REX_BLOCK": block("/d")}

    def rtree(*args):
        return subprocess.run([f"{HERE}/bin/rtree", *args], capture_output=True, text=True, env=env)
    out = json.loads(rtree("ls", "--json").stdout)
    check("rtree sees its own subtree only", [n["path"] for n in out] == [".", "e"], out)
    for path in ("/", "/e", "..", "../e"):
        check(f"rtree refuses {path}", rtree("read", path).returncode != 0)
    r = rtree("new", "e/f", "worker")
    check("rtree new creates a node without moving the user",
          r.returncode == 0 and state()["current"] == "/" and "/d/e/f" in state()["nodes"], r.stderr)
    time.sleep(1.5)
    r = rtree("name", "e/f", "renamed")
    check("rtree name works", state()["nodes"]["/d/e/f"].get("name") == "renamed", r.stderr)
    rtree("send", "e/f", "echo $((40+2))x; pwd")
    time.sleep(1)
    r = rtree("read", "e/f")
    check("rtree send and read work", "42x" in r.stdout, r.stdout + r.stderr)

    rex("block", "call", "-b", block("/d"), "write", json.dumps({"data": "pwd\r"}))
    time.sleep(1)
    check("a child starts in its parent's directory", "/usr/local" in rex("capture", "-b", block("/d")),
          rex("capture", "-b", block("/d")))

    colors(rtree)
    rex("do", "-s", state()["session_id"], "tree_name", "--args", '{"path": "/", "name": "Hi"}')
    time.sleep(1)
    shown = rex("capture", "-b", state()["banner"])
    check("the label shows the parent's name", "█▄▄▄█" in shown, shown)
    print(shown)

    time.sleep(1)
    rex("do", "-s", state()["session_id"], "tree_new", "--args", '{"path": "/r/e"}')
    rex("do", "-s", state()["session_id"], "tree_new", "--args", '{"path": "/r/e/e", "name": "Kept"}')
    rex("do", "-s", state()["session_id"], "tree_new", "--args", '{"path": "/r/r"}')
    time.sleep(1.5)
    rex("do", "-s", state()["session_id"], "tree_tidy", "--args", '{"confirmed": true}')
    left = state()["nodes"]
    check("tidy closes unused nodes", "/r/r" not in left and "/f" not in left, left)
    check("and keeps named and used ones", {"/", "/d", "/d/e", "/d/e/f", "/r/e", "/r/e/e"} <= set(left), left)

    before = {p: n["block"] for p, n in state()["nodes"].items()}
    return before


def open_map(**args):
    rex("do", "-s", state()["session_id"], "tree_map", "--args", json.dumps(args))
    return state()["map"]


def wait_for(what, ready):
    for _ in range(50):
        if ready():
            return
        time.sleep(0.1)
    check(what, False, state())


def map_shows(box, text):
    wait_for(f"the map shows {text!r}", lambda: text in rex("capture", "-b", box, check=False))


def all_blocks():
    out = rex("api", "call", "-s", state()["session_id"], "session.list_blocks")
    return {b["block_id"] for b in json.loads(out)["blocks"]}


def tree_map():
    rex("new", "Other")
    rex("do", "tree_open", check=False)
    for path, name in (("/", "Hi"), ("/d", ""), ("/d/e", "Docs"), ("/d/e/f", "renamed"),
                       ("/r", ""), ("/r/e", ""), ("/r/e/e", "Kept"), ("/f", ""), ("/f/d", ""), ("/f/d/d", "")):
        action = "tree_name" if path == "/" else "tree_new"
        rex("do", "-s", state()["session_id"], action, "--args", json.dumps({"path": path, **({"name": name} if name else {})}))
    rex("do", "-s", state()["session_id"], "tree_go", "--args", '{"path": "/r/e/e"}')
    nodes = set(state()["nodes"])
    box = open_map()
    map_shows(box, "Kept")
    shown = rex("capture", "-b", box)
    check("the map shows the whole tree", all(w in shown for w in ("Hi", "renamed", "Kept", "●")), shown)
    map_shows(box, "+ 2 more unused below")
    rex("send", "-b", box, "--", "sssfdd")
    map_shows(box, "S S S F D D")
    check("unused shells fold into one row, and unfold on the way in",
          "more unused" not in rex("capture", "-b", box), rex("capture", "-b", box))
    rex("send", "-b", box, "--", "\x7f" * 6)
    # The same map in a short pane, then a tall one again.
    size = json.loads(rex("block", "call", "-b", box, "size"))
    rex("send", "-b", box, "--", "s")
    rex("block", "call", "-b", box, "resize", json.dumps({"columns": size["columns"], "rows": 9}))
    map_shows(box, "below")
    check("a shorter pane folds branches", "Hi" in rex("capture", "-b", box), rex("capture", "-b", box))
    rex("block", "call", "-b", box, "resize", json.dumps({"columns": size["columns"], "rows": size["rows"]}))
    map_shows(box, "renamed")
    rex("send", "-b", box, "--", "\x7f")
    # Up three levels and down three in another branch, in one chain.
    rex("send", "-b", box, "--", "sss")
    map_shows(box, "S S S")
    rex("send", "-b", box, "--", "def")
    map_shows(box, "S S S D E F")
    check("a chain of letters moves only the cursor", state()["current"] != "/d/e/f")
    rex("send", "-b", box, "--", "e")
    map_shows(box, "Nothing at E below renamed")
    rex("send-key", "-b", box, "enter")
    wait_for("return jumps", lambda: "map" not in state())
    rects, focus, *_ = stage()
    check("return jumps to the cursor and closes the map",
          focus == block("/d/e/f") and box not in all_blocks(), (focus, state()))
    check("and the map never becomes a node", set(state()["nodes"]) == nodes, state())

    box = open_map(search=True)
    map_shows(box, "Search:")
    rex("send", "-b", box, "--", "kpt")
    map_shows(box, "1 found")
    rex("send-key", "-b", box, "enter")
    wait_for("search jumps", lambda: "map" not in state())
    check("search finds a node by a few letters of its name", stage()[1] == block("/r/e/e"), state())

    box = open_map()
    map_shows(box, "Kept")
    rex("send-key", "-b", box, "escape")
    wait_for("escape closes the map", lambda: box not in all_blocks())
    check("escape leaves everything as it was", stage()[1] == block("/r/e/e"), stage())

    box = open_map()
    map_shows(box, "Kept")
    rex("do", "-s", state()["session_id"], "tree_new", "--args", '{"path": "/r/e/r", "name": "Meanwhile"}')
    check("a node created behind the map doesn't disturb it",
          box in all_blocks() and box not in {n["block"] for n in state()["nodes"].values()}, state())
    map_shows(box, "Meanwhile")
    press("s", handled=False)
    check("the tree's keys go to the map while it is open", state().get("map") == box, state())
    rex("do", "-s", state()["session_id"], "tree_map", "--args", "{}")
    check("opening it again closes it", box not in all_blocks(), state())


def move():
    rex("new", "Other")
    rex("do", "tree_open", check=False)
    session = state()["session_id"]
    do = lambda action, **args: rex("do", "-s", session, action, "--args", json.dumps(args))
    for path, name in (("/d", "Area"), ("/d/e", "Docs"), ("/d/e/f", "Deep"), ("/d/e/f/r", "Deeper"),
                       ("/d/e/f/r/d", "Deepest"), ("/d/r", "Api"), ("/f", "Else")):
        do("tree_new", path=path, name=name)
    do("tree_color", path="/d/e", color="#3c82f0")
    do("tree_color", path="/d/e/f/r", color="#e03c3c")
    do("tree_go", path="/f", view=False)
    time.sleep(1.5)
    pids = lambda: {b: json.loads(rex("block", "call", "-b", b, "process"))["child"]["pid"]
                    for b in (n["block"] for n in state()["nodes"].values())}
    started = pids()

    def rtree(at, *args):
        return subprocess.run([f"{HERE}/bin/rtree", *args], capture_output=True, text=True,
                              env={**ENV, "REX_BLOCK": at})
    area = block("/d")

    def moves(source, target, at=area):
        """Move, and check that the nodes are the same ones at the expected paths."""
        me = next(p for p, n in state()["nodes"].items() if n["block"] == at).rstrip("/")
        old, new, was = f"{me}/{source}", f"{me}/{target}", state()["nodes"]
        r = rtree(at, "move", source, target)
        want = {new + p[len(old):] if (p + "/").startswith(old + "/") else p: n for p, n in was.items()}
        check(f"rtree move {source} {target} changes only paths",
              r.returncode == 0 and state()["nodes"] == want, (r.stderr, state(), want))

    # Refusals leave the state file as it was.
    with open(f"{ROOT}/tree/tree.json") as f:
        saved = f.read()
    for source, target, why, words in (
            ("d", "f", "a source that doesn't exist", "no node"),
            (".", "f", "the caller's own node", "your own node"),
            ("e", "r", "a target that is taken", "already exists"),
            ("e", "e", "a node onto itself", "already exists"),
            ("e", ".", "a move onto the caller", "already exists"),
            ("e", "f/d", "a target with no parent", "no node"),
            ("e", "e/d", "a target inside the source", "inside"),
            ("e", "e/f/r/e", "a target deep inside the source", "inside"),
            ("/f", "f", "a source outside the caller's scope", "not a path"),
            ("e", "../e", "a target outside the caller's scope", "not a path")):
        r = rtree(area, "move", source, target)
        with open(f"{ROOT}/tree/tree.json") as f:
            check(f"rtree move refuses {why}", r.returncode and words in r.stderr and f.read() == saved, r.stderr)
    r = subprocess.run(["rex", "-S", SOCK, "do", "-s", session, "tree_move", "--args",
                        '{"from": "/", "to": "/e"}'], capture_output=True, text=True, env=ENV)
    check("and the top of the tree never moves", r.returncode and block("/") and "/e" not in state()["nodes"], r)

    # A deep subtree, off the screen.
    deep = block("/d/e/f/r/d")
    with open(f"{ROOT}/bg.py", "w") as f:
        f.write(ASK_BACKGROUND)
    plain, blue, red = background("/f"), background("/d/e/f"), background("/d/e/f/r/d")
    check("the colors differ to start with", len({plain, blue, red}) == 3, (plain, blue, red))
    before = stage()
    moves("e/f", "r/d")
    check("the whole subtree moved", block("/d/r/d/r/d") == deep and "/d/e/f" not in state()["nodes"], state())
    check("the user's view is the same", stage() == before, (before, stage()))
    check("inherited colors follow the new parent, and own ones stay",
          background("/d/r/d") == plain and background("/d/r/d/r/d") == red)
    out = json.loads(rtree(block("/d/r/d"), "ls", "--json").stdout)
    check("rtree in a moved terminal finds its node", [n["path"] for n in out] == [".", "r", "r/d"], out)
    rtree(block("/d/r/d"), "send", "r/d", "echo $((40+2))x")
    time.sleep(1)
    check("and reaches what is below it", "42x" in rtree(block("/d/r/d"), "read", "r/d").stdout)

    # One terminal on the screen, which moves itself, then with its parent.
    do("tree_go", path="/d/r/d/r/d")
    before = stage()
    moves("r/d/r/d", "f")
    after = stage()
    check("a moved terminal stays on screen with the focus", after[:2] == before[:2] and after[3] == 1, after)
    check("its titles are corrected", after[2] == "Command › Area › Deepest" and "S Area" in label("/d/f")
          and "E Docs" in label("/d/f"), (after[2], label("/d/f")))
    check("and its group is the new one", (state()["current"], state()["group"]) == ("/d/f", "/d"), state())
    root = block("/")
    moves("d", "r", at=root)
    check("moving the group around it keeps it on screen", stage()[:2] == before[:2]
          and (state()["current"], state()["group"]) == ("/r/f", "/r"), state())
    press("e")
    solo("/r/e", "the keys work in the moved group")

    # A group on the screen.
    do("tree_go", path="/r", view=True)
    before = stage()
    moves("r", "d", at=root)
    after = stage()
    check("moving the group on screen changes no pane", after[:2] == before[:2] and state()["group"] == "/d", after)
    squares = lambda: {s: b for b, s in state()["empty"].items()}
    where = {s: before[0][b] for s, b in {**squares(), **{s: block(f"/d/{s}") for s in "erf"}}.items()}
    press("e")
    gone = block("/d/r")
    moves("d/r", "f/e", at=root)
    rects, focus, _, windows = stage()
    check("a group that loses a child shows an empty square there", len(rects) == 5 and windows == 1
          and gone not in rects and rects.get(squares().get("r")) == where["r"], (rects, where))
    check("  with the focus where it was", focus == block("/d/e"), focus)
    moves("f/e", "d/d", at=root)
    rects, focus, *_ = stage()
    check("a group that gains a child shows it in its square", len(rects) == 5
          and rects.get(gone) == where["d"] and focus == block("/d/e"), (rects, where))
    check("  with its name and what is inside", label("/d/d") == "⌥D  Api  (1 inside)", label("/d/d"))
    moves("d/d", "d/r", at=root)
    rects, focus, *_ = stage()
    check("a child that changes slots changes squares", rects.get(gone) == where["r"]
          and squares().get("d") and focus == block("/d/e"), (rects, where))

    here = block("/d/e")
    moves("d/e", "f/r", at=root)
    rects, focus, *_ = stage()
    check("the screen follows a child that the user is in", focus == here and len(rects) == 5
          and block("/f") in rects and state()["current"] == state()["group"] == "/f", (rects, state()))
    overview("/f", "/f", "s", "and the keys work there")
    moves("f/r", "d/e", at=root)
    rects, focus, *_ = stage()
    check("a group that loses its last child stays on screen", focus == block("/f") and len(rects) == 5
          and len(squares()) == 4 and here not in rects, (rects, state()))

    # With the map open over the group that changes.
    box = open_map()
    map_shows(box, "Docs")
    moves("d/e", "f/d", at=root)
    check("the map stays open, with the focus", state()["map"] == box and stage()[1] == box, state())
    rex("do", "-s", session, "tree_map", "--args", "{}")
    check("no square is left behind", all_blocks() == {n["block"] for n in state()["nodes"].values()}
          | set(state()["empty"]) | {state()["banner"]}, state())

    nodes = state()["nodes"]
    rex("config", "reload")
    do("tree_go", path="/d/r/d/r")
    check("the tree is the same after a reload", state()["nodes"] == nodes and
          [n["path"] for n in json.loads(rtree(block("/d/r/d"), "ls", "--json").stdout)] == [".", "r"], state())
    check("no terminal was restarted or closed", pids() == started, (pids(), started))


def load(name):
    """One of the programs in bin, in this process."""
    sys.dont_write_bytecode = True
    sys.path.insert(0, f"{HERE}/bin")
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_"), f"{HERE}/bin/{name}")
    program = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(program)
    return program


def big_map(at="/e/e/e/e"):
    """The map program, in this process, on an invented tree of 105 panes in 6 levels."""
    program = load("rtree-map")
    paths = ["/"] + [f"/{a}" for a in "erdf"] + [f"/{a}/{b}" for a in "erdf" for b in "erdf"]
    paths += [f"/{a}/{b}/{c}" for a in "erdf" for b in "erd" for c in "erd"]
    paths += [f"/{a}/{b}/e/{d}" for a in "erdf" for b in "erd" for d in "er"]
    paths += [f"/{a}/{b}/e/e/{d}" for a in "erdf" for b in "er" for d in "erd"]
    state = {"/d/d/e/r": "working", "/d/d/r": "blocked", "/d/d/d": "done"}
    info = {"at": at, "nodes": [{"path": p, "name": "n" + p.replace("/", ""), "named": True, "program": "x",
                                 "title": "", "state": state.get(p), "cwd": "/x"} for p in paths]}
    program.subprocess = type("Fake", (), {
        "run": staticmethod(lambda *a, **k: subprocess.CompletedProcess(a, 0, json.dumps(info), ""))})
    program.open = lambda *a, **k: io.StringIO('{"session_id": "x"}')
    return program, program.Map(program.Tree(), False)


def drawn(view, height, columns=100):
    """The names on the rows that the map draws, and the whole text."""
    out, sys.stdout = sys.stdout, io.StringIO()
    try:
        view.draw(os.terminal_size((columns, height + 4)))
        text = re.sub(r"\x1b\[[?0-9;]*[a-zA-Z]", "", sys.stdout.getvalue()).replace("\r", "")
    finally:
        sys.stdout = out
    rows = text.split("\n")[2:2 + height]
    return [m[1] for m in (re.search(r"\b(n[erdf]*)\b", r) for r in rows) if m], text


def fold():
    schedules()
    program, view = big_map()
    everything = len(view.tree.nodes)
    name = lambda p: "n" + p.replace("/", "")
    top = lambda levels: {name(p) for p in view.tree.nodes if len(name(p)) <= levels}
    check("a tree that fits is not folded", len(drawn(view, everything)[0]) == everything
          and "below" not in drawn(view, everything)[1])
    for height in (104, 80, 60, 45, 30):
        names, text = drawn(view, height)
        check(f"at {height} rows it folds to fit, and shows the top 3 levels",
              len(names) <= height and top(3) <= set(names) and view.top == 0, text)
        check("  with no more folded than needed", all(
            len(names) + len(view.tree.below(p)) > height for p in view.tree.folds(view.cursor, height)), text)
    names, text = drawn(view, 104)
    check("the deepest branch folds first", set(map(name, view.tree.nodes)) - set(names)
          == {"nfreee", "nfreer", "nfreed"}, text)
    names, text = drawn(view, 20)
    check("at 20 rows it shows the top 2 levels and the cursor", len(names) <= 20 and view.top == 0
          and top(2) | {name(view.cursor)} <= set(names), text)
    row = next(r for r in drawn(view, 30)[1].split("\n") if re.search(r"\bndd\b", r))
    check("a folded row counts what it hides", "+ 5 below, 1 working, 1 blocked" in row, row)

    for height in (60, 30, 20):
        program, view = big_map()
        drawn(view, height)
        for key in "ssss" + "dde":
            view.key(key)
            names, text = drawn(view, height)
            check_quietly(f"{key} keeps the cursor on screen", name(view.cursor) in names, text)
        check(f"at {height} rows a chain of letters opens a folded branch",
              view.cursor == "/d/d/e" and {"ndde", "nddee", "ndder", "nddr"} <= set(names), text)
        check("  and the current pane, or the row that hides it, is marked", text.count("●") == 1, text)
        view.key("\x7f")
        check("  and backspace goes back", view.cursor == "/d/d")

    program, view = big_map(at="/")
    order = sorted(view.tree.nodes, key=lambda p: [program.SLOTS.index(s) for s in p.split("/") if s])
    seen = [view.cursor]
    for _ in order[1:]:
        names, text = drawn(view, 25)
        view.key("down")
        seen.append(view.cursor)
        check_quietly("down keeps the cursor on screen", name(view.cursor) in drawn(view, 25)[0], text)
    check("the down arrow opens each branch it reaches, so it visits every pane", seen == order, seen)

    program, view = big_map()
    names, text = drawn(view, 4)
    check("when even the top does not fit, it scrolls to the cursor", len(names) == 4
          and view.top > 0 and name(view.cursor) in names, text)
    drawn(view, 25)
    for key in "/nfreed":
        view.key(key)
    check("search finds a folded pane", view.tree.search(view.query)[0] == "/f/r/e/e/d", view.query)
    names, text = drawn(view, 25)
    view.key("\t")
    names, text = drawn(view, 25)
    check("and tab shows it in the map", view.cursor == "/f/r/e/e/d" and "nfreed" in names, text)


def background(path):
    """Ask the terminal itself for its background, as a program in it would."""
    out = f"{ROOT}/bg"
    if os.path.exists(out):
        os.remove(out)
    rex("send", "-b", block(path), "--", f"python3 {ROOT}/bg.py {out}")
    rex("send-key", "-b", block(path), "enter")
    for _ in range(50):
        if os.path.exists(out):
            return open(out).read()
        time.sleep(0.1)
    return "no answer"


def colors(rtree):
    with open(f"{ROOT}/bg.py", "w") as f:
        f.write(ASK_BACKGROUND)
    plain = background("/")
    r = rtree("color", "e", "blue")
    blue = background("/d/e")
    check("rtree color tints a node", r.returncode == 0 and blue != plain and blue.startswith("#"),
          (r.stderr, plain, blue))
    check("and what is below it", background("/d/e/f") == blue)
    check("but not what is above", background("/d") == plain)
    rtree("new", "e/r")
    time.sleep(1)
    check("a new node inherits the color", background("/d/e/r") == blue)
    rtree("color", "e/r", "red")
    check("a node can have its own color", background("/d/e/r") not in (blue, plain))
    rtree("color", "e/r", "off")
    check("off goes back to the inherited one", background("/d/e/r") == blue)
    check("bad colors are refused", rtree("color", "e", "blurple").returncode != 0)
    rtree("color", "e", "off")
    check("off at the top removes it", background("/d/e/f") == plain, (background("/d/e/f"), plain))


def restart(server, before):
    rex("server", "stop", check=False)
    server.wait(20)
    server = start()
    alive = blocks()
    lost = [p for p, b in before.items() if b not in alive]
    check("every node survives a server restart", not lost, lost)
    press("d")
    solo("/d", "navigation works after a restart")
    press("s")
    wait_for("the label runs again", lambda: "█▄▄▄█" in rex("capture", "-b", state()["banner"]))
    check("and so does the label", True)
    press("d")

    rex("block", "call", "-b", block("/d"), "write", json.dumps({"data": "exit\r"}))
    time.sleep(1.5)
    sessions = json.loads(rex("ls", "--json"))["sessions"]
    check("closing the only pane on screen keeps the tree", len(sessions) == 2, sessions)
    press("s")
    solo("/", "and alt+s still works")
    check("a closed node with children keeps its place", "/d" in state()["nodes"])
    press("d")
    solo("/d", "and gets a new terminal on the next visit")
    return server


def start_agents():
    """rtree start, with a stand-in for claude that writes down how it was run."""
    home, work = f"{ROOT}/home", f"{ROOT}/a folder"
    for folder in (f"{ROOT}/bin", f"{home}/.claude/projects/x", work):
        os.makedirs(folder)
    with open(f"{ROOT}/bin/claude", "w") as f:
        f.write(f"#!{sys.executable}\nimport json, os, sys\n"
                f"with open('{ROOT}/ran.tmp', 'w') as f: json.dump([os.getcwd(), sys.argv[1:]], f)\n"
                f"os.rename('{ROOT}/ran.tmp', '{ROOT}/ran')\n")
    os.chmod(f"{ROOT}/bin/claude", 0o755)
    rex("new", "Other")
    rex("do", "tree_open", check=False)
    # This process plays the parent's claude, so its ID is above rtree's.
    env = {**ENV, "HOME": home, "REX_BLOCK": block("/"), "CLAUDE_PID": str(os.getpid()),
           "CLAUDE_CODE_SESSION_ID": "parent"}

    def prompt(mode, at="2999-01-01T00:00:00.000Z"):
        return {"type": "user", "timestamp": at, "permissionMode": mode}

    def change(mode):
        return {"type": "permission-mode", "permissionMode": mode}

    def rtree(records, *args, **extra):
        with open(f"{home}/.claude/projects/x/parent.jsonl", "w") as f:
            f.writelines(json.dumps(r, separators=(",", ":")) + "\n" for r in records)
        if os.path.exists(f"{ROOT}/ran"):
            os.remove(f"{ROOT}/ran")
        return subprocess.run([f"{HERE}/bin/rtree", "start", *args], capture_output=True, text=True,
                              env={**env, **extra})

    def ran():
        wait_for("claude runs", lambda: os.path.exists(f"{ROOT}/ran"))
        with open(f"{ROOT}/ran") as f:
            return json.load(f)

    old = "2001-01-01T00:00:00.000Z"
    hard = "It's \"quoted\" $(touch no) `x` \\ ; and\na second line " + "long " * 300
    for path, records, mode, what in (
            ("e", [prompt("auto")], "auto", "auto"),
            ("e/e", [prompt("bypassPermissions")], "bypassPermissions", "bypass"),
            ("e/r", [prompt("default")], "manual", "manual, which transcripts call default"),
            ("e/d", [prompt("bypassPermissions"), change("auto")], "auto", "a mode changed since the last prompt"),
            ("e/f", [prompt("bypassPermissions", old), change("bypassPermissions"), prompt("auto")], "auto",
             "a resumed session that used to have more")):
        r = rtree(records, path, "My job", work, hard)
        check_quietly("rtree start works", r.returncode == 0, r.stderr)
        where, argv = ran()
        check(f"the child gets its parent's mode: {what}", argv == [f"--permission-mode={mode}", "--name=My job", hard]
              and os.path.realpath(work) == where, (where, argv))
    check("the node has the name", state()["nodes"]["/e/e"]["name"] == "My job", state())
    rtree([prompt("plan")], "r", "Fork", work, "go on", "--model", "opus", "--fork", "abc")
    check("a model and a session to fork are passed on", ran()[1] == [
        "--permission-mode=plan", "--name=Fork", "--model=opus", "--resume=abc", "--fork-session", "go on"], ran())

    nodes = state()["nodes"]
    for what, records, args, extra in (
            ("from a shell with no Claude above it", [prompt("auto")], (), {"CLAUDE_PID": "", "CLAUDE_CODE_SESSION_ID": ""}),
            ("when the variables are left over from another session", [prompt("bypassPermissions")], (), {"CLAUDE_PID": "99999999"}),
            ("when no mode is recorded", [], (), {}),
            ("when the only record is from before a resume",
             [prompt("bypassPermissions", old), change("bypassPermissions")], (), {}),
            ("a permission option", [prompt("auto")], ("--permission-mode", "bypassPermissions"), {}),
            ("the option to skip permissions", [prompt("auto")], ("--dangerously-skip-permissions",), {})):
        r = rtree(records, "d", "No", work, "go", *args, **extra)
        check(f"rtree start refuses {what}", r.returncode and state()["nodes"] == nodes, (r, state()))
    r = rtree([prompt("auto")], "d", "No", work, "--", "--dangerously-skip-permissions")
    check("and a prompt that is an option", r.returncode and "dash" in r.stderr and state()["nodes"] == nodes, r)
    r = rtree([prompt("auto")], "e", "No", work, "go")
    check("and a node that exists", r.returncode and "already exists" in r.stderr and state()["nodes"] == nodes, r)
    r = rtree([prompt("auto")], "d", "No", f"{work}/none", "go")
    check("and a folder that doesn't", r.returncode and "no folder" in r.stderr and state()["nodes"] == nodes, r)


# Reports a state to the terminal, as agents do, and stays.
BUSY = """import sys, time
sys.stdout.write("\\x1b]7501;state=%s:app=test\\x1b\\\\" % sys.argv[1])
sys.stdout.flush()
time.sleep(600)
"""


def clean_up():
    """The commands and the schedule of a clean-up, with a stand-in for claude."""
    os.makedirs(f"{ROOT}/bin")
    with open(f"{ROOT}/busy.py", "w") as f:
        f.write(BUSY)
    # It tries what a clean-up may and may not do, then waits to be let go.
    with open(f"{ROOT}/bin/claude", "w") as f:
        f.write(f"""#!{sys.executable}
import json, os, subprocess, sys, time
run = lambda *a: subprocess.run(["rtree", *a], capture_output=True, text=True)
tries = {{a[0]: run(*a).returncode for a in (["ls"], ["send", "e", "x"], ["new", "e/f"], ["start", "e/f", "x", "/", "x"])}}
with open("{ROOT}/ran.tmp", "w") as f:
    json.dump({{"argv": sys.argv[1:], "prompt": sys.stdin.read(), "tries": tries, "ls": run("ls").stdout}}, f)
os.rename("{ROOT}/ran.tmp", "{ROOT}/ran")
while not os.path.exists("{ROOT}/go"):
    time.sleep(0.1)
print(json.dumps({{"result": "Changed: nothing"}}))
""")
    os.chmod(f"{ROOT}/bin/claude", 0o755)
    rex("new", "Other")
    rex("do", "tree_open", check=False)
    session = state()["session_id"]
    do = lambda action, **args: json.loads(rex("do", "-s", session, action, "--json", "--args", json.dumps(args)) or "{}")

    def rtree(*args, at="/"):
        return subprocess.run([f"{HERE}/bin/rtree", *args], capture_output=True, text=True,
                              env={**ENV, "REX_BLOCK": block(at)})

    def busy(path, what):
        rex("send", "-b", block(path), "--", f"python3 {ROOT}/busy.py {what}")
        rex("send-key", "-b", block(path), "enter")
        wait_for(f"{path} is {what}", lambda: what in rtree("ls").stdout)

    # /e and /e/d are unused, and hide /e/d/r. /r has a subject's work in it. /d is unused, over two.
    for path, name in (("/e", ""), ("/e/d", ""), ("/e/d/r", "Lessons"), ("/e/d/f", ""), ("/r", "Shop"), ("/r/e", "Photos"),
                       ("/r/r", "Prices"), ("/d", ""), ("/d/e", "One"), ("/d/r", "Two"), ("/f", ""), ("/f/e", "")):
        do("tree_new", path=path, **({"name": name} if name else {}))
    time.sleep(1.5)
    rex("send", "-b", block("/f/e"), "--", "half a comm")  # typed, but not sent
    busy("/r/r", "blocked")
    out = rtree("check").stdout
    check("rtree check finds unused nodes", "rtree tidy closes:\n  e/d/f\n" in out, out)
    check("  and unused parents of one child, deepest first", "rtree move --idle e/d/r e/d\n  rtree move --idle e/d e\n" in out, out)
    check("  and parents with no agent, name or description", "only a shell, so no agent:\n  . (Command)\n  d (~)\n  r (Shop)\n" in out
          and "no name:\n  . (Command)\n  d (~)\n" in out and out.count("r (Shop)") == 2, out)
    check("  and named ones where nothing was typed", "closes them:\n  d/e (One)\n  d/r (Two)\n  e/d/r (Lessons)\n  r/e (Photos)\n" in out, out)
    check("  and who waits for the user", "Waiting for the user:\n  r/r (Prices)" in out, out)

    used = {p: n["block"] for p, n in state()["nodes"].items()}
    r = rtree("tidy", at="/r")
    check("rtree tidy only looks below the caller", "nothing" in r.stdout and {p: n["block"] for p, n in state()["nodes"].items()} == used, r)
    r = rtree("tidy")
    check("rtree tidy closes unused terminals, and no others", r.stdout == "closed e/d/f\n"
          and set(used) - set(state()["nodes"]) == {"/e/d/f"}, (r, state()))

    do("tree_new", path="/f/r", name="Brief")
    do("tree_new", path="/f/d")
    time.sleep(1)
    rex("block", "call", "-b", block("/f/d"), "write", json.dumps({"data": "exit\r"}))
    wait_for("a closed terminal leaves the list", lambda: "f/d" not in rtree("ls").stdout)
    check("  though its slot is still in the state", "/f/d" in state()["nodes"])
    r = rtree("tidy", at="/f")
    check("tidy forgets closed terminals, even with nothing to close", "nothing" in r.stdout and "/f/d" not in state()["nodes"]
          and "/f/r" in state()["nodes"], (r, state()))
    r = rtree("tidy", "--named", at="/f")
    check("and with --named closes blank ones that have a name, but not one with text", r.stdout == "closed r\n"
          and "/f/e" in state()["nodes"], (r, state()))

    busy("/e/d/r", "working")
    lessons, before = block("/e/d/r"), state()["nodes"]
    r = rtree("move", "--idle", "e/d/r", "e/d")
    check("move --idle leaves a working agent", r.returncode and "working" in r.stderr and state()["nodes"] == before, r)
    r = rtree("move", "r/e", "r")
    check("a used parent doesn't give up its place", r.returncode and "already exists" in r.stderr, r)
    r = rtree("move", "d/e", "d")
    check("nor one of two children", r.returncode and "already exists" in r.stderr, r)
    rex("send-key", "-b", lessons, "ctrl+c")
    wait_for("the agent stops", lambda: "working" not in rtree("ls").stdout)
    gone = {block("/e"), block("/e/d")}
    for args in (("e/d/r", "e/d"), ("e/d", "e")):
        r = rtree("move", "--idle", *args)
        check_quietly("the move works", r.returncode == 0, r)
    check("an only child takes the place of its unused parents", block("/e") == lessons and "/e/d" not in state()["nodes"]
          and state()["nodes"]["/e"]["name"] == "Lessons" and not gone & all_blocks(), state())

    # The shop's own terminal holds work on one subject.
    do("tree_color", path="/r", color="#3c82f0")
    r = rtree("about", "r", "Products,  photos and prices")
    check("rtree about describes a node", state()["nodes"]["/r"]["about"] == "Products, photos and prices", r)
    shop = block("/r")
    busy("/r", "working")
    before = state()["nodes"]
    for args in (("--alone", "--idle", "r", "r/d"), ("--alone", "r", "e/d"), ("--alone", "r", "r/e")):
        r = rtree("move", *args)
        check("move refuses " + " ".join(args), r.returncode and state()["nodes"] == before, r)
    r = rtree("move", "--alone", "r", "r/d")
    nodes = state()["nodes"]
    check("move --alone moves only that terminal, and the area keeps its name", r.returncode == 0 and block("/r/d") == shop
          and block("/r") in all_blocks() - {shop} and nodes["/r"]["name"] == "Shop" and "about" in nodes["/r"]
          and "name" not in nodes["/r/d"] and block("/r/e") == before["/r/e"]["block"], (r, state()))
    do("tree_go", path="/r/d", view=True)
    do("tree_go", path="/r", view=True)
    here = block("/r")
    r = rtree("move", "--alone", "r", "r/f")
    rects, focus, *_ = stage()
    check("on screen, the user stays in the terminal that moves", r.returncode == 0 and focus == here == block("/r/f")
          and len(rects) == 5 and block("/r") in rects, (r, rects, state()))

    # The label. Its children come from the tree, with no agent involved.
    shown = lambda: rex("capture", "-b", state()["banner"])
    listed = (r"\n Products, photos and prices\s*\n E Photos.*\n R Prices .* blocked\s*\n D .* working\s*\n F ")
    wait_for("the label lists the children", lambda: re.search(listed, shown()))
    check("the label describes the parent and lists each child with its state", True)
    # Without a window, panes here keep their size, so only what the label asks for can be checked.
    check("it asks for room for them", load("rtree").banner_rows(state()) == 11)
    rex("send-key", "-b", block("/r/r"), "ctrl+c")
    wait_for("it changes when a child does", lambda: "blocked" not in shown())
    check("the title has the description", label("/r").endswith("Products, photos and prices"), label("/r"))

    # A blank parent can get an agent, but one where something was typed can't.
    for path, ok in (("/d", True), ("/f/e", False)):
        r = subprocess.run(["rex", "-S", SOCK, "do", "-s", session, "tree_new", "--json", "--args",
                            json.dumps({"path": path, "name": "Used", "reuse": True})], capture_output=True, text=True, env=ENV)
        check(f"starting an agent in {'a blank' if ok else 'a used'} terminal {'works' if ok else 'is refused'}",
              (r.returncode == 0 and json.loads(r.stdout)["block_id"] == block(path)) == ok, r)

    # A clean-up from the map, for the node under the cursor.
    box = open_map()
    map_shows(box, "C clean up")
    rex("send", "-b", box, "--", "ssec")
    map_shows(box, "T Lessons and below")
    rex("send", "-b", box, "--", "t")
    map_shows(box, "Cleaning up in the background")
    wait_for("the agent runs", lambda: os.path.exists(f"{ROOT}/ran"))
    with open(f"{ROOT}/ran") as f:
        ran = json.load(f)
    check("it gets the instructions, and only the harmless commands", "# Cleaning up the tree" in ran["prompt"]
          and "--permission-mode=manual" in ran["argv"] and not re.search("rtree (send|new|start|transcript)", " ".join(ran["argv"])), ran)
    check("it sees the node it was started for", ran["ls"].startswith(".  Lessons"), ran["ls"])
    check("rtree refuses it the others", ran["tries"]["ls"] == 0 and all(ran["tries"][c] for c in ("send", "new", "start")), ran["tries"])
    rex("send", "-b", box, "--", "ca")
    map_shows(box, "still running")
    check("a second one is refused, and a scheduled one is skipped", do("tree_cleanup", scheduled=True) == {"started": False})
    open(f"{ROOT}/go", "w").close()
    map_shows(box, "The clean-up is done")
    rex("send", "-b", box, "--", "cl")
    map_shows(box, "Changed: nothing")
    check("the map shows the report", ": Lessons" in rex("capture", "-b", box), rex("capture", "-b", box))
    check("its terminal is gone", all_blocks() == {n["block"] for n in state()["nodes"].values()}
          | set(state()["empty"]) | {state()["banner"], box}, state())
    rex("send-key", "-b", box, "escape")
    map_shows(box, "E R D F down")

    # The schedule.
    os.remove(f"{ROOT}/ran")
    check("there is no schedule unless it is set", "cleanup" not in state() and do("tree_cleanup", scheduled=True) == {"started": False})
    at = time.strftime("%H:%M", time.localtime(time.time() + 70))  # at least 10 seconds from now
    with open(f"{ROOT}/init.lua", "w") as f:
        f.write(f'rex_tree = {{ cleanup = "{at}" }}\nrequire("rex-tree")\n')
    rex("config", "reload")
    do("tree_go", path="/r")
    check("a schedule is kept for the label, which is the clock", state()["cleanup"] == at, state())
    for _ in range(80):
        if os.path.exists(f"{ROOT}/ran"):
            break
        time.sleep(1)
    with open(f"{ROOT}/ran") as f:
        check("it starts at its time, on the whole tree", re.search(r"^  e  Lessons(.*\n)+  r  Shop", json.load(f)["ls"], re.M))
    with open(f"{ROOT}/init.lua", "w") as f:
        f.write('rex_tree = { cleanup = "25:00" }\nrequire("rex-tree")\n')
    r = subprocess.run(["rex", "-S", SOCK, "config", "reload"], capture_output=True, text=True, env=ENV)
    check("a time that can't be is refused", "07:30" in r.stdout + r.stderr, r)


def schedules():
    due = load("rtree").due
    at = lambda day, clock: datetime.fromisoformat(f"2027-01-0{day} {clock}:30")  # the 4th is a Monday
    for spec, before, now, want in (
            ("07:30", at(4, "07:29"), at(4, "07:30"), True), ("07:30", at(4, "07:30"), at(4, "07:31"), False),
            ("mon 07:30", at(4, "07:29"), at(4, "07:30"), True), ("tue 07:30", at(4, "07:29"), at(4, "07:30"), False),
            ("7:30, Fri 18:00", at(8, "17:59"), at(8, "18:00"), True), ("23:59", at(4, "23:58"), at(5, "00:10"), True),
            ("mon 07:30", at(3, "20:00"), at(6, "09:00"), True), ("mon 07:30", at(5, "20:00"), at(8, "09:00"), False)):
        check_quietly(f"{spec} between {before} and {now}", due(spec, before, now) == want, want)
    check("a time is due once, on its day, and after the computer slept through it", True)


def install():
    """The README's own install steps, then the optional settings."""
    home = ENV["HOME"]
    with open(f"{HERE}/README.md") as f:
        steps = re.search(r"## Install.*?```sh\n(.*?)```", f.read(), re.S)[1]
    steps = re.sub(r"git clone \S+", f"mkdir rex-tree; cp -R '{HERE}'/[!d]* rex-tree", steps)
    r = subprocess.run(["/bin/sh", "-ec", steps], capture_output=True, text=True, env=ENV, cwd=home)
    check("the install steps in the README work", r.returncode == 0, r)
    rex("new", "Other")
    rex("do", "tree_open", check=False)
    solo("/", "a clean install opens the tree")
    press("d")
    solo("/d", "and its keys work")
    check("the titles show those keys", "⌥  S Command" in label("/d"), label("/d"))

    def ls():
        r = subprocess.run([f"{home}/rex-tree/bin/rtree"], capture_output=True, text=True,
                           env={**ENV, "REX_BLOCK": block("/")})
        check_quietly("rtree works", r.returncode == 0, r.stderr)
        return r.stdout
    check("rtree mentions no rules when there are none", "rules" not in ls(), ls())
    with open(f"{home}/.config/rex/rex-tree.md", "w") as f:
        f.write("My rules\n")
    check("and points to them when there are", f"{home}/.config/rex/rex-tree.md" in ls(), ls())
    for name in ("rex-tree.md", "init.lua"):
        r = subprocess.run(["git", "-C", HERE, "check-ignore", "-q", name])
        check(f"git ignores a {name} in the repo", r.returncode == 0)

    with open(f"{home}/.config/rex/init.lua", "w") as f:
        f.write('rex_tree = { modifier = "ctrl+alt" }\nrequire("rex-tree")\n')
    rex("config", "reload")
    press("s", "ctrl+alt")
    solo("/", "another modifier can be set")
    press("v", "ctrl+alt")
    empty = next(b for b, s in state()["empty"].items() if s == "e")
    wait_for("the empty square shows the new key", lambda: "⌃⌥E" in rex("capture", "-b", empty))
    check("and the titles show it", "⌃⌥D" in label("/d"), label("/d"))
    press("d", handled=False)
    check("the old keys go to the terminal again", state()["current"] == "/", state())


def run(part):
    if part == "fold":
        fold()
        shutil.rmtree(ROOT)
        return print("fold: all passed")
    if part in ("start", "clean"):
        # The panes' shells find the stand-in for claude first.
        os.makedirs(f"{ROOT}/zsh")
        with open(f"{ROOT}/zsh/.zshrc", "w") as f:
            f.write(f"PATH='{ROOT}/bin':$PATH\n")
        ENV["ZDOTDIR"] = f"{ROOT}/zsh"
    if part == "install":
        # A new user's home folder, with nothing of ours in it.
        home = f"{ROOT}/home"
        os.makedirs(f"{home}/.local/state")
        open(f"{home}/.zshrc", "w").close()
        for name in ("REX_TREE_STATE_DIR", "XDG_CONFIG_HOME", "XDG_STATE_HOME"):
            ENV.pop(name, None)
        ENV["HOME"] = home
        os.symlink(f"{home}/.local/state/rex-tree", f"{ROOT}/tree")
    server = start(own_config=part != "install")
    try:
        if part == "tree":
            server = restart(server, main())
        elif part == "move":
            move()
        elif part == "start":
            start_agents()
        elif part == "install":
            install()
        elif part == "clean":
            clean_up()
        else:
            tree_map()
        print(f"{part}: all passed")
    finally:
        subprocess.run(["rex", "-S", SOCK, "--autostart=false", "server", "stop"], capture_output=True, env=ENV)
        try:
            server.wait(10)
        except subprocess.TimeoutExpired:
            server.kill()
        if "--keep" in sys.argv:
            print(ROOT)
        else:
            shutil.rmtree(ROOT)


if __name__ == "__main__":
    named = [a for a in sys.argv[1:] if a in ("tree", "map", "move", "start", "install", "clean", "fold")]
    if named:
        run(named[0])
    else:
        shutil.rmtree(ROOT)
        parts = [subprocess.Popen([sys.executable, __file__, p, *sys.argv[1:]]) for p in ("tree", "map", "move", "start", "install", "clean", "fold")]
        sys.exit(max([p.wait() for p in parts]))
