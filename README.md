# rex-tree

An infinite tree of terminals in [Rex](https://www.superlogical.com/rex/docs), four children per node.

[![The map of the tree, with the keys S S D E F pressed](demo.jpg)](demo.mp4)

[Watch the demo](demo.mp4) (79 seconds, with sound). It is an animation: the map
and search screens come from the real program, and the projects are invented.
The screenshots below show the same invented projects: the text, layout and
titles were captured from a real Rex server, and the window around them is drawn.

## Install

It needs macOS, Rex 1.0 or newer, and Python 3. It uses Rex's own Lua config and
nothing else.

```sh
git clone https://github.com/sixhobbits/rex-tree
cd rex-tree
mkdir -p ~/.config/rex
ln -s "$PWD/rex-tree.lua" ~/.config/rex/rex-tree.lua
echo 'require("rex-tree")' >> ~/.config/rex/init.lua
rex config reload
```

Then run "Tree: Open" from the command palette. To let coding agents see and
drive the terminals below theirs, put `bin/rtree` on your `PATH` and link
`skill/` into your agent's skills folder, such as `~/.claude/skills/rex-tree`.

## Keys

A group is a parent terminal, S, and up to four children, E R D F:

        E R
    S   D F

![A group: the parent Kestrelmoor on the left, and its four children E, R, D and F on the right](screenshots/group.png)

| Key | Does |
|---|---|
| ⌥S | Go to the parent. From a parent, go up to the group it belongs to |
| ⌥E ⌥R ⌥D ⌥F | Go to that child, creating it if the slot is empty |
| ⌥⇧S | Make this terminal a parent: a new terminal takes its place as S, and what was running becomes its child E |
| ⌥V | On a child that is a parent, open its group. Otherwise, show the whole group side by side, or one terminal at a time |
| ⌥N | Name this terminal |
| ⌥G | Map of the whole tree, to go anywhere in it |
| ⌥/ | Search the tree by name, title or folder |

The keys always mean the terminals of the group on screen, so ⌥R goes to the
pane marked R and nothing else changes. If that child is itself a parent, ⌥V
opens its group. Only ⌥⇧S adds a level. A parent whose
children have all closed is an ordinary child again.

Promoting keeps the name on the terminal that had it, and the colour on the
whole group. Titles say where you are and what the keys reach. An unnamed node
goes by its program's title, or its shell's folder.

The command palette has "Tree: Open", and "Tree:" actions to name, describe, color
and clean up a node, and to close unused terminals. The keys only act inside the
Tree session; in other Rex sessions they reach the terminal.

A parent has its name in big letters above it, then what it is for and a line for
each child: its name, what it is about, its state, and how many nodes below it are
working or waiting for you.

    Lessons, the booking page and the newsletter
    E lessons      Draft lesson 3                            working
    R booking      Add the waiting list          2 below, 1 blocked

This label is a pane of its own, running `rtree banner`, and sets its own height.
It reads the states from Rex every 5 seconds, so it stays right while the agents
are idle, and uses none of their quota. An agent or you set the description, with
`rtree about . 'TEXT'` or "Tree: Describe This Node".

## The map

⌥G floats the whole tree over the panes, with each node's name, what it is
doing and its state. The same letters move a cursor, without ⌥ and without
moving any terminals: S goes up, E R D F go down. So `ssdef` is up two levels
and down three in another branch, and Return jumps there. Backspace undoes a
letter, the arrow keys move row by row, and Escape closes the map.

![The map over a group, with the cursor on reminder emails after the keys S S D E F](screenshots/map.png)

If the tree is taller than the pane, the map folds the deepest branches first,
and only as many as it must, so the top levels stay in view. A folded row says
how much it hides and what is busy there, such as `+ 5 below, 1 working`. Move
onto it to open it; something else folds instead. If the tree still doesn't fit,
the map scrolls.

⌥/, or / in the map, searches. Every word has to match a node's name, title,
folder or the names above it; a few letters of a name in order are enough. Tab
shows the result in the map, unfolded.

![Searching for "remind" finds the reminder emails node and shows where it is](screenshots/search.png)

Unnamed shells in the home directory with nothing else below them fold into one
row, and search leaves them out.

## Cleaning up

In the map, C offers to clean up the node under the cursor and all below it, or
the whole tree. It starts Claude Code in the background, which closes terminals
that were never used, puts an only child in the place of its unused parent, names
and describes the parents, and writes a report: what it changed, which nodes wait
for you, and what it left for you to decide. C, then L, shows the last report.
You can also ask an agent in any node to clean up. It follows
[`skill/cleanup.md`](skill/cleanup.md).

A clean-up never closes or types into a terminal that was used, and never moves a
working agent. The one in the background can only use `rtree`, without the commands
that type into terminals or start agents, and stops after 30 minutes. It uses your
Claude quota.

To run it on a schedule, see [Your own settings](#your-own-settings). `rtree check`
lists what is untidy without an agent, and `rtree tidy` closes the unused terminals.

## Colours

`rtree color . blue` in a node tints its background and that of everything below
it, including nodes created later. A node below can have a colour of its own, and
`rtree color . off` goes back to the inherited one. The same command takes paths,
so an agent can colour the nodes below it: `rtree color e r/d green`.

## Agents

An agent in a node uses `rtree` to list, read, message, create, move and colour
the nodes below its own.

![The rtree command in the Tidewell docs node: listing its children, reading one, and creating another](screenshots/agent.png)

With the skill installed, an agent first decides which pane a new task belongs
in, and says so. A pane named for an area, or with several subjects below it,
keeps quick questions and hands project work down: to a child on the same
subject if there is one, or else to a new node with a written brief. A pane that
is already on the subject, or was started with a brief, does the work itself. If
all four slots are taken, the new node goes below the closest match.

`rtree start r 'invoice export' ~/code/billing 'Read brief.md and do it'` creates
a node and starts Claude Code there, in the permission mode that the calling
session is in now. So a child is never stopped by a check that its parent isn't
under, and never gets more permission than its parent. `start` and `transcript`
only know Claude Code; the other commands work with any agent. The mode comes from the
caller's transcript. If that can't be read, or the caller isn't a Claude session,
nothing is started.

`rtree move e/d r/f` moves a node and everything below it to an empty slot. Only
paths change: the terminals keep running, with their names and own colours, and
inherited colours follow the new parent. The screen stays as it is, except that
a group on screen gains or loses the square. If you are typing in the child that
leaves, the screen goes with it to its new group. `rtree move --alone e e/d` moves
only a parent's own terminal into an empty slot below it, if its work belongs there.

## Your own settings

All are optional, and live in Rex's config folder, `~/.config/rex`, not in this
repo:

- `init.lua`: put `rex_tree = { modifier = "ctrl+alt" }` above the `require` line
  to use ⌃⌥ in place of ⌥, if you type accents with ⌥ or your shell uses it.
- `init.lua`, in the same table: `cleanup = "07:30"` cleans up the whole tree every
  day at that time. It can have weekdays and several times, such as
  `"mon 07:30, fri 18:00"`. There is no schedule unless you set one. After
  `rex config reload`, it starts to count when you next move in the tree. A time
  that passes while the computer sleeps runs once when it wakes, and a run is
  skipped if the last one is still going. After the Rex server restarts, it counts
  again from your next move in the tree.
- `rex-tree.md`: your own rules for agents, in plain words, such as which panes
  only coordinate. `rtree` points agents to it, and it wins over the skill.

## How it works

Every node is one Rex block (a live terminal) in a session called Tree. The
session has one window, the stage. Navigating moves blocks onto the stage and
detaches the rest, which keep running. The overview therefore shows the real
child terminals, not previews: click one and type. A split made by hand (⌘D)
becomes the nearest free child the next time you navigate.

`~/.local/state/rex-tree/tree.json` maps paths such as `/e/d` to block IDs and
names. Only `rex-tree.lua` writes it. Rex keeps block IDs across a server
restart, so the map stays valid.

The map is a floating pane running `bin/rtree-map`. It asks the `tree_info`
action what to show, and closes itself or jumps with `tree_map` and `tree_go`.

Rex has timers only in scripts that keep running, not in its config. So the label
above the parent, which always runs, is also the clock for scheduled clean-ups.

`bin/rtree` is the agents' side. It finds its own node from `REX_BLOCK` and only
shows what is below. That scope is a convention, not a sandbox: an agent that
runs `rex` directly can still reach every terminal.

## Why Lua

That is Rex's choice. Its config is one Lua file, `init.lua`, and its docs describe
no other config format or plugin language. A key with its own behaviour
(`rex.bind`) and a command palette action (`rex.action`) have to be written in Lua.
Programs in any language can drive Rex through the `rex` command or the server API,
but the API has no method to add a key or an action, other than by loading Lua.

So `rex-tree.lua` has the keys, the actions and the tree logic they run, which
saves starting another program at each key press. `bin/rtree` and the map are
ordinary programs, in Python.

Lua is old, and Rex runs version 5.1, from 2006. It is still a common choice for
scripting inside an application: Neovim and WezTerm are configured in it too.

## Memory use

Rex and rex-tree take little; the agents take nearly everything. One snapshot of a
tree with 171 terminals, 84 of them with a coding agent, on Rex 1.0.2 and an Apple
silicon Mac (January 2027):

| What | Processes | Memory |
|---|---:|---:|
| Rex app | 1 | 236 MB |
| Rex server | 1 | 89 MB |
| rex-tree (the name above the parent on screen) | 1 | 10 MB |
| Login and shell processes, about 7 MB a terminal | 384 | 1.1 GB |
| Claude Code, 126 MB each in the middle case | 73 | 9.3 GB |
| Codex | 18 | 1.4 GB |

An agent keeps its memory while it waits. The figures are the MEM column of `top`,
which includes compressed memory, without what the agents had started themselves.

## Files

| File | What it is |
|---|---|
| `rex-tree.lua` | The plugin: the tree, the keys and the actions |
| `bin/rtree` | The command for agents, and the label above a parent |
| `bin/rtree-map` | The map and the search |
| `bin/rtree_common.py` | What those two share |
| `skill/` | Tells a coding agent how to use `rtree`, clean up, and give an overview |
| `test.py` | End-to-end tests |
| `screenshots/` | The pictures on this page |

After changing the Lua, run `python3 test.py` (it uses its own throwaway Rex
server), then `rex config reload`.

## Licence

MIT. The pixel font in `bin/rtree` is from Adafruit GFX, under the BSD licence in
`LICENSE-font`. This is an independent project, not made by Superlogical.
