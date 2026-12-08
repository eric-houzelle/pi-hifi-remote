"""Son du Raspberry : égaliseur EasyEffects, spectre en direct, format du DAC.

- EasyEffects tourne en service dans la session ; ses réglages en direct sont
  dans GSettings (dconf), qu'il surveille : les modifier ici change le son
  immédiatement. Les presets sont les fichiers ~/.config/easyeffects/output/*.json.
- Le spectre est calculé sur ce qui part vers le DAC (moniteur de sa sortie
  PipeWire, donc après l'égaliseur), seulement tant qu'un téléphone le regarde.
- Le format du DAC est lu dans /proc/asound (ce que la carte reçoit vraiment).
"""
import glob
import json
import os
import re
import subprocess
import threading
import time

import numpy as np
from gi.repository import Gio

EE_SCHEMA = "com.github.wwmm.easyeffects"
EE_OUTPUTS = "/com/github/wwmm/easyeffects/streamoutputs/"
PRESETS_DIR = os.path.expanduser("~/.config/easyeffects/output")
GAIN_MIN, GAIN_MAX = -12.0, 12.0
PREAMP_MIN, PREAMP_MAX = -24.0, 6.0


class SoundError(Exception):
    pass


def _clamp(v, lo, hi):
    return max(lo, min(hi, float(v)))


# --------------------------------------------------------------------------
# EasyEffects
# --------------------------------------------------------------------------
class EasyEffects:
    def __init__(self):
        self.lock = threading.Lock()

    @staticmethod
    def running():
        return subprocess.run(["pgrep", "-x", "easyeffects"], capture_output=True).returncode == 0

    def start(self):
        if self.running():
            return True
        runtime = os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
        sockets = sorted(glob.glob(os.path.join(runtime, "wayland-[0-9]")))
        if not sockets:
            raise SoundError("aucune session graphique : EasyEffects ne peut pas démarrer")
        subprocess.run(["systemd-run", "--user", "--quiet", "--collect",
                        f"--unit=easyeffects-{int(time.time())}",
                        f"--setenv=WAYLAND_DISPLAY={os.path.basename(sockets[0])}",
                        "easyeffects", "--gapplication-service"], check=True, timeout=10)
        for _ in range(20):
            if self.running():
                return True
            time.sleep(0.5)
        raise SoundError("EasyEffects n'a pas démarré")

    @staticmethod
    def _eq_path():
        """dconf path of the first equalizer of the output chain, or None."""
        plugins = Gio.Settings.new_with_path(EE_SCHEMA + ".streamoutputs", EE_OUTPUTS).get_strv("plugins")
        for p in plugins:
            if p.startswith("equalizer"):
                return f"{EE_OUTPUTS}equalizer/{p.partition('#')[2] or '0'}/"
        return None

    def _channels(self, path):
        schema = EE_SCHEMA + ".equalizer.channel"
        return [Gio.Settings.new_with_path(schema, path + side) for side in ("leftchannel/", "rightchannel/")]

    @staticmethod
    def presets():
        return sorted(os.path.splitext(os.path.basename(f))[0]
                      for f in glob.glob(os.path.join(PRESETS_DIR, "*.json")))

    def state(self):
        with self.lock:
            main = Gio.Settings.new(EE_SCHEMA)
            state = {
                "running": self.running(),
                "enabled": not main.get_boolean("bypass"),
                "preset": main.get_string("last-loaded-output-preset"),
                "presets": self.presets(),
                "eq": None,
            }
            path = self._eq_path()
            if path:
                eq = Gio.Settings.new_with_path(EE_SCHEMA + ".equalizer", path)
                left = self._channels(path)[0]
                n = eq.get_int("num-bands")
                state["eq"] = {
                    "preamp": eq.get_double("input-gain"),
                    "bands": [{"freq": left.get_double(f"band{i}-frequency"),
                               "gain": left.get_double(f"band{i}-gain")} for i in range(n)],
                }
            return state

    def set_enabled(self, enabled):
        with self.lock:
            main = Gio.Settings.new(EE_SCHEMA)
            main.set_boolean("bypass", not enabled)
            Gio.Settings.sync()

    def load_preset(self, name):
        if name not in self.presets():
            raise SoundError(f"preset inconnu : {name}")
        if not self.running():
            raise SoundError("EasyEffects ne tourne pas")
        subprocess.run(["easyeffects", "-l", name], check=True, timeout=10, capture_output=True)
        # EasyEffects applies the preset asynchronously (about 0.3 s): wait for it,
        # so that the state returned right after reflects the new preset.
        main = Gio.Settings.new(EE_SCHEMA)
        for _ in range(30):
            if main.get_string("last-loaded-output-preset") == name:
                return
            time.sleep(0.1)

    def _eq_or_fail(self):
        path = self._eq_path()
        if not path:
            raise SoundError("pas d'égaliseur dans le preset actif")
        return path

    def set_band(self, index, gain):
        with self.lock:
            path = self._eq_or_fail()
            n = Gio.Settings.new_with_path(EE_SCHEMA + ".equalizer", path).get_int("num-bands")
            if not 0 <= int(index) < n:
                raise SoundError(f"bande inconnue : {index}")
            for ch in self._channels(path):
                ch.set_double(f"band{int(index)}-gain", round(_clamp(gain, GAIN_MIN, GAIN_MAX), 1))
            Gio.Settings.sync()

    def set_preamp(self, value):
        with self.lock:
            eq = Gio.Settings.new_with_path(EE_SCHEMA + ".equalizer", self._eq_or_fail())
            eq.set_double("input-gain", round(_clamp(value, PREAMP_MIN, PREAMP_MAX), 1))
            Gio.Settings.sync()

    def flatten(self):
        with self.lock:
            path = self._eq_or_fail()
            n = Gio.Settings.new_with_path(EE_SCHEMA + ".equalizer", path).get_int("num-bands")
            for ch in self._channels(path):
                for i in range(n):
                    ch.set_double(f"band{i}-gain", 0.0)
            Gio.Settings.new_with_path(EE_SCHEMA + ".equalizer", path).set_double("input-gain", 0.0)
            Gio.Settings.sync()

    def save_preset(self, name):
        """Save the current equalizer as a preset, based on the active preset's file."""
        name = (name or "").strip()
        if not re.fullmatch(r"[\w][\w .\-()]{0,48}", name):
            raise SoundError("nom de preset invalide (lettres, chiffres, espaces, - _ . ( ))")
        state = self.state()
        if not state["eq"]:
            raise SoundError("pas d'égaliseur dans le preset actif")
        template = os.path.join(PRESETS_DIR, f"{state['preset']}.json")
        try:
            with open(template) as f:
                data = json.load(f)
        except (OSError, ValueError):
            raise SoundError("le preset actif n'a pas de fichier qui puisse servir de modèle")
        out = data.get("output", {})
        key = next((k for k in out if k.startswith("equalizer")), None)
        if not key:
            raise SoundError("le preset actif n'a pas d'égaliseur")
        eq = out[key]
        eq["input-gain"] = state["eq"]["preamp"]
        for side in ("left", "right"):
            for i, band in enumerate(state["eq"]["bands"]):
                if f"band{i}" in eq.get(side, {}):
                    eq[side][f"band{i}"]["gain"] = band["gain"]
        os.makedirs(PRESETS_DIR, exist_ok=True)
        tmp = os.path.join(PRESETS_DIR, f".{name}.json.tmp")
        with open(tmp, "w") as f:
            json.dump(data, f, indent=4, ensure_ascii=False)
        os.replace(tmp, os.path.join(PRESETS_DIR, f"{name}.json"))
        self.load_preset(name)


