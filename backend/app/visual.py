"""Visual regression diffing with Pillow.

First exploration of a page stores its screenshot as the baseline. Later
explorations pixel-diff the new screenshot against the baseline; pages whose
changed-pixel ratio exceeds the threshold are flagged (VisualDiff row +
alert). Without Playwright there are no screenshots and this degrades to a
no-op — the rest of the run is unaffected.
"""
import hashlib
import os
import shutil

from .config import SCREENSHOT_DIR, VISUAL_DIFF_THRESHOLD
from .models import Alert, VisualBaseline, VisualDiff


def baseline_dir() -> str:
    path = os.path.join(SCREENSHOT_DIR, "baselines")
    os.makedirs(path, exist_ok=True)
    return path


def _baseline_path(project_id: int, url: str) -> str:
    digest = hashlib.sha1(url.encode()).hexdigest()[:12]
    return os.path.join(baseline_dir(), f"project{project_id}_{digest}.png")


def diff_images(baseline_path: str, current_path: str, threshold: float | None = None) -> dict:
    """Pixel-diff two PNGs. Returns {diff_ratio, changed, width, height}."""
    from PIL import Image, ImageChops

    threshold = VISUAL_DIFF_THRESHOLD if threshold is None else threshold
    with Image.open(baseline_path) as base_img, Image.open(current_path) as cur_img:
        base = base_img.convert("RGB")
        current = cur_img.convert("RGB")
        if current.size != base.size:
            current = current.resize(base.size)
        diff = ImageChops.difference(base, current)
        # A pixel counts as changed if any channel differs by > 10 (anti-alias noise).
        mask = diff.convert("L").point(lambda v: 255 if v > 10 else 0)
        changed_pixels = mask.histogram()[255]
        total = base.size[0] * base.size[1]
        ratio = changed_pixels / total if total else 0.0
        return {
            "diff_ratio": round(ratio, 6),
            "changed": ratio > threshold,
            "width": base.size[0],
            "height": base.size[1],
        }


def process_page_screenshot(db, project, run_id, url: str, screenshot: str, audit=None) -> dict | None:
    """Store baseline on first sight; diff on later sightings.

    Returns a small status dict, or None when there is no screenshot
    (HTTP fallback mode) or the file is missing.
    """
    if not screenshot or not os.path.isfile(screenshot):
        return None
    baseline = (
        db.query(VisualBaseline)
        .filter(VisualBaseline.project_id == project.id, VisualBaseline.url == url)
        .first()
    )
    if baseline is None or not os.path.isfile(baseline.screenshot):
        dest = _baseline_path(project.id, url)
        shutil.copyfile(screenshot, dest)
        if baseline is None:
            baseline = VisualBaseline(project_id=project.id, url=url, screenshot=dest)
            db.add(baseline)
        else:
            baseline.screenshot = dest
        db.commit()
        if audit:
            audit("visual_baseline", f"Stored baseline for {url}")
        return {"url": url, "status": "baseline_created", "diff_ratio": 0.0, "changed": False}

    result = diff_images(baseline.screenshot, screenshot)
    diff = VisualDiff(
        project_id=project.id,
        run_id=run_id,
        url=url,
        baseline_screenshot=baseline.screenshot,
        current_screenshot=screenshot,
        diff_ratio=result["diff_ratio"],
        changed=result["changed"],
    )
    db.add(diff)
    db.commit()
    if audit:
        audit(
            "visual_diff",
            f"{url}: {result['diff_ratio'] * 100:.2f}% pixels changed"
            f" ({'CHANGED' if result['changed'] else 'within threshold'})",
        )
    if result["changed"]:
        db.add(
            Alert(
                project_id=project.id,
                run_id=run_id,
                kind="visual_change",
                message=(
                    f"Visual change on {url}: {result['diff_ratio'] * 100:.2f}% of pixels "
                    f"differ from baseline (threshold {VISUAL_DIFF_THRESHOLD * 100:.2f}%)."
                ),
                detail='{"url": "' + url.replace('"', "") + '", "diff_ratio": '
                + str(result["diff_ratio"]) + "}",
            )
        )
        db.commit()
    return {"url": url, "status": "diffed", **result}


def promote_to_baseline(db, project, url: str, screenshot: str) -> VisualBaseline:
    """Accept the current screenshot as the new baseline (human decision)."""
    dest = _baseline_path(project.id, url)
    shutil.copyfile(screenshot, dest)
    baseline = (
        db.query(VisualBaseline)
        .filter(VisualBaseline.project_id == project.id, VisualBaseline.url == url)
        .first()
    )
    if baseline is None:
        baseline = VisualBaseline(project_id=project.id, url=url, screenshot=dest)
        db.add(baseline)
    else:
        baseline.screenshot = dest
    db.commit()
    db.refresh(baseline)
    return baseline
