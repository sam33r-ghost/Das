"""
Renders das-in-motion.html to MP4, frame by frame.

    python docs/demos/render_mp4.py                  # scenes 1, 2, 3, then all three joined into one film
    python docs/demos/render_mp4.py 2 --fps 30 --size 1280x720
    python docs/demos/render_mp4.py --promo         # das-promo.html -> video/das-promo.mp4 (24 s)

Needs Playwright's Chromium (playwright install chromium) and PyAV (pip install av),
both already in the project's venv.

The page is opened with ?render, so its clock only moves when this script says
so: each frame is captured, then the clock is stepped exactly one frame on. A
slow machine makes the render slower, never the video choppier.
"""
import argparse
import io
import pathlib
import sys
import time
from concurrent.futures import ProcessPoolExecutor

import av
from PIL import Image
from playwright.sync_api import sync_playwright

HERE = pathlib.Path(__file__).resolve().parent
PAGE = HERE / "das-in-motion.html"
PROMO = HERE / "das-promo.html"
LONGEST = 240          # seconds; a scene that runs longer than this is stuck


def render(scene, fps, width, height, out_dir, page_file=PAGE, name=None, hold=0.5):
    name = name or f"das-scene-{scene}"
    out = out_dir / f"{name}.mp4"
    step = 1000 / fps
    started = time.time()
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": width, "height": height})
        page.goto(page_file.as_uri() + f"?render&scene={scene}")
        page.wait_for_function("window.__done === false")       # the film has started

        container = av.open(str(out), "w", options={"movflags": "+faststart"})
        stream = container.add_stream("libx264", rate=fps)
        stream.width, stream.height, stream.pix_fmt = width, height, "yuv420p"
        stream.options = {"crf": "16", "preset": "medium", "profile": "high"}

        frames, tail = 0, max(1, int(fps * hold))                # the last frame held a moment
        while frames < LONGEST * fps:
            shot = Image.open(io.BytesIO(page.screenshot(type="png"))).convert("RGB")
            for packet in stream.encode(av.VideoFrame.from_image(shot)):
                container.mux(packet)
            frames += 1
            if frames % (fps * 5) == 0:
                print(f"  {name}: {frames / fps:.0f}s of video", flush=True)
            if page.evaluate("window.__done"):
                tail -= 1
                if tail <= 0:
                    break
            page.evaluate(f"window.__advance({step})")
        for packet in stream.encode():
            container.mux(packet)
        container.close()
        browser.close()
    size = out.stat().st_size / 1e6
    return f"{out.name}: {frames / fps:.1f}s, {size:.1f} MB, rendered in {time.time() - started:.0f}s"


def join(parts, out):
    """The scene files one after another in one MP4, re-encoded with the same settings."""
    first = av.open(str(parts[0]))
    rate, width, height = first.streams.video[0].average_rate, first.streams.video[0].width, first.streams.video[0].height
    first.close()
    container = av.open(str(out), "w", options={"movflags": "+faststart"})
    stream = container.add_stream("libx264", rate=rate)
    stream.width, stream.height, stream.pix_fmt = width, height, "yuv420p"
    stream.options = {"crf": "16", "preset": "medium", "profile": "high"}
    frames = 0
    for part in parts:
        with av.open(str(part)) as source:
            for frame in source.decode(video=0):
                frame.pts = None
                for packet in stream.encode(frame.reformat(format="yuv420p")):
                    container.mux(packet)
                frames += 1
    for packet in stream.encode():
        container.mux(packet)
    container.close()
    return f"{out.name}: {frames / float(rate):.1f}s, {out.stat().st_size / 1e6:.1f} MB"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scenes", nargs="*", default=["1", "2", "3"], help="1, 2 and/or 3")
    parser.add_argument("--fps", type=int, default=60)
    parser.add_argument("--size", default="1920x1080", help="WIDTHxHEIGHT, 16:9")
    parser.add_argument("--out", default=str(HERE / "video"))
    parser.add_argument("--promo", action="store_true", help="render the 24-second promo instead")
    args = parser.parse_args()
    width, height = (int(v) for v in args.size.lower().split("x"))
    out_dir = pathlib.Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    if args.promo:
        print(f"Rendering the promo at {width}x{height}, {args.fps} fps into {out_dir}")
        print(render("all", args.fps, width, height, out_dir, PROMO, "das-promo", hold=0))
        return 0
    print(f"Rendering {', '.join(args.scenes)} at {width}x{height}, {args.fps} fps into {out_dir}")
    with ProcessPoolExecutor(max_workers=len(args.scenes)) as pool:
        jobs = [pool.submit(render, s, args.fps, width, height, out_dir) for s in args.scenes]
        for job in jobs:
            print(job.result())
    parts = [out_dir / f"das-scene-{n}.mp4" for n in ("1", "2", "3")]
    if all(part.exists() for part in parts):
        print(join(parts, out_dir / "das-all-scenes.mp4"))


if __name__ == "__main__":
    sys.exit(main())
