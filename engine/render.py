#!/usr/bin/env python3
"""ReelForge -- a tiny, config-driven kinetic-typography reel engine.

Turns a small JSON script into a vertical 1080x1920 MP4 using only
Pillow + numpy + ffmpeg. No GPU, no browser, no paid APIs: it is built to
run on a standard GitHub-hosted runner, for free.

    python engine/render.py                          # reel.json -> reelforge-reel.mp4
    python engine/render.py --out build/reel.mp4     # custom output path
    python engine/render.py --preview 0,90,240 --preview-dir frames
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = os.path.dirname(os.path.abspath(__file__))
FONT_DIR = os.path.join(ROOT, "fonts")

FONT_FILES = {
    "display": "Anton-Regular.ttf",
    "mono": "IBMPlexMono-Regular.ttf",
    "mono_medium": "IBMPlexMono-Medium.ttf",
    "mono_bold": "IBMPlexMono-Bold.ttf",
}

_FONTS = {}


def font(kind, size):
    key = (kind, int(round(size)))
    if key not in _FONTS:
        path = os.path.join(FONT_DIR, FONT_FILES[kind])
        if not os.path.exists(path):
            sys.exit("missing font: %s" % path)
        _FONTS[key] = ImageFont.truetype(path, int(round(size)))
    return _FONTS[key]


def rgb(value):
    v = str(value).strip().lstrip("#")
    if len(v) == 3:
        v = "".join(c * 2 for c in v)
    return tuple(int(v[i:i + 2], 16) for i in (0, 2, 4))


def clamp(x, lo=0.0, hi=1.0):
    return lo if x < lo else hi if x > hi else x


def ease_out_cubic(t):
    t = clamp(t)
    return 1.0 - (1.0 - t) ** 3


def ease_out_quint(t):
    t = clamp(t)
    return 1.0 - (1.0 - t) ** 5


def alpha_lut(alpha):
    """256-entry lookup table that scales an alpha channel in one C pass."""
    a = int(round(clamp(alpha) * 255))
    if a >= 255:
        return bytes(range(256))
    return bytes((v * a) // 255 for v in range(256))


def make_layer(text, f, color):
    """Rasterise one line of type into an RGB image + alpha mask pair."""
    probe = ImageDraw.Draw(Image.new("L", (8, 8)))
    bbox = probe.textbbox((0, 0), text, font=f, anchor="la")
    pad = int(f.size * 0.45) + 12
    w = max(1, bbox[2] - bbox[0])
    h = max(1, bbox[3] - bbox[1])
    img = Image.new("RGBA", (w + 2 * pad, h + 2 * pad), (0, 0, 0, 0))
    ImageDraw.Draw(img).text(
        (pad - bbox[0], pad - bbox[1]), text, font=f, fill=tuple(color) + (255,), anchor="la"
    )
    return {
        "rgb": img.convert("RGB"),
        "alpha": img.getchannel("A"),
        "w": w,
        "h": h,
        "pad": pad,
    }


class Renderer:
    def __init__(self, cfg):
        self.cfg = cfg
        vid = cfg.get("video", {})
        self.W = int(vid.get("width", 1080))
        self.H = int(vid.get("height", 1920))
        self.fps = int(vid.get("fps", 30))
        pal = cfg["palette"]
        self.bg = rgb(pal["bg"])
        self.ink = rgb(pal.get("ink", "#0A0A0B"))
        self.text = rgb(pal.get("text", "#F5F1E8"))
        self.dim = rgb(pal.get("dim", "#8A8A8F"))
        self.accent = rgb(pal.get("accent", "#C8FF3D"))
        self.accent2 = rgb(pal.get("accent2", "#FF5C35"))
        self.margin = int(round(self.W * 0.059))
        self.maxw = self.W - 2 * self.margin
        self.orb_mask = self._orb_mask()
        self.orb_lime = self._orb(self.accent, 900, 0.15)
        self.orb_orange = self._orb(self.accent2, 700, 0.10)
        self.scenes = [self._scene(s, i) for i, s in enumerate(cfg["scenes"])]
        self.total = sum(s["frames"] for s in self.scenes)
        self.bg_img = self._background()

    # -- assets ---------------------------------------------------------
    def _orb_mask(self):
        n = 320
        yy, xx = np.mgrid[0:n, 0:n].astype(np.float32)
        r = np.sqrt((xx - n / 2.0) ** 2 + (yy - n / 2.0) ** 2) / (n / 2.0)
        a = np.clip(1.0 - r, 0.0, 1.0) ** 2.3
        return Image.fromarray((a * 255.0).astype(np.uint8), "L")

    def _orb(self, color, size, strength):
        mask = self.orb_mask.resize((size, size), Image.BILINEAR).point(alpha_lut(strength))
        return (Image.new("RGB", (size, size), color), mask)

    def _background(self):
        W, H = self.W, self.H
        top = np.array(self.bg, dtype=np.float32)
        bottom = np.clip(top + 9.0, 0.0, 255.0)
        y = np.linspace(0.0, 1.0, H, dtype=np.float32)[:, None, None]
        grad = top[None, None, :] * (1.0 - y) + bottom[None, None, :] * y
        arr = np.repeat(grad, W, axis=1)
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        d = np.sqrt(((xx - W * 0.5) / (W * 0.78)) ** 2 + ((yy - H * 0.46) / (H * 0.66)) ** 2)
        vig = np.clip(1.0 - 0.60 * np.clip(d - 0.55, 0.0, None) ** 1.4, 0.0, 1.0)[..., None]
        arr = arr * vig
        rng = np.random.default_rng(7)
        arr = np.clip(arr + rng.normal(0.0, 4.0, (H, W, 1)).astype(np.float32), 0.0, 255.0)
        return Image.fromarray(arr.astype(np.uint8), "RGB")

    # -- scenes ---------------------------------------------------------
    def _fit(self, text, pref):
        pref = max(60.0, float(pref))
        f = font("display", pref)
        w = f.getlength(text)
        if w <= self.maxw or w <= 0:
            return int(round(pref))
        return int(round(pref * self.maxw / w))

    def _scene(self, sc, index):
        dur = float(sc.get("duration", 3.2))
        frames = max(1, int(round(dur * self.fps)))
        accent = self.accent2 if sc.get("accent_color") == "accent2" else self.accent
        pref = float(sc.get("size", 300))
        gap = float(sc.get("leading", 1.0))
        stagger = float(sc.get("stagger", 0.085))
        lead = float(sc.get("lead_in", 0.16))

        entries = []
        for raw in sc.get("lines", []):
            if isinstance(raw, str):
                raw = {"text": raw}
            text = str(raw.get("text", "")).upper()
            if not text:
                continue
            is_acc = bool(raw.get("accent", False))
            size = self._fit(text, pref * float(raw.get("scale", 1.0)))
            f = font("display", size)
            color = self.ink if is_acc else (self.dim if raw.get("dim") else self.text)
            layer = make_layer(text, f, color)
            if not is_acc:
                blur = max(4.0, size * 0.10)
                layer["glow"] = layer["alpha"].filter(ImageFilter.GaussianBlur(blur))
                layer["glow_rgb"] = Image.new("RGB", layer["rgb"].size, self.text)
            entries.append({"size": size, "accent": is_acc, "layer": layer})

        if not entries:
            sys.exit("scene %d has no lines" % (index + 1))

        total_h = sum(e["size"] * gap for e in entries)
        cursor = self.H * 0.5 - total_h / 2.0 + float(sc.get("offset", 0.0)) * self.H
        for i, e in enumerate(entries):
            slot = e["size"] * gap
            e["x"] = self.margin
            e["y"] = cursor + (slot - e["layer"]["h"]) / 2.0
            e["delay"] = lead + stagger * i
            cursor += slot

        kicker = None
        ktext = str(sc.get("kicker", "")).upper()
        if ktext:
            kf = font("mono_bold", self.W * 0.0255)
            kicker = make_layer(ktext, kf, self.dim)
            kicker["x"] = self.margin
            kicker["y"] = max(self.H * 0.115, cursor - total_h - kicker["h"] - self.H * 0.045)

        ghost = None
        gtext = "%02d" % (index + 1)
        gf = font("display", self.W * 0.62)
        ghost = make_layer(gtext, gf, tuple(int(c * 0.10 + b * 0.90) for c, b in zip(self.text, self.bg)))
        ghost["x"] = self.W - ghost["w"] * 0.80
        ghost["y"] = self.H * 0.985 - ghost["h"]

        return {
            "index": index,
            "frames": frames,
            "dur": frames / float(self.fps),
            "accent": accent,
            "entries": entries,
            "kicker": kicker,
            "ghost": ghost,
        }

    # -- frame ----------------------------------------------------------
    def _locate(self, t):
        acc = 0.0
        for sc in self.scenes:
            if t < acc + sc["dur"] or sc is self.scenes[-1]:
                return sc, t - acc
            acc += sc["dur"]
        return self.scenes[-1], 0.0

    def frame(self, idx):
        t = idx / float(self.fps)
        sc, local = self._locate(t)
        img = self.bg_img.copy()

        # drifting colour orbs
        ax = self.W * 0.52 + math.sin(t * 0.31 + 0.4) * self.W * 0.46
        ay = self.H * 0.28 + math.cos(t * 0.24) * self.H * 0.22
        img.paste(self.orb_lime[0], (int(ax - 450), int(ay - 450)), self.orb_lime[1])
        bx = self.W * 0.30 + math.cos(t * 0.21 + 1.7) * self.W * 0.40
        by = self.H * 0.72 + math.sin(t * 0.27 + 0.9) * self.H * 0.16
        img.paste(self.orb_orange[0], (int(bx - 350), int(by - 350)), self.orb_orange[1])

        d = ImageDraw.Draw(img)
        drift = int(round(11.0 * clamp(local / max(0.1, sc["dur"]))))

        g = sc["ghost"]
        if g is not None:
            gy = int(g["y"] - g["pad"] - 8.0 * math.sin(local * 0.55))
            img.paste(g["rgb"], (int(g["x"] - g["pad"]), gy), g["alpha"])

        k = sc["kicker"]
        if k is not None:
            kp = ease_out_quint(local / 0.45)
            ky = int(k["y"] + (1.0 - kp) * 26 - drift * 0.5)
            img.paste(k["rgb"], (int(k["x"] - k["pad"]), ky - k["pad"]), k["alpha"].point(alpha_lut(kp)))

        for e in sc["entries"]:
            lt = local - e["delay"]
            if lt <= 0.0:
                continue
            a = ease_out_quint(lt / 0.55)
            L = e["layer"]
            x = int(e["x"])
            y = int(e["y"] + (1.0 - a) * self.H * 0.042 - drift)
            if e["accent"]:
                bp = ease_out_cubic((lt - 0.10) / 0.34)
                if bp > 0.0:
                    bx0 = x - int(e["size"] * 0.07)
                    bx1 = x + L["w"] + int(e["size"] * 0.11)
                    by0 = y - int(L["h"] * 0.03)
                    by1 = y + int(L["h"] * 1.03)
                    d.rectangle([bx0, by0, bx0 + int((bx1 - bx0) * bp), by1], fill=sc["accent"])
            elif "glow" in L:
                img.paste(
                    L["glow_rgb"],
                    (x - L["pad"], y - L["pad"]),
                    L["glow"].point(alpha_lut(0.22 * a)),
                )
            img.paste(L["rgb"], (x - L["pad"], y - L["pad"]), L["alpha"].point(alpha_lut(a)))

        self._chrome(img, d, idx, sc)
        return img

    def _chrome(self, img, d, idx, sc):
        m = self.margin
        sq = int(self.W * 0.017)
        y0 = int(self.H * 0.052)
        d.rectangle([m, y0, m + sq, y0 + sq], fill=self.accent)
        d.text(
            (m + sq + int(sq * 0.85), y0 + sq // 2),
            str(self.cfg.get("brand", "REELFORGE")).upper(),
            font=font("mono_bold", self.W * 0.0255),
            fill=self.text,
            anchor="lm",
        )
        d.text(
            (self.W - m, y0 + sq // 2),
            "%02d / %02d" % (sc["index"] + 1, len(self.scenes)),
            font=font("mono_medium", self.W * 0.0235),
            fill=self.dim,
            anchor="rm",
        )
        ff = font("mono", self.W * 0.0205)
        fy = int(self.H * 0.948)
        d.text((m, fy), str(self.cfg.get("tagline", "")).upper(), font=ff, fill=self.dim, anchor="ls")
        d.text((self.W - m, fy), str(self.cfg.get("handle", "")), font=ff, fill=self.dim, anchor="rs")
        bh = max(2, int(round(self.H * 0.0023)))
        p = idx / float(max(1, self.total - 1))
        d.rectangle([0, self.H - bh, int(self.W * p), self.H], fill=self.accent)


def synth_audio(cfg, r, path, sr=48000):
    """Build a royalty-free soundtrack from scratch: drone + scene hits.

    Everything is generated with numpy, so the repo ships no audio assets and
    owes nothing to anyone.
    """
    n = int(round(r.total / float(r.fps) * sr)) + sr // 2
    t = np.arange(n, dtype=np.float32) / sr
    rng = np.random.default_rng(11)

    # slow minor drone (A1 / E2 / C3) with gentle amplitude breathing
    left = np.zeros(n, dtype=np.float32)
    for freq, amp, det in ((55.0, 0.55, 0.4), (82.41, 0.30, -0.7), (130.81, 0.16, 0.9)):
        lfo = 1.0 + 0.22 * np.sin(2 * np.pi * (0.07 + det * 0.02) * t + det)
        left += (amp * lfo * np.sin(2 * np.pi * freq * t)).astype(np.float32)
    # soft low-pass: running average keeps it warm and non-harsh
    k = 96
    kernel = np.ones(k, dtype=np.float32) / k
    left = np.convolve(left, kernel, mode="same").astype(np.float32)

    # airy noise bed, band-limited by the same smoothing
    air = rng.normal(0.0, 1.0, n).astype(np.float32)
    air = np.convolve(air, np.ones(320, dtype=np.float32) / 320.0, mode="same").astype(np.float32)
    air *= 0.9
    left = left * 0.55 + air

    # one impact per scene cut + a soft blip per line reveal
    def add_hit(at, strength=1.0, pitch=1.0):
        i0 = int(at * sr)
        dur = int(0.9 * sr)
        if i0 >= n:
            return
        m = min(dur, n - i0)
        tt = np.arange(m, dtype=np.float32) / sr
        env = np.exp(-tt * 6.5).astype(np.float32)
        body = np.sin(2 * np.pi * 62.0 * pitch * tt * (1.0 + 0.5 * np.exp(-tt * 22.0)))
        click = rng.normal(0.0, 1.0, m).astype(np.float32) * np.exp(-tt * 90.0)
        hit = (body * env * 0.85 + click * 0.35) * strength
        left[i0:i0 + m] += hit.astype(np.float32)

    cursor = 0.0
    for sc in r.scenes:
        add_hit(cursor, 1.0, 1.0)
        for e in sc["entries"]:
            add_hit(cursor + e["delay"] + 0.10, 0.16, 1.6)
        cursor += sc["dur"]
    add_hit(cursor - 0.05, 0.7, 0.8)

    # gentle fade in / out
    fade = int(0.35 * sr)
    if n > 2 * fade:
        left[:fade] *= np.linspace(0.0, 1.0, fade, dtype=np.float32)
        left[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)

    peak = float(np.max(np.abs(left))) or 1.0
    left = (left / peak * 0.88).astype(np.float32)
    # widen: tiny haas delay on the right channel
    delay = int(0.011 * sr)
    right = np.concatenate([np.zeros(delay, dtype=np.float32), left[:-delay]])
    stereo = np.stack([left, right], axis=1)
    pcm = np.clip(stereo * 32767.0, -32768, 32767).astype("<i2")

    import wave
    with wave.open(path, "wb") as fh:
        fh.setnchannels(2)
        fh.setsampwidth(2)
        fh.setframerate(sr)
        fh.writeframes(pcm.tobytes())
    return path


def build_ffmpeg_cmd(args, cfg, r):
    ffmpeg = args.ffmpeg or shutil.which("ffmpeg")
    if not ffmpeg:
        sys.exit("ffmpeg not found. Install it or pass --ffmpeg /path/to/ffmpeg")
    cmd = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-f", "rawvideo", "-pix_fmt", "rgb24",
        "-s", "%dx%d" % (r.W, r.H), "-r", str(r.fps), "-i", "-",
    ]
    audio = cfg.get("audio")
    if audio == "synth":
        audio = os.path.join(tempfile.mkdtemp(prefix="reelforge-audio-"), "bed.wav")
        synth_audio(cfg, r, audio)
        print("synth: wrote %s" % audio)
    if audio:
        if not os.path.isabs(audio):
            audio = os.path.join(os.path.dirname(args.config), audio)
        if os.path.exists(audio):
            cmd += ["-i", audio]
        else:
            print("audio not found, falling back to silence: %s" % audio)
            audio = None
    if not audio:
        cmd += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]
    cmd += [
        "-map", "0:v:0", "-map", "1:a:0", "-shortest",
        "-c:v", "libx264", "-preset", args.preset, "-crf", str(args.crf),
        "-pix_fmt", "yuv420p", "-profile:v", "high", "-level", "4.1",
        "-x264-params", "keyint=%d:min-keyint=%d" % (r.fps * 2, r.fps),
        "-c:a", "aac", "-b:a", "128k", "-ar", "48000",
        "-movflags", "+faststart",
        "-metadata", "title=%s" % str(cfg.get("brand", "ReelForge")),
    ]
    if not audio:
        cmd += ["-af", "volume=0"]
    cmd += [args.out]
    return cmd


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Render a kinetic-typography reel from a JSON script.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--config", default=os.path.join(ROOT, "reel.json"))
    ap.add_argument("--out", default="reelforge-reel.mp4")
    ap.add_argument("--ffmpeg", default=None)
    ap.add_argument("--crf", type=int, default=19)
    ap.add_argument("--preset", default="medium")
    ap.add_argument("--preview", default=None, help="comma separated frame numbers -> PNG")
    ap.add_argument("--preview-dir", default="preview")
    ap.add_argument("--preview-width", type=int, default=540)
    ap.add_argument("--limit", type=int, default=0, help="only render the first N frames")
    args = ap.parse_args(argv)

    with open(args.config, "r", encoding="utf-8") as fh:
        cfg = json.load(fh)

    t0 = time.time()
    r = Renderer(cfg)
    print(
        "reelforge: %dx%d @ %dfps | %d scenes | %d frames | %.2fs"
        % (r.W, r.H, r.fps, len(r.scenes), r.total, r.total / float(r.fps))
    )

    if args.preview:
        os.makedirs(args.preview_dir, exist_ok=True)
        for chunk in args.preview.split(","):
            idx = int(chunk)
            img = r.frame(idx)
            if args.preview_width and args.preview_width < r.W:
                h = int(round(args.preview_width * r.H / float(r.W)))
                img = img.resize((args.preview_width, h), Image.LANCZOS)
            path = os.path.join(args.preview_dir, "frame_%05d.png" % idx)
            img.save(path)
            print("wrote %s" % path)
        print("preview done in %.2fs" % (time.time() - t0))
        return 0

    out_dir = os.path.dirname(os.path.abspath(args.out))
    os.makedirs(out_dir, exist_ok=True)
    cmd = build_ffmpeg_cmd(args, cfg, r)
    print("ffmpeg: %s" % " ".join(cmd[:-1]))
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    total = args.limit if args.limit else r.total
    try:
        for i in range(total):
            proc.stdin.write(r.frame(i).tobytes())
            if i % 30 == 0 or i == total - 1:
                pct = 100.0 * (i + 1) / total
                el = time.time() - t0
                print("  frame %4d/%d  %5.1f%%  %5.1fs elapsed" % (i + 1, total, pct, el), flush=True)
    finally:
        try:
            proc.stdin.close()
        except Exception:
            pass
    code = proc.wait()
    if code != 0:
        sys.exit("ffmpeg failed with exit code %d" % code)
    size = os.path.getsize(args.out) if os.path.exists(args.out) else 0
    print(
        "done: %s (%.2f MB) in %.1fs  [%.1f ms/frame]"
        % (args.out, size / 1048576.0, time.time() - t0, 1000.0 * (time.time() - t0) / max(1, total))
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
