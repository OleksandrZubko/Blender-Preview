# Location plates and the lens picker

## Location plates

A location reference has to match the blockout exactly, or the video model fights the layout. So the place is made from the blockout itself:

1. `check_is_finished = run.plate(shot, t=6.0)` renders the grey set alone through the shot camera at that time: people, vehicles and props removed, 1920 wide, saved as `plate_s<shot>_<t>s.png` in the shot's output folder. Pick the widest, clearest view of the place. `keep=("gate",)` leaves a cast item in, `shot=2` picks a shot's first frame, `checker=True` keeps a checkerboard floor.
2. Look at the plate, then write an image prompt for it and tell the user to attach the plate as the layout reference in their image model.
3. Rules for that prompt: keep the layout exactly (every wall, opening, road and large object stays where the grey plate has it, same camera angle and lens), no people, no vehicles that are cast, no readable signs or lettering (neon as shapes without words), and the look in film words (lens, light, grain). A sequence with several places reuses the same look text for every plate so they match.
4. One location master per place. Several references of one place fight each other.

Example: "Turn this grey blockout into a photoreal film still. Keep the layout exactly: the same camera angle and lens, every wall, doorway, kerb and street lamp where the blockout has it. A quiet side street at dusk after rain, wet asphalt, warm light from the shop windows on the right, deep blue sky. No people, no vehicles, no readable signs or lettering. Shot on a 35 mm lens, soft film grain, gentle halation on the lights."

## Lens picker

`check_is_finished = run.lens(shot, shot=1, t=2.0, lenses=(24, 35, 50, 85))` renders the same moment at several focal lengths side by side, saved as `lens_s<shot>_<t>s.jpg`. The lens in the shot file is marked.

- `mode="match"` (default): the framing of the subject stays the same and the camera moves back or forward per lens. This shows what each lens does to the background and to faces.
- `mode="position"`: the camera stays where it is and the framing changes.
- A lens that would put the camera inside the set is skipped and named in the result.

Show the sheet to the user, and write the lens they pick into the shot file.
