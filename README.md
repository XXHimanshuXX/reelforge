# ReelForge

**Cloud-rendered kinetic reels. Free forever. Nothing runs on your computer.**

ReelForge turns a small JSON file into a polished vertical reel:

```
engine/reel.json  ->  GitHub Actions (ubuntu-latest)  ->  1080x1920 / 30fps / H.264 + AAC MP4
```

You press one button in a browser. GitHub's machine does the rendering, encodes the
MP4, and hands it back as a download. Your laptop stays cold, your GPU stays idle,
and your wallet stays shut.

The reel in `reel.json` is a manifesto that describes itself: it was rendered on a
GitHub-hosted runner, not on the machine that displays it.

---

## Why this exists

Most "free" video tools are free until you export, then they want a card, a login,
a watermark, or a 4 GB GPU. ReelForge has no export wall because there is nothing to
sell: the renderer is ~500 lines of Python and the compute belongs to GitHub.

Three rules it is built around:

1. **Free, long term.** Public repo + standard GitHub-hosted runners. Per GitHub's
   billing docs, standard runners on public repositories are free and do not consume
   included minutes. MIT-licensed code, OFL-licensed fonts, zero paid services, zero
   API keys.
2. **Nothing local.** No install, no ffmpeg on your machine, no GPU, no Node, no
   browser extension. The only requirement is a GitHub account and a browser.
3. **It should actually look good.** Huge Anton display type, IBM Plex Mono labels,
   staggered reveals, highlight bars, drifting light, film grain, progress bar.

---

## Make your own reel in 4 steps (all in the browser)

1. Open the repo and go to **Actions -> Render reel -> Run workflow -> Run workflow**.
2. Wait under a minute. Measured on the first real run: 42 s end-to-end, of which
   17.4 s was the actual 546-frame render. It then uploads an artifact and refreshes the release.
3. Download the MP4 from **Releases -> Latest cloud-rendered reel**, or from the run's
   **Artifacts** section.
4. Want different words? Open `engine/reel.json` on github.com, hit the pencil icon,
   change the text, commit. That push re-renders automatically.

No clone. No terminal. No dependencies to install.

---

## Editing `engine/reel.json`

```json
{
  "brand": "REELFORGE",
  "tagline": "MAKE LOUD THINGS. KEEP YOUR PC COLD.",
  "handle": "GITHUB.COM/YOU/REELFORGE",
  "palette": {
    "bg": "#0B0B0C",
    "text": "#F5F1E8",
    "dim": "#7E7E86",
    "accent": "#C8FF3D",
    "accent2": "#FF5C35"
  },
  "video": { "width": 1080, "height": 1920, "fps": 30 },
  "audio": "synth",
  "scenes": [
    {
      "kicker": "A CLOUD-RENDERED MANIFESTO",
      "duration": 3.0,
      "size": 300,
      "leading": 0.94,
      "stagger": 0.1,
      "lines": ["MAKE", "LOUD", "THINGS."]
    }
  ]
}
```

| Field | What it does |
| --- | --- |
| `brand`, `tagline`, `handle` | The three chrome labels (top-left chip, bottom row). |
| `palette` | Six colors. `accent` is used for highlight bars, `accent2` for the second light orb. |
| `video` | Canvas size and frame rate. Keep 1080x1920 / 30 unless you know why not. |
| `audio` | `"synth"` builds a royalty-free bed from scratch, `null` for silence, or a path to your own audio file in the repo. |
| `scenes[].kicker` | Small mono label above the type. |
| `scenes[].duration` | Seconds for the scene. |
| `scenes[].size` | Preferred display size in px. Long lines auto-shrink to fit the safe width. |
| `scenes[].leading` | Line spacing multiplier. `0.94` is tight and loud, `1.05` is calmer. |
| `scenes[].stagger` | Delay between line reveals, in seconds. |
| `scenes[].lines` | Array of strings, or objects like `{"text": "...", "accent": true}` for a highlight bar. |

Colors, copy, timing and scene count are all yours. Nothing is hardcoded in the renderer.

---

## What it actually produces

Measured from a real GitHub Actions run of this repo:

| Property | Value |
| --- | --- |
| Resolution | 1080 x 1920 (9:16) |
| Frame rate | 30 fps, constant |
| Video | H.264 High profile, `yuv420p`, `+faststart` |
| Audio | AAC-LC, 48 kHz stereo, synthesized (no third-party samples) |
| Duration | ~18 s (6 scenes, editable) |
| Watermark | None |
| Render time | 17.4 s measured on a standard `ubuntu-latest` runner (42 s whole workflow) |
| Cost | 0 |

---

## Cost, limits, and the honest fine print

- Free depends on one policy: **standard GitHub-hosted runners on public repos**.
  GitHub documents that these are free and consume no included minutes
  ([billing docs](https://docs.github.com/en/billing/concepts/product-billing/github-actions)).
  ReelForge deliberately uses only `ubuntu-latest` and never larger runners.
- A job is capped at 6 hours; this one is capped at 20 minutes. A single run takes
  about 42 seconds, so even a month of daily renders would cost a tiny fraction of a
  private repo's free allowance - and on a public repo it costs none of it.
- If you fork it and make the fork **private**, your minutes are metered. Keep it public.
- No secrets are required. The workflow uses the automatic `GITHUB_TOKEN`.
- Artifacts are kept 30 days; the release asset is overwritten on every run and stays.
- This is a text-driven kinetic template engine, not an AI video generator. It renders
  the words you give it, beautifully. It does not invent footage.

---

## Long-term plan (all still free)

- More built-in looks: poster/brutalist, editorial serif, terminal/mono, minimal.
- Layout primitives beyond stacked lines: split screens, quote cards, stat counters.
- Per-word timing and inline emphasis instead of per-line reveals.
- Optional CC0 audio packs and a beat-synced mode.
- Inputs on `workflow_dispatch` (title, subtitle, accent color) so you can render a
  variant without editing a file at all.
- A static GitHub Pages previewer so you can scrub a reel before downloading it.

Everything above stays inside the same constraint: public repo, standard runners,
no paid service, no local install.

---

## Run it locally (optional, not required)

You never need this, but the renderer is portable:

```bash
pip install pillow numpy
python engine/render.py --config engine/reel.json --out out/reel.mp4
python engine/render.py --preview 0,120,300 --preview-dir frames   # PNG stills
```

Requires Python 3.9+ and `ffmpeg` on PATH.

## Layout

```
engine/render.py            renderer: Pillow + numpy -> raw frames -> ffmpeg
engine/reel.json            the reel, as data
engine/fonts/               Anton + IBM Plex Mono (SIL Open Font License)
.github/workflows/render.yml  the free cloud renderer
```

## License

Code: MIT (see `LICENSE`). Fonts: SIL Open Font License 1.1, see
`engine/fonts/Anton-OFL.txt` and `engine/fonts/IBMPlexMono-OFL.txt`.

Make loud things. Keep your PC cold.
