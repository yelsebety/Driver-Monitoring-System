"""Makes the spoken alert clips (sounds/alerts/*.wav) with Windows' own speech voices.

Nothing to install and no internet needed: it uses Windows' built-in speech
engine (System.Speech) through PowerShell.

Run from the project root (Windows):

    python scripts/make_voice_alerts.py                  # default voice, English
    python scripts/make_voice_alerts.py --list-voices    # which voices this PC has
    python scripts/make_voice_alerts.py --voice "Microsoft Zira Desktop" --rate -1

Change the sentences in MESSAGES below if you like. To use your OWN voice (or
Egyptian Arabic), record WAV files with the same names into sounds/alerts/ instead.
Then try them:   python -m backend.core.alert_manager
"""

import argparse
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = PROJECT_ROOT / "sounds" / "alerts"

MESSAGES = {
    "drowsy.wav": "Wake up! Wake up! Please pull over and rest.",
    "phone.wav": "Put the phone down, and focus on the road.",
    "distracted.wav": "Eyes on the road, please.",
    "eating.wav": "Please don't eat while driving.",
    "drinking.wav": "Please don't drink while driving.",
    # announcements
    "not_responding.wav": "No response. Help has been requested.",
    "sos.wav": "Help has been requested.",
}


def powershell(script):
    result = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        sys.exit("PowerShell speech failed:\n" + (result.stderr or result.stdout).strip())
    return result.stdout


def quote(text):
    return "'" + text.replace("'", "''") + "'"        # PowerShell single-quoted string


def main():
    parser = argparse.ArgumentParser(description="Make the spoken alert clips.")
    parser.add_argument("--voice", help="Voice name (see --list-voices). Default: the Windows default voice")
    parser.add_argument("--rate", type=int, default=0, help="Speed from -10 (slow) to 10 (fast); default 0")
    parser.add_argument("--list-voices", action="store_true", help="Show the voices on this PC and stop")
    args = parser.parse_args()

    if sys.platform != "win32":
        sys.exit("This script uses Windows' speech voices: run it on Windows.")

    setup = ("Add-Type -AssemblyName System.Speech; "
             "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; ")

    if args.list_voices:
        print(powershell(setup + "$s.GetInstalledVoices() | ForEach-Object { "
                                 "$_.VoiceInfo.Name + '  (' + $_.VoiceInfo.Culture + ')' }"))
        return

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    script = setup + f"$s.Rate = {max(-10, min(10, args.rate))}; "
    if args.voice:
        script += f"$s.SelectVoice({quote(args.voice)}); "
    for name, text in MESSAGES.items():
        path = OUT_DIR / name
        script += (f"$s.SetOutputToWaveFile({quote(str(path))}); "
                   f"$s.Speak({quote(text)}); ")
    script += "$s.SetOutputToNull(); $s.Dispose()"
    powershell(script)

    for name, text in MESSAGES.items():
        print(f"  {OUT_DIR / name}  <- \"{text}\"")
    print("\nDone. Try them:  python -m backend.core.alert_manager")


if __name__ == "__main__":
    main()