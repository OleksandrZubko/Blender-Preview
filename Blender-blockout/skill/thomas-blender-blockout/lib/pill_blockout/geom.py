"""Small vector maths, easing, lenses and sensors. Pure Python, no bpy."""
import math

# ---------------------------------------------------------------- vectors
def add(a, b): return (a[0] + b[0], a[1] + b[1], a[2] + b[2])
def sub(a, b): return (a[0] - b[0], a[1] - b[1], a[2] - b[2])
def mul(a, s): return (a[0] * s, a[1] * s, a[2] * s)
def dot(a, b): return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
def length(a): return math.sqrt(dot(a, a))
def dist(a, b): return length(sub(a, b))
def norm(a):
    l = length(a)
    return (a[0] / l, a[1] / l, a[2] / l) if l > 1e-9 else (0.0, 1.0, 0.0)
def lerp(a, b, u): return a + (b - a) * u
def lerp3(a, b, u): return (lerp(a[0], b[0], u), lerp(a[1], b[1], u), lerp(a[2], b[2], u))
def clamp(x, lo, hi): return lo if x < lo else hi if x > hi else x


def compass_dir(deg):
    """Compass heading to a unit ground vector. 0 = +Y (north), 90 = +X (east)."""
    r = math.radians(deg)
    return (math.sin(r), math.cos(r), 0.0)


def compass_of(v):
    """Ground vector to compass heading in degrees, 0..360."""
    return math.degrees(math.atan2(v[0], v[1])) % 360.0


def ang_diff(a, b):
    """Shortest signed difference b - a in degrees."""
    return (b - a + 180.0) % 360.0 - 180.0


def angle_between(a, b):
    return math.degrees(math.acos(clamp(dot(norm(a), norm(b)), -1.0, 1.0)))


def slerp(a, b, u):
    """Spherical interpolation between two unit vectors."""
    d = clamp(dot(a, b), -1.0, 1.0)
    th = math.acos(d)
    if th < 1e-5:
        return norm(lerp3(a, b, u))
    if th > math.pi - 1e-3:  # opposite: go around the vertical axis
        mid = norm(cross((0, 0, 1), a)) if abs(a[2]) < 0.99 else (1.0, 0.0, 0.0)
        return slerp(a, mid, u * 2) if u < 0.5 else slerp(mid, b, u * 2 - 1)
    s = math.sin(th)
    return norm(add(mul(a, math.sin((1 - u) * th) / s), mul(b, math.sin(u * th) / s)))


def rot_z(v, deg):
    """Rotate a vector about world Z, counterclockwise seen from above."""
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    return (v[0] * c - v[1] * s, v[0] * s + v[1] * c, v[2])


def rot_axis(v, axis, deg):
    """Rodrigues rotation of v about a unit axis."""
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    return add(add(mul(v, c), mul(cross(axis, v), s)), mul(axis, dot(axis, v) * (1 - c)))


def basis(fwd, roll=0.0, up_hint=(0.0, 0.0, 1.0)):
    """Camera basis (right, up, fwd) for a view direction and a roll in degrees."""
    fwd = norm(fwd)
    right = cross(fwd, up_hint)
    if length(right) < 1e-4:               # looking straight up or down
        right = cross(fwd, (0.0, 1.0, 0.0))
        if length(right) < 1e-4:
            right = (1.0, 0.0, 0.0)
    right = norm(right)
    up = cross(right, fwd)
    if roll:
        right = rot_axis(right, fwd, -roll)
        up = rot_axis(up, fwd, -roll)
    return right, up, fwd


def quat_from_basis(right, up, fwd):
    """Quaternion (w, x, y, z) for a Blender camera: local X right, Y up, -Z forward."""
    b = (-fwd[0], -fwd[1], -fwd[2])
    m00, m01, m02 = right[0], up[0], b[0]
    m10, m11, m12 = right[1], up[1], b[1]
    m20, m21, m22 = right[2], up[2], b[2]
    tr = m00 + m11 + m22
    if tr > 0:
        s = math.sqrt(tr + 1.0) * 2
        return (0.25 * s, (m21 - m12) / s, (m02 - m20) / s, (m10 - m01) / s)
    if m00 > m11 and m00 > m22:
        s = math.sqrt(1.0 + m00 - m11 - m22) * 2
        return ((m21 - m12) / s, 0.25 * s, (m01 + m10) / s, (m02 + m20) / s)
    if m11 > m22:
        s = math.sqrt(1.0 + m11 - m00 - m22) * 2
        return ((m02 - m20) / s, (m01 + m10) / s, 0.25 * s, (m12 + m21) / s)
    s = math.sqrt(1.0 + m22 - m00 - m11) * 2
    return ((m10 - m01) / s, (m02 + m20) / s, (m12 + m21) / s, 0.25 * s)


