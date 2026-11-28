# Motion: vehicles, drones and camera feel

Read this when a vehicle moves, a drone flies or the way the camera is carried matters.

## Motion is copied, so it has to be real

The look of the blockout is thrown away, the movement is not: the video model copies how every vehicle and the camera move. Pills are the exception: gestures and body language come from the prompt, so a pill only needs the right place, facing and timing.

**Vehicles: draw a route, let the driver model drive it** (`lib/pill_blockout/drive.py`)

- A vehicle `path` is a route of waypoints in driving order. **Do not put a time on every key.** Speed comes from grip in each bend, engine power and brakes, so the car brakes before a corner, carries speed through it and powers out. Hand-timed keys make a chase choppy (they ask for cornering and braking no car can do).
- Put `t` only on story beats (the first key, a near miss, a meeting). The driver then works harder or eases off between beats. `after = 1.3` times a key from the previous one.
- Everything that has to meet a vehicle is timed off it: `t = "getaway.4+0.75"` is 0.75 s after the getaway car reaches its 4th key. This works on any cast path, on `enter` / `exit`, and on camera move and chase key times. Define the hero vehicle first.
- Key options: `v = 12` (speed in m/s at this key, use it on the first key for a car already moving), `drift = 30` (slide with the nose that many degrees into the turn), `slide = true` (skidding with locked wheels, for a landing or a spin to a stop), `air = true` (airborne: the arc between the launch and landing keys is ballistic under real gravity), `crash = true` (arrives at speed and stops dead), `face = 250` (parked angle, spin or jackknife), two keys on one spot = a stop (`wait = 0.5`).
- Per vehicle: `pace` (how hard it is driven where nothing is timed: 1 = flat out, 0.3 = traffic), `top` (m/s), `style` (car, truck and bus have their own power, brakes and grip), `motion = "fly"` for helicopters (banks into turns), `ride = {on = "ship"}` to be carried by something after its last key.
- The body does the rest by itself: it points along its wheelbase, rolls outward in corners, dives under braking, squats under power, the nose follows the arc in a jump and the suspension compresses on landing. Seated pills lean with the car.
- **Read the vehicle lines in the check.** `effort` is how hard the car is driven to make its times (1 = the limit of a real car). The check warns above about 1.3, on g forces no car can pull, on a key reached late and on a jump that needs an impossible launch. Fix those by giving the stretch more time or distance, opening the line, dropping a time from a key, or marking a drift. Do not ship a vehicle warning. The line also lists when the vehicle reaches each key.
- Real speeds: city chase 80 to 130 km/h (`top = 34`), traffic 30 to 50, a chase FPV drone tops out near 45 m/s. `perf = "sports"` or `"pursuit"` gives a supercar or a police interceptor.
- **A moving shot is at speed on frame 1.** Camera and vehicles never ease in from rest: `v` on a vehicle's first key, and a `pursue` or `chase` camera that starts with its subject. Compare frames 1 and 2 on the sheet: both must already be travelling.
- **Proximity sells speed.** A chase drone flies low and close (1.1 to 1.6 m high, about 5 m behind) with traffic and set passing near the lens. Distance and height make the same speed look slow. `pursue` is the drone with its own flight (falls behind, swings wide, overtakes); `chase` rides the subject's exact route.

**Camera feel: pick how the camera is carried** (`lib/pill_blockout/camfeel.py`)

Set `feel` on a shot (or at the top level for all shots), with `feel_amount` to scale it. A feel puts a spring between the designed move and the real camera (a steady move is followed exactly, a sudden start, stop or swerve lags and settles) and adds what that support adds by itself.

| feel | Use it for | What it does |
|---|---|---|
| `tripod` | locked, formal, comedy | no travel, pans start and stop softly, dead steady |
| `dolly` | cinematic, composed | perfectly smooth travel, no shake |
| `gimbal` | cinematic following on foot | floating, slow drift, rounded corners, faint step bob |
| `handheld` | natural, documentary, tension | breathing sway, small tremor, reacts a beat late and overshoots slightly, footsteps when walking |
| `heavy_handheld` | chaos, run and gun | big sway, jolts, late reframes |
| `car_mount` | camera rigged to a vehicle | rigid to the car, fine road vibration that grows with speed |
| `fpv` | racing drone | locked to its flight line, slight buzz; banking comes from the `chase` and `fpv` moves |
| `drone` | stabilised aerial | slow float, very smooth |

- **Dialogue coverage is the exception to eased moves**: one constant, very subtle slide or push in for the whole shot (about 0.05 m), `ease = "linear"`, `feel = "dolly"` with `feel_amount = 0`. No ease in or out and no twitch: the check line for the shot shows `rot max` at 0 or 1 deg/s.
- Cinematic means `dolly`, `gimbal` or `drone` with eased moves. Handheld means `handheld` or `heavy_handheld`. Never leave a moving camera with no feel: a rigid lock on a subject reads as a robot. `shake` is the old layer; use `feel` instead, not both.
- Following a vehicle with a drone: the `chase` move flies the subject's own route behind it (`back` metres, `z` height, `side` metres right of travel, keyed over time), so it threads every gap the car threads. Hand over to an `fpv` move with `look` for a reveal.

**Pacing and extras**

- Something new every 2 to 3 seconds, and about four events plus an ending per 15 seconds. More than that turns to mush in the video model. Reveal each event by turning or moving the camera onto it.
- Background life moves from frame 1 and never in step: nothing waits frozen for the camera to arrive, and evenly spaced timing reads as choreography. `[[crowd]]` does this (own pace, own pauses; `clear = {from, to, t = [t0, t1], radius}` makes people dive out of a car's line).
- Keep stand-ins schematic. Detail in a proxy gets copied literally, rigid shapes included.