# --------------------------------------------------------------------------
# DAC
# --------------------------------------------------------------------------
def dac_sink():
    """PipeWire name of the hardware output (the one EasyEffects feeds), or None."""
    try:
        name = Gio.Settings.new_with_path(EE_SCHEMA + ".streamoutputs", EE_OUTPUTS).get_string("output-device")
    except Exception:
        name = ""
    return name or None


_BITS = {"S16_LE": 16, "S24_LE": 24, "S24_3LE": 24, "S32_LE": 32, "FLOAT_LE": 32}


def dac_format():
    """Format the sound card is actually fed with, or None when nothing plays."""
    for path in sorted(glob.glob("/proc/asound/card*/pcm*p/sub*/hw_params")):
        try:
            with open(path) as f:
                text = f.read()
        except OSError:
            continue
        if text.strip() == "closed":
            continue
        fmt = re.search(r"^format: (\S+)", text, re.M)
        rate = re.search(r"^rate: (\d+)", text, re.M)
        card_dir = path.split("/pcm")[0]
        try:
            with open(os.path.join(card_dir, "id")) as f:
                card = f.read().strip()
        except OSError:
            card = ""
        return {"card": card, "format": fmt.group(1) if fmt else None,
                "bits": _BITS.get(fmt.group(1)) if fmt else None,
                "rate": int(rate.group(1)) if rate else None}
    return None


