"""Audio alerts: a spoken message for each risky behavior, or beeps.

VOICE MODE (default)
    Plays sounds/alerts/<behavior>.wav, for example "Wake up! Wake up!" when the
    driver is drowsy or "Put the phone down" when they use the phone.
    Make the clips with:   python scripts/make_voice_alerts.py
    (Windows' own speech voices, no download), or replace them with your own
    recordings - any language - using the same file names.
    A missing clip falls back to beeps for that behavior.

BEEP MODE
    The original beeps (3 high beeps when drowsy, 2 for any distraction).

BROWSER MODE (the camera in My dashboard)
    Nothing is played here: the same timing rules decide WHICH clip should play,
    and it is stored in .to_play ("drowsy.wav", "beep:Drowsy", ...) for the
    browser to play. The server never needs a sound card.

TIMING
    - The same message repeats every repeat_seconds while the behavior lasts
      (never before the clip has finished).
    - A MORE dangerous behavior interrupts at once (drowsy > phone >
      distracted > eating / drinking); a less dangerous one waits until the
      current message has finished.
    - Clips play in the background, so the camera never freezes while speaking.
"""

import time
import wave
from pathlib import Path

try:
    import winsound  # Built-in Windows sound module (no external pip install needed)
except ImportError:  # not Windows (e.g. a Linux server): only browser mode makes sound
    winsound = None

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# behavior -> clip file name (sounds/alerts/...)
CLIPS = {
    "Drowsy": "drowsy.wav",
    "Using Phone": "phone.wav",
    "Distracted": "distracted.wav",
    "Eating": "eating.wav",
    "Drinking": "drinking.wav",
}

# Announcements, played at once whatever else is playing (see announce())
ANNOUNCEMENTS = {
    "not_responding": "not_responding.wav",   # "No response. Help has been requested."
    "sos": "sos.wav",                         # "Help has been requested."
}

# Same order of danger as the driving score weights
PRIORITY = {"Drowsy": 3.0, "Using Phone": 2.0, "Distracted": 1.5, "Eating": 1.0, "Drinking": 1.0}


class AlertManager:
    """Plays an alert for the current behavior, without repeating it too often."""

    def __init__(self, sound_enabled=True, cooldown_seconds=3.0, mode="voice",
                 voices_dir="sounds/alerts", repeat_seconds=5.0):
        self.sound_enabled = sound_enabled
        self.cooldown_seconds = cooldown_seconds      # beep mode
        self.mode = mode
        self.repeat_seconds = repeat_seconds          # voice mode: same message again after ...
        self.voices_dir = PROJECT_ROOT / voices_dir

        self._last_alert_time = -1e9
        self._last_key = None
        self._quiet_until = -1e9                      # an announcement is playing until ...
        self._clip_seconds = {}                       # behavior -> length of its clip
        self.to_play = None                           # browser mode: the clip to play now

        if self.mode in ("voice", "browser"):
            for behavior, name in CLIPS.items():
                length = self._wav_length(self.voices_dir / name)
                if length is not None:
                    self._clip_seconds[behavior] = length
            missing = [b for b in CLIPS if b not in self._clip_seconds]
            if missing and self.sound_enabled:
                print(f"[ALERT] No voice clip for: {', '.join(missing)} -> beeps for these. "
                      "Make the clips with: python scripts/make_voice_alerts.py")

    # ------------------------------------------------------------------

    def take_clip(self):
        """Browser mode: the clip to play since the last call (or None)."""
        clip, self.to_play = self.to_play, None
        return clip

    def trigger(self, state, behavior=None):
        """state: Normal / Drowsy / Distracted (the classifier's state).
        behavior: the precise behavior (Using Phone, Eating, ...), if known.
        Returns True when an alert was played (or would be, with sound off)."""
        if state == "Normal":
            return False

        key = behavior if behavior in CLIPS else state
        now = time.monotonic()
        if now < self._quiet_until:
            return False

        if self.mode in ("voice", "browser"):
            if not self._voice_due(key, now):
                return False
        elif now - self._last_alert_time < self.cooldown_seconds:
            return False

        self._last_alert_time = now
        self._last_key = key
        self._play(key)
        return True

    # ------------------------------------------------------------------

    def _voice_due(self, key, now):
        elapsed = now - self._last_alert_time
        last = self._last_key
        if last is None:
            return True
        still_speaking = elapsed < self._clip_seconds.get(last, 0.6) + 0.3
        if PRIORITY.get(key, 0) > PRIORITY.get(last, 0):
            return True                                   # more dangerous: interrupt
        if key == last:
            return elapsed >= max(self.repeat_seconds, self._clip_seconds.get(key, 0.0) + 0.5)
        return not still_speaking                         # other behavior: after the current clip

    def _play(self, key):
        if not self.sound_enabled:
            return
        if self.mode == "browser":
            self.to_play = CLIPS[key] if key in self._clip_seconds else f"beep:{key}"
            return
        try:
            if self.mode == "voice" and key in self._clip_seconds:
                # SND_ASYNC: returns at once; a new clip stops the previous one
                winsound.PlaySound(str(self.voices_dir / CLIPS[key]),
                                   winsound.SND_FILENAME | winsound.SND_ASYNC)
            else:
                self._beep(key)
        except Exception as e:
            print(f"Audio alert error: {e}")

    def announce(self, name):
        """Plays an announcement (e.g. 'not_responding') at once. Long beeps if the
        clip is missing. Alerts wait until it has finished."""
        if not self.sound_enabled:
            return
        path = self.voices_dir / ANNOUNCEMENTS.get(name, "")
        length = self._wav_length(path) if name in ANNOUNCEMENTS else None
        if self.mode == "browser":
            self.to_play = ANNOUNCEMENTS[name] if length is not None else "beep:announce"
            self._quiet_until = time.monotonic() + (length or 1.5) + 0.3
            return
        try:
            if self.mode == "voice" and length is not None:
                winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC)
            else:
                for _ in range(3):
                    winsound.Beep(1000, 400)
                    time.sleep(0.1)
                length = 1.5
        except Exception as e:
            print(f"Audio alert error: {e}")
            return
        # alerts must not cut the announcement off
        self._quiet_until = time.monotonic() + length + 0.3

    @staticmethod
    def _beep(key):
        if key == "Drowsy":
            # High-priority urgent alarm: 3 rapid high-pitched beeps
            for _ in range(3):
                winsound.Beep(2500, 150)
                time.sleep(0.05)
        else:
            # Warning alarm: 2 moderate beeps
            for _ in range(2):
                winsound.Beep(1500, 200)
                time.sleep(0.08)

    @staticmethod
    def _wav_length(path):
        try:
            with wave.open(str(path), "rb") as w:
                return w.getnframes() / float(w.getframerate())
        except (FileNotFoundError, wave.Error, EOFError):
            return None


if __name__ == "__main__":
    # Plays every message once:   python -m backend.core.alert_manager
    manager = AlertManager()
    for behavior in CLIPS:
        state = "Drowsy" if behavior == "Drowsy" else "Distracted"
        print(f"Playing: {behavior}")
        manager._last_key = None
        manager.trigger(state, behavior)
        time.sleep(manager._clip_seconds.get(behavior, 1.0) + 0.5)
    print("Done.")