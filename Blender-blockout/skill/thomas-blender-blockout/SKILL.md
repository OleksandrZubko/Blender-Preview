---
name: thomas-blender-blockout
description: Pill-based Blender blocking for AI video. Use when the user brings a shot idea, a camera move or a multi-shot sequence and wants it blocked in Blender ("block this", "blockout", "previz this", "pill scene", "camera move for this shot", "lens picker"). Before building, Claude asks one round of questions with a default for each (style, structure, length, aspect ratio, camera feel, lenses, depth of field, place), then writes a small shot file, builds the scene in the user's open Blender through the Blender MCP so they can press play, takes notes, and renders a reference video when they ask. Striped pills for people, bright boxes for props, plain grey sets, real lenses, designed camera moves, vehicles that drive like vehicles.
---

# Thomas Blender blockout

The user brings an idea. You ask the questions that shape the shot (style, camera feel, lenses and the rest, in one round), write a shot file (TOML), build it and load it into their open Blender. They press play and give notes, you rebuild. Nothing is rendered until they ask. The finished render is a small reference video that a video model can follow, plus a prompt skeleton that matches it.

Why pills: a video model copies whatever body motion the reference shows, so the stand-in must show none. A rigid striped capsule hands over position, scale, facing and timing only, and the acting comes from the prompt. The lens used in the blocking carries into the result, so every camera uses a real focal length, sensor and f-stop.

## What has to be in place

- Blender 5.1 or newer is open, with the MCP add-on enabled and connected. You then have the Blender MCP's tool `execute_blender_code`. In Claude Code its full name carries the server's name, for example `mcp__blender__execute_blender_code`, and you may have to look it up with the tool search first. If you do not have it, or it cannot reach Blender, stop and walk the user through `reference/install.md`. Never start a second Blender yourself.
- A project folder: the folder this chat is working in. Shot files go in `shots/`, everything made from them goes in `output/<name>/`.

Everything else ships inside Blender. Nothing is installed, and nothing runs in a terminal.

## How to run things

All work goes through `execute_blender_code`. Start every call with these lines, with `<skill>` replaced by the full path of the folder this SKILL.md is in:

```python
import sys
LIB = r"<skill>/lib"
sys.path[:] = [LIB] + [p for p in sys.path if p != LIB]
for name in [n for n in sys.modules if n.split(".")[0] == "pill_blockout"]:
    del sys.modules[name]
from pill_blockout import run
```

Then one of these. Paths are full paths.

| Call | What it does | Time |
|---|---|---|
| `result = run.doctor()` | Checks the setup. Run it once at the start of a session | instant |
| `result = run.check(shot)` | Solves the shot file, runs the motion check, draws `plan.png`, lists the set's named spots with coordinates | under a second |
| `check_is_finished = run.build(shot)` | Check, scene, check frames, contact sheets, prompt skeleton | a few seconds |
| `result = run.load(shot)` | Loads the build into the open Blender | instant |
| `check_is_finished = run.video(shot)` | Plain reference video, `reference.mp4` | about 20 s for 10 s of shot |
| `check_is_finished = run.video(shot, cinematic=True)` | Depth of field, focus pulls and motion blur, `reference_cinematic.mp4` | about 5 times longer |
| `check_is_finished = run.frames(shot)` | Stills pulled out of the rendered video, as `video_sheet_N.jpg` (`cinematic=True` for the other video) | a few seconds |
| `check_is_finished = run.lens(shot, shot=1, t=2.0, lenses=(24, 35, 50, 85))` | Lens picker sheet | a few seconds |
| `check_is_finished = run.plate(shot, t=2.0)` | Grey still of the set alone, for a location reference | a few seconds |
| `result = run.status()` | Playhead, lens and f-stop per camera, what the user changed in Blender | instant |
| `result = run.templates()` | Every camera move, kit, size, lens and colour a shot file can name | instant |

The calls written with `check_is_finished` start the heavy work in a second, windowless Blender, and the tool call answers by itself when the job is done. The user's Blender stays free meanwhile. One job at a time: a second one is refused until the first has finished.

Options: `run.video(shot, frames=(92, 144))` renders a part to its own file, `pop=True, samples=32, steps=4` with `cinematic=True` is the finished look (coloured items stand out, cleaner blur; see the end of `reference/shotfile.md`), `shutter=1.0` gives heavy motion blur on a fast shot, `width=1920` a larger video. `run.lens(..., mode="position")` keeps the camera in place and lets the framing change. `run.plate(..., keep=("gate",), checker=True)`. `run.load(shot, dof_preview=True)` loads with the depth of field preview on. More live tools in `lib/pill_blockout/live.py`: `live.dof(True, 2.8)`, `live.play()`, `live.screenshot(path)`.

## Rules that always hold