# ---------------------------------------------------------------- easing
def _bezier(x1, y1, x2, y2):
    def f(u):
        lo, hi = 0.0, 1.0
        for _ in range(24):                     # solve x(s) = u by bisection
            s = (lo + hi) / 2
            x = 3 * (1 - s) ** 2 * s * x1 + 3 * (1 - s) * s * s * x2 + s ** 3
            if x < u: lo = s
            else: hi = s
        s = (lo + hi) / 2
        return 3 * (1 - s) ** 2 * s * y1 + 3 * (1 - s) * s * s * y2 + s ** 3
    return f


EASES = {
    "linear": lambda u: u,
    "in": lambda u: u * u,
    "out": lambda u: 1 - (1 - u) ** 2,
    "inout": lambda u: u * u * (3 - 2 * u),
    "soft": lambda u: u * u * u * (u * (u * 6 - 15) + 10),
    "ramp_in": lambda u: u ** 4,                 # slow, then very fast
    "ramp_out": lambda u: 1 - (1 - u) ** 4,      # very fast, then slow
    "snap": lambda u: 1 - 2 ** (-10 * u) if u < 1 else 1.0,
}


def ease(kind, u):
    u = clamp(u, 0.0, 1.0)
    if isinstance(kind, (list, tuple)) and len(kind) == 4:
        return _bezier(*kind)(u)
    if kind not in EASES:
        raise ValueError(f"unknown ease '{kind}', use one of {sorted(EASES)} or [x1, y1, x2, y2]")
    return EASES[kind](u)


# ---------------------------------------------------------------- lenses
LENS_SET = [10, 12, 14, 18, 24, 28, 35, 50, 65, 85, 100, 135, 200]   # 10 and 12: real ultra wides (full frame rectilinear), for worm's-eye and probe looks

SENSORS = {                       # width, height in mm
    "full_frame": (36.0, 24.0),
    "super35": (24.89, 18.66),
}
SENSOR_WORDS = {"full_frame": "full frame", "super35": "Super 35"}

ASPECTS = {"16:9": 16 / 9, "2.39:1": 2.39, "2.35:1": 2.35, "1.85:1": 1.85, "4:3": 4 / 3,
           "1:1": 1.0, "9:16": 9 / 16, "4:5": 4 / 5, "21:9": 21 / 9}


def aspect_value(a):
    if isinstance(a, (int, float)):
        return float(a)
    if a in ASPECTS:
        return ASPECTS[a]
    if ":" in a:
        w, h = a.split(":")
        return float(w) / float(h)
    raise ValueError(f"unknown aspect '{a}'")


def resolution(aspect, long_side=1280):
    """Even pixel size with the long side at long_side."""
    a = aspect_value(aspect)
    if a >= 1:
        w, h = long_side, long_side / a
    else:
        w, h = long_side * a, long_side
    even = lambda x: max(2, int(round(x / 2)) * 2)
    return even(w), even(h)


def fov(focal, sensor, aspect):
    """(horizontal, vertical) field of view in radians. Blender AUTO sensor fit:
    the sensor width covers the long side of the frame."""
    sw = SENSORS[sensor][0]
    a = aspect_value(aspect)
    if a >= 1:
        h = 2 * math.atan(sw / (2 * focal))
        v = 2 * math.atan(sw / a / (2 * focal))
    else:
        v = 2 * math.atan(sw / (2 * focal))
        h = 2 * math.atan(sw * a / (2 * focal))
    return h, v


def lens_words(focal, sensor="full_frame"):
    """Describe a focal length the way a prompt should say it."""
    eq = focal * 36.0 / SENSORS[sensor][0]      # full frame equivalent
    if eq < 16: look = "ultra wide angle, strong perspective stretch, deep focus"
    elif eq < 22: look = "very wide angle, exaggerated depth, deep focus"
    elif eq < 30: look = "wide angle, open perspective, background stays readable"
    elif eq < 42: look = "moderately wide, natural documentary perspective"
    elif eq < 58: look = "normal lens, natural perspective close to the human eye"
    elif eq < 75: look = "short telephoto, gentle compression, soft background"
    elif eq < 95: look = "portrait telephoto, compressed background, shallow depth of field"
    elif eq < 120: look = "telephoto, flat compressed perspective, shallow depth of field"
    elif eq < 170: look = "long telephoto, strongly compressed background, very shallow depth of field"
    else: look = "very long telephoto, stacked compressed planes, razor thin depth of field"
    mm = int(focal) if abs(focal - round(focal)) < 0.05 else round(focal, 1)
    return f"{mm} mm on {SENSOR_WORDS[sensor]}, {look}"
