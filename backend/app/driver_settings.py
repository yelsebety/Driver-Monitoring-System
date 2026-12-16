"""Each driver's own detection settings.

config.yaml has ONE set of rules for everyone, for example "eyes closed when the
EAR is below 0.21". That is wrong for some people: a driver whose eyes are
naturally narrow (common in East Asian drivers, for example) can have an EAR of
0.20 with the eyes fully OPEN, and would be called Drowsy all the time.

So the admin can give a driver their own values. Only the values the admin
changed are stored (drivers.detection_settings, JSON); every other value still
comes from config.yaml, so changing config.yaml still changes everybody who has
no own value.

Used by:
    GET / PUT /drivers/{id}/settings     (backend/app/routers/drivers.py)
    the camera in My dashboard           (backend/app/live_camera.py -> FrameProcessor)
"""

from backend.core.camera import load_config

# key -> (where it is in config.yaml, smallest, largest, what it means)
SETTINGS = {
    "ear_threshold": (("ear", "threshold"), 0.10, 0.40,
                      "Eyes count as closed below this EAR. Lower it for naturally narrow eyes."),
    "drowsy_seconds": (("ear", "drowsy_seconds"), 0.5, 10.0,
                       "Seconds with closed eyes before Drowsy."),
    "yaw_threshold": (("head_pose", "yaw_threshold"), 10.0, 60.0,
                      "Degrees the head may turn left / right before it counts as Side."),
    "pitch_down_threshold": (("head_pose", "pitch_down_threshold"), 5.0, 45.0,
                             "Degrees the head may tilt down before it counts as Down."),
    "away_seconds": (("behavior_classifier", "away_seconds"), 0.5, 10.0,
                     "Seconds with the head turned away before Distracted."),
    "object_use_seconds": (("behavior_classifier", "object_use_seconds"), 0.5, 10.0,
                           "Seconds holding a phone / cup / food before it counts."),
}


def defaults(cfg: dict | None = None) -> dict:
    """The values from config.yaml (the same for every driver)."""
    cfg = cfg or load_config()
    out = {}
    for key, ((section, name), *_rest) in SETTINGS.items():
        out[key] = float(cfg[section][name])
    return out


def clean(custom: dict | None) -> dict:
    """Only known keys with a number inside the allowed range (anything else is dropped)."""
    out = {}
    for key, value in (custom or {}).items():
        if key not in SETTINGS or value is None:
            continue
        _path, low, high, _help = SETTINGS[key]
        try:
            value = float(value)
        except (TypeError, ValueError):
            continue
        if low <= value <= high:
            out[key] = value
    return out


def effective(custom: dict | None, cfg: dict | None = None) -> dict:
    """What the camera really uses for this driver: config.yaml + their own values."""
    values = defaults(cfg)
    values.update(clean(custom))
    return values


def apply_to_config(cfg: dict, custom: dict | None) -> dict:
    """A copy of config.yaml with this driver's own values written in, so the
    detection code (which reads the config) needs no other change."""
    import copy

    out = copy.deepcopy(cfg)
    for key, value in clean(custom).items():
        (section, name), *_rest = SETTINGS[key]
        out[section][name] = value
        # the behavior classifier keeps its own copy of the eye rule
        if key in ("ear_threshold", "drowsy_seconds"):
            out["behavior_classifier"][key] = value
    return out