- **Never lose the user's work.** Load only with `run.load`: it copies unsaved work to `output/_safety/` first. Never delete anything in `output/_safety/`. Starting this flow for a shot is their OK to load that shot into Blender. Anything else in their Blender (another file, a scene they made): ask first.
- **The shot file is the source.** Every note edits the shot file, then build, look, load. Never patch the built scene by hand.
- **Look before you show.** Read every `sheet_N.jpg` and `plan.png` yourself before the user sees a build. Numbers from the motion check are not a check.
- **Viewport before renders.** The user reviews by pressing play. Render a video only when they ask.
- **One pill per person, one colour per pill.** Pills are always one colour with black stripes. Colours: red, orange, yellow, lime, green, cyan, blue, purple, magenta, pink.
- **Blockout itself is free.** Generating with a video model costs the user credits: never start a generation without their OK for that run.
- Do not install add-ons in the user's Blender and do not control their mouse or keyboard.

## The flow

1. **Intake**: one round of questions before anything is built: style, structure, length, aspect ratio, camera feel, lenses, depth of field, place (below).
2. **Beat table** in chat: time, what happens, camera, focus. No approval step. It is what they check the viewport against.
3. **Build**: write `shots/<name>.toml` with their words in `brief`. In a kit you have not used in this session, run `run.check` first and place people from its `spots` and `plan.png`, not from guessed coordinates. Then `run.build`. Look at every sheet and the plan, and fix what only eyes catch: a person not visibly inside their car or set, a subject hidden behind a pill, a prop out of sight, a set box behind a face, a pill not yet turned, cramped framing. Rebuild until it is right. Do not ship a warning from the check. A key moment that falls between the sheet frames (a handover, a hit, a look) goes into `check_at = [7.4, 8.0]` at the top of the shot file, so it gets its own frames.
4. **Load**: `run.load`. Tell them: press space to play, and the Blockout tab in the sidebar (N) has lens, f-stop and the depth of field preview.
5. **Notes loop**: each note goes into the shot file, then build, look, load. A reload keeps the playhead. When they say "here" or "at this point", call `run.status()` for the time. If `changed_in_blender` lists a lens or f-stop, write it into the shot file before the next build, or the rebuild undoes it.
6. **Render when they say so**: the cinematic video, then the plain one. After each, `run.frames` pulls stills out of the video itself: look at every `video_sheet_N.jpg` (or `cinematic_sheet_N.jpg`) before handing over.
7. **Hand over**: the videos, `prompt.txt` and `references.txt`, all in `output/<name>/`. `prompt.txt` is a skeleton, not a final prompt: the line that says the reference is a coarse blockout, the colour key that maps each pill and prop to a character and its reference image, and the lens and look in words. If a prompt writing skill is installed (for example `shotlist-director-thomas`), write the final prompt with it and keep the blockout line and the colour key on top.

## Intake

Before you write a shot file or touch Blender, ask the questions below, all in one round. The style, the camera feel and the lenses decide how every shot is built, so nothing is built until they are answered. This is the step that turns a vague idea into a blockout that looks directed.

How to ask:

- With a question tool (for example AskUserQuestion), send the questions as back to back calls with nothing in between. Most tools take four questions per call: put the first four rows in the first call, the next four in the second, and the rest in a third only if they are still open. Put the default first in every question and mark it "(Recommended)".
- Without a question tool, ask in one chat message: a numbered list, each question with its options and the default named, ending with "Reply with the numbers you want to change, or say go to take every default."
- Skip every question their message already answers, and say in one line what you took from it.
- Fit the options to their idea: a car chase gets chase lenses and a chase length, a dialogue scene gets dialogue framings. The table gives the general set.

| # | Question | Options to offer | Default |
|---|---|---|---|
| 1 | Style | Professional commercial, cinematic drama, documentary or handheld, music video, social or UGC | Professional commercial. The style decides the camera feel, the cut pace and whether the 180 degree rule applies |
| 2 | Structure | Several shots with hard cuts, I propose the shots; one continuous shot; you list the shots | Hard cuts, proposed by you: say how many and what each one is in the option's description |
| 3 | Length | 10 s, 15 s, 30 s, or longer and split into parts | 15 s. Say how long one generation of their video model can be if you know it (Seedance 2.5 makes up to 30 s in one go), since a longer piece is split into parts, and every part is a whole number of seconds |
| 4 | Aspect ratio | 16:9, 2.39:1, 9:16, 4:5 | 16:9 |
| 5 | Camera feel | Smooth dolly and slider moves, no shake; floating gimbal; light handheld; heavy handheld; locked tripod; drone in the air | From the style: professional commercial and cinematic get `dolly` (and `drone` in the air) on every shot, no shake at all, even in a tense scene, since tension comes from the moves and the cuts. Documentary, handheld or UGC get `handheld` |
| 6 | Lenses | A lens per shot, I propose it; 24 mm throughout; 35 mm throughout; 50 or 85 mm throughout | A lens per shot: 24 for space and movement, 35 for a natural walk and talk, 50 to 85 for faces. Name the lens of each proposed shot in the option's description |
| 7 | Depth of field | Per shot, I propose it; shallow (f/2.8); medium (f/4); deep (f/8) | Per shot: f/2.8 for dialogue and faces, f/5.6 to f/8 for action and wide shots |
| 8 | Place | Empty ground, nothing to copy; a grey set of the place they named (street, room, hall, stairs, corridor) | Empty ground when their idea names no place; a grey set of the named place when it does |
| 9 | Dialogue | No one speaks; someone speaks, and we lock the words first | No one speaks. If someone does, lock the words with them before building: 2.5 to 3 words per second |
| 10 | References | No, describe everyone in words; yes, I will give image paths | No. The prompt describes characters and places in words, and images can be added later without rebuilding |