# --------------------------------------------------------------------------
# Spectre
# --------------------------------------------------------------------------
class Spectrum:
    """Live spectrum of what goes to the DAC, computed only while watched.

    Sound is read in 10 ms pieces and a frame is computed on a fixed clock
    (30 per second), so frames leave at regular intervals. Two FFT sizes: a long
    one for the bass, where frequency resolution matters, and a short one for
    the rest, which then follows the music without smearing it over time.
    """
    RATE = 48000
    LONG, SHORT = 8192, 2048     # 170 ms / 43 ms windows; 5.9 Hz / 23 Hz per bin
    SPLIT_HZ = 250               # bands below use the long window
    READ_FRAMES = 480            # 10 ms of stereo float32 per read
    PERIOD = 1 / 30              # one frame every 33 ms
    BANDS = 48
    F_MIN, F_MAX = 25.0, 20000.0
    FLOOR = -100

    def __init__(self, sink_name):
        self.sink_name = sink_name
        self.cond = threading.Condition()
        self.watchers = 0
        self.frame = None
        self.seq = 0
        self.thread = None
        self.error = None
        edges = np.geomspace(self.F_MIN, self.F_MAX, self.BANDS + 1)
        self.centers = [round(float(np.sqrt(a * b))) for a, b in zip(edges[:-1], edges[1:])]
        self.split = next(i for i, c in enumerate(self.centers) if c >= self.SPLIT_HZ)
        self.ranges = {}
        for size in (self.LONG, self.SHORT):
            bins = np.round(edges * size / self.RATE).astype(int)
            bins = np.maximum.accumulate(np.maximum(bins, 1))
            for i in range(1, len(bins)):        # at least one FFT bin per band
                bins[i] = max(bins[i], bins[i - 1] + 1)
            window = np.hanning(size).astype(np.float32)
            self.ranges[size] = (list(zip(bins[:-1], bins[1:])), window, window.sum() / 2)

    def _ensure(self):
        if self.thread is None or not self.thread.is_alive():
            self.thread = threading.Thread(target=self._run, daemon=True)
            self.thread.start()

    def watch(self):
        with self.cond:
            self.watchers += 1
            self._ensure()

    def unwatch(self):
        with self.cond:
            self.watchers = max(0, self.watchers - 1)

    def next_frame(self, last_seq, timeout=5.0):
        with self.cond:
            self._ensure()
            self.cond.wait_for(lambda: self.seq != last_seq, timeout=timeout)
            return (self.frame, self.seq) if self.seq != last_seq else (None, last_seq)

    def _bands(self, buf, size, first, last):
        pairs, window, scale = self.ranges[size]
        mag = np.abs(np.fft.rfft(buf[-size:] * window)) / scale
        db = 20 * np.log10(np.maximum(mag, 1e-6))
        return [float(db[a:b].max()) for a, b in pairs[first:last]]

    def _run(self):
        target = self.sink_name()
        cmd = ["pw-record"] + (["--target", target] if target else []) + [
            "-P", "{ stream.capture.sink = true node.description = \"Spectre télécommande\" }",
            "--rate", str(self.RATE), "--channels", "2", "--format", "f32", "--raw", "-"]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        buf = np.zeros(self.LONG, dtype=np.float32)
        pending = b""
        peak = 0.0
        next_at = time.monotonic()
        try:
            while True:
                with self.cond:
                    if self.watchers == 0:
                        break
                data = proc.stdout.read1(self.READ_FRAMES * 8)
                if not data:
                    self.error = "capture du son interrompue"
                    break
                data = pending + data
                usable = len(data) // 8 * 8
                pending = data[usable:]
                if usable:
                    x = np.frombuffer(data[:usable], dtype="<f4").reshape(-1, 2)
                    peak = max(peak, float(np.max(np.abs(x))))
                    mono = x.mean(axis=1)
                    buf = np.roll(buf, -len(mono))
                    buf[-len(mono):] = mono
                now = time.monotonic()
                if now < next_at:
                    continue
                next_at = max(next_at + self.PERIOD, now - self.PERIOD)
                bands = (self._bands(buf, self.LONG, 0, self.split)
                         + self._bands(buf, self.SHORT, self.split, self.BANDS))
                frame = {
                    "t": round(now, 3),     # Pi clock: lets the page replay frames at their own pace
                    "bands": [int(min(6, max(self.FLOOR, round(v)))) for v in bands],
                    "peak": round(20 * np.log10(peak), 1) if peak > 1e-6 else self.FLOOR,
                }
                peak = 0.0
                with self.cond:
                    self.frame = frame
                    self.seq += 1
                    self.error = None
                    self.cond.notify_all()
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
