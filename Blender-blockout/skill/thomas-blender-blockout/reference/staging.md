# Staging: where things go

Read this before writing a shot file. Every key named here is explained in `shotfile.md`.

## People are inside things

A pill is a person, so it goes where that person really is, inside whatever they are in. A blockout with empty cars, or a close-up of a pill floating with nothing around it, is wrong and does not go to the user.

- **Every vehicle with someone in it gets its pills.** A moving car always has a driver; add passengers when the story has them. Seat them with `attach = {to = "car", seat = "driver"}` (seats: driver, passenger, rear_left, rear_right; height is set for sitting). Give the pill a different colour from its car so it reads through the window.
- **Vehicles are open cabins by default**: bonnet, doors to the sill, pillars, roof, dark seats and a steering wheel, no glass. The driver shows through the windows from outside. `style = "truck"` puts a cab at the front of a cargo box. Only a thing nobody is seen inside (a tank, a wreck) gets `cabin = false`.
- **A close-up of someone in a vehicle is shot in the cabin**: frame the seated pill (for example `lead`, `angle = 20`, `distance = 1.05` for a dashboard camera) and set `inside = "car"` on the shot so the check accepts the camera inside the body. The frame must show cabin around the pill: roof, a pillar, a seat, the rear window. Never hide the vehicle to get the camera in.
- **The same goes for every other environment.** Someone at a table sits at the table (room kit `table_south`, a seated pill about 1.3 m with a `[[set]]` box as the chair), someone behind a counter or a desk stands behind one, someone in a doorway has the door frame, someone on a bike or a horse sits on a stand-in for it. If the kit or stand-in cannot hold the person (a solid block, a missing piece of set), build that first: `[[set]]` boxes, a kit function in `lib/pill_blockout/kits.py`, or a shape in `lib/pill_blockout/vehicle.py`.
- **A pill behaves like the body it stands for.** Whenever a pill is in a car or touches anything in the scene (a seat, a door, a table, a chair, a counter, another person), it stays where a real body could be: it never passes through the object and never floats free of it. Someone who turns round, kneels up or leans out in a car does it with the attach keys (`face`, `rise`, `slide`, `lean`, `lean_out`, in `reference/shotfile.md`), and `sway` and `react` keep seated pills alive in a moving car.
- **One coloured pill per person, for the whole sequence.** Everyone who needs a pill gets exactly one, and it is moved with path and attach keys when the person changes position. Never a second pill for the same person.
- **Nothing snaps.** Everyone is already in position and already looking the right way when a shot starts or a move lands. Getting out of a car is a move (door side, step out, walk off), sitting down is a move, and two people walking together are never in step.
- **Pills look the same in every shot of a sequence.** Plain pills by default. A turning head (`look`) only when the user asks for it, and then that character has it in every shot, never in one shot only.
- **A turned pill needs a readable front.** When someone faces away from their direction of travel (looking backwards from a car), a small white box on the front of the pill makes the facing read in the reference.
- **Check it by eye**: on the contact sheets every person must be visibly in their place, in the wide shots and in the close ones, and seated guests sit on their chairs, not through them.

## The line (180 degree rule)

For a professional style, read "Professional look" in SKILL.md first. In practice: put the line and the camera side in a comment at the top of the shot file, then check every `angle`, `bearing` and `at` against it. For one person at a desk facing north the line runs north to south through them; with the cameras on the west side they face screen left in every shot and a window in the east wall stays behind them. A camera straight in front, behind or above is neutral. A move that leaves through the far side (out of a window) is fine as one continuous shot.

## Shot file rules that matter

- Compass: 0 = north (+Y), 90 = east (+X). `angle` is relative to the subject's facing (0 in front, 180 behind), `bearing` is absolute (from subject to camera).
- `screen = [x, y]`: where the subject sits in frame. Use it to make room for a second character instead of centring everyone.
- A `face` on a path key applies from that key on. Put it on the key where the turn should start.
- A camera directly behind a walking character hides whoever they walk toward: offset the angle (for example 200) and use `screen`.
- Follow, lead and side_track swing with the subject's facing; orbit, push_in and crane hold a world direction.
- `whip_pan` with `to = "id"` takes the shortest way round. To whip the long way, or past someone, give `degrees` (positive = right) and place the subjects on exact bearings from the camera.
- `fstop` per shot (or top level). `focus = "id"` holds one subject; `focus = [{t = 0.0, on = "a"}, {t = 2.6, on = "b", pull = 0.4}]` racks. Put a rack on the start of the move that lands on the new subject, with `pull` equal to the move's length.
- When an f-stop is set, keep depth of field words out of `look`: the prompt writer states it from the f-stop.
- For a prop that changes hands use `carry` windows plus path keys for the time between.
- Sequences: all shots in one file, `end` per shot, hard cuts only.
- Every shot needs `action` text. Dialogue goes in `dialogue` with times.
- Lens look beyond focus (flares, grain, light) goes in `look` as words. It is not rendered into the reference.
- **How much set to build, case by case.** With no environment reference and no specific place asked for, keep the set empty (ground only), so nothing from the blockout environment is pulled into the result and the place comes from the user's references. When they give an environment reference to rebuild, or the sequence needs a place to work (an alley, a kitchen, a restaurant), build it as a simple grey blockout. Pick whichever gives the best result for the request.
- Sets stay plain grey. Only subjects and props are saturated. No shadows. A checkerboard floor (`checker`) is for an empty set, where it shows perspective; the prompt then says that no checkerboard ground appears. Keep walls mid to dark grey: large pale surfaces on both sides of the frame break the generation. Give a camera that pans some distant grey masses to streak past, clear of the subjects' heads and props.
- Need a set the kits do not cover: add `[[set]]` boxes, or add a kit function in `lib/pill_blockout/kits.py`.
- Pills are always one colour with black stripes. Each main character owns a colour (`color = "red"`). Several of one kind (guards, soldiers, a crowd) share one colour: give them the same `group = "guards"`, or generate them with `[[crowd]]`. The same goes for identical props and vehicles: the prompt then describes the group once. Colours: red, orange, yellow, lime, green, cyan, blue, purple, magenta, pink. Never put two close colours in one frame (orange beside yellow, blue beside cyan): the video model mixes them up. Give props a `name` so the prompt reads well.