Camera feel answers map to the shot file's `feel`: smooth dolly `dolly`, floating gimbal `gimbal`, light handheld `handheld` with `feel_amount = 0.5`, heavy handheld `heavy_handheld`, locked tripod `tripod`, drone `drone`. Write their answers to questions 1, 5, 6 and 7 as a comment at the top of the shot file, so a rebuild in a later chat keeps them.

After the answers, write one line each for what you set without asking, so they can change it after pressing play:

- **Focus**: the subject. A rack only where the story moves from one person to another.
- 24 fps, full frame sensor, camera at chest to eye height.

Ask again only for a gap that changes the geometry: who faces whom, what is in whose hand, where something enters from, who sits in which vehicle.

## Professional look: the 180 degree rule

When the style is professional (commercial, cinematic, anything the user calls professional or polished), the camera work follows the 180 degree rule, in every scene:

- Find the line of each scene before placing a camera: between two people it runs through both; for one person it is the way they face or travel. Write the line and the camera side as a comment at the top of the shot file.
- Every camera of that scene stays on one side of the line, so a person keeps facing the same screen direction and a mover keeps moving the same way across the frame from cut to cut.
- Shots on the line itself (straight in front, straight behind, straight above) are neutral and can cut to anything.
- The line is crossed only inside one continuous move the viewer watches, never by a cut. A new scene or place sets a new line.
- When a user's note would cross the line (a wide from the other side, a new close-up angle), say so and give the nearest framing that keeps it.
- Check it on the sheets: across each cut the person faces the same way and the fixed landmarks (a window, a door) stay on the same side of frame.

Also part of a professional look: a camera move is motivated. When someone reacts to something, start on the reaction and travel to the cause in the same shot (a whip pan, a tilt, a pull back), instead of cutting between two static frames. And no cut is shorter than 8 frames unless the user asks for it.

## What to read when

Read these before writing the shot file for that kind of shot. Do not load them all for a simple one.

| File | Read it when |
|---|---|
| `reference/shotfile.md` | Always, before the first shot file of a session: every key |
| `reference/staging.md` | Always: where pills go, sets, colours, cuts |
| `reference/motion.md` | A vehicle moves, a drone flies, or the camera feel matters |
| `reference/plates.md` | They want a location reference, or the lens picker |
| `examples/` | `example_meeting` (one shot, two people, one prop), `demo1_stairs_reveal` (crane and dolly zoom), `demo2_hall_handoff` (five shots with cuts), `cafe_dialogue` (dialogue coverage), `street_pickup` (a car with a driver and a drone) |

To try an example, copy it into the project's `shots/` folder first, so its output lands in the project.

## The short version of the craft

- A pill is a person, so it goes where that person really is: in the driver's seat, at the table, behind the counter. Every moving vehicle has a driver.
- Nothing snaps. Everyone is in position and already looking the right way when a shot starts or a move lands.
- A moving shot is already moving on frame 1. Camera and vehicles never ease in from rest.
- Something new every 2 to 3 seconds, about four events and an ending per 15 seconds. More turns to mush in a video model.
- A product or hero prop looks like the thing on every frame it is on screen: build it from a few boxes that share a `group` (a headband, two side strips and two ear cups for headphones), never one plain box.
- When the user asks for heads, arms or hands, every pill in the sequence gets them (`look`, `arms` with `gun = "hand"`), and an action the story turns on (putting headphones on, a handover) is played with the hands on the prop.
- With no place asked for, keep the set empty (ground only), so nothing from the blockout is pulled into the result. Build a grey set only when the shot needs the place.
- Never put two close colours in one frame (orange beside yellow, blue beside cyan). The video model mixes them up.
- At each cut change the shot size by two steps or the angle by 30 degrees or more, and keep everyone on the same side of the line.
