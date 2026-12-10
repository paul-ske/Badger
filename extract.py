# extract.py
import cv2
import numpy as np
import easyocr

TILE, OVERLAP = 1400, 250   # photo is processed in overlapping tiles for small text
MIN_H = 16                  # ignore tiny text like "See Emergency Contact Details"
MIN_CONF = 0.3
PAD = 12                    # padding around each badge box, in pixels
SKIP = {"SCAN", "HERE", "YOUR NAME", "CARD", "YOUR", "NAME"}

reader = easyocr.Reader(["en"], gpu=False)


def _iou(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua if ua else 0


def _usable(d):
    t = d["text"]
    letters = sum(c.isalpha() for c in t)
    return (
        d["conf"] >= MIN_CONF
        and d["h"] >= MIN_H
        and letters >= 2
        and letters / len(t) >= 0.6
        and t.upper() not in SKIP
    )


def extract_badges(image_path, debug_path=None):
    """Return a list of dicts: {"text", "x", "y", "box": [x1, y1, x2, y2]},
    one per badge, in reading order. Coordinates are in original image pixels.
    """
    img = cv2.imread(image_path)
    if img is None:
        raise ValueError(f"Could not read image: {image_path}")
    H, W = img.shape[:2]

    # 1. Detect text lines tile by tile
    dets = []
    for y0 in range(0, H, TILE - OVERLAP):
        for x0 in range(0, W, TILE - OVERLAP):
            tile = img[y0:y0 + TILE, x0:x0 + TILE]
            for box, text, conf in reader.readtext(tile):
                text = text.strip()
                if not text:
                    continue
                p = np.array(box, dtype=float)
                p[:, 0] += x0
                p[:, 1] += y0
                dets.append({
                    "text": text,
                    "conf": conf,
                    "cx": p[:, 0].mean(),
                    "cy": p[:, 1].mean(),
                    "w": np.linalg.norm(p[1] - p[0]),
                    "h": np.linalg.norm(p[2] - p[1]),
                    "bb": (p[:, 0].min(), p[:, 1].min(), p[:, 0].max(), p[:, 1].max()),
                })

    # 2. Remove duplicates from tile overlaps (keep the longer reading)
    dets.sort(key=lambda d: -len(d["text"]))
    kept = []
    for d in dets:
        if not any(_iou(d["bb"], k["bb"]) > 0.3 for k in kept):
            kept.append(d)

    # 3. Filter out junk
    kept = [d for d in kept if _usable(d)]

    # 4. Pair each line with the line directly below it (first name + surname)
    kept.sort(key=lambda d: d["cy"])
    used, badges = set(), []
    for i, a in enumerate(kept):
        if i in used:
            continue
        used.add(i)
        best, best_dist = None, 1e9
        for j, b in enumerate(kept):
            if j in used:
                continue
            dy = b["cy"] - a["cy"]
            dx = abs(b["cx"] - a["cx"])
            if not (0.4 * a["h"] < dy < 2.5 * a["h"] + 10):
                continue
            if dx > 0.6 * max(a["w"], b["w"]):
                continue
            dist = np.hypot(dx, dy)
            if dist < best_dist:
                best, best_dist = j, dist

        group = [a]
        if best is not None:
            used.add(best)
            group.append(kept[best])

        x1 = max(0, int(min(p["bb"][0] for p in group)) - PAD)
        y1 = max(0, int(min(p["bb"][1] for p in group)) - PAD)
        x2 = min(W - 1, int(max(p["bb"][2] for p in group)) + PAD)
        y2 = min(H - 1, int(max(p["bb"][3] for p in group)) + PAD)
        badges.append({
            "text": " ".join(p["text"] for p in group),
            "x": (x1 + x2) // 2,
            "y": (y1 + y2) // 2,
            "box": [x1, y1, x2, y2],
        })

    # 5. Sort roughly top-to-bottom, left-to-right
    badges.sort(key=lambda r: (r["y"] // 100, r["x"]))

    # 6. Optional debug overlay
    if debug_path:
        dbg = img.copy()
        for b in badges:
            x1, y1, x2, y2 = b["box"]
            cv2.rectangle(dbg, (x1, y1), (x2, y2), (0, 200, 0), 3)
        cv2.imwrite(debug_path, cv2.resize(dbg, None, fx=0.5, fy=0.5))

    return badges


if __name__ == "__main__":
    # Standalone use: python extract.py badges.jpg
    import csv
    import sys
    from datetime import datetime

    src = sys.argv[1] if len(sys.argv) > 1 else "badges.jpg"
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    csv_path = f"badges_{stamp}.csv"
    debug_path = f"debug_text_{stamp}.png"

    rows = extract_badges(src, debug_path=debug_path)
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["text", "x", "y", "x1", "y1", "x2", "y2"])
        for r in rows:
            w.writerow([r["text"], r["x"], r["y"], *r["box"]])

    print("badges written:", len(rows))
    print("csv:  ", csv_path)
    print("debug:", debug_path)
