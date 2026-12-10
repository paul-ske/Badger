import csv
import cv2
import numpy as np
import easyocr

IMG = "badges.jpg"          # your photo
TILE, OVERLAP = 1400, 250   # photo is processed in overlapping tiles for small text
MIN_H = 16                  # ignore tiny text like "See Emergency Contact Details"
MIN_CONF = 0.3
SKIP = {"SCAN", "HERE", "YOUR NAME", "CARD", "YOUR", "NAME"}

img = cv2.imread(IMG)
H, W = img.shape[:2]
reader = easyocr.Reader(["en"], gpu=False)

# 1. Detect text lines tile by tile
dets = []
for y0 in range(0, H, TILE - OVERLAP):
    for x0 in range(0, W, TILE - OVERLAP):
        tile = img[y0:y0 + TILE, x0:x0 + TILE]
        for box, text, conf in reader.readtext(tile):
            p = np.array(box, dtype=float)
            p[:, 0] += x0
            p[:, 1] += y0
            dets.append({
                "text": text.strip(), "conf": conf,
                "cx": p[:, 0].mean(), "cy": p[:, 1].mean(),
                "w": np.linalg.norm(p[1] - p[0]),
                "h": np.linalg.norm(p[2] - p[1]),
                "bb": (p[:, 0].min(), p[:, 1].min(), p[:, 0].max(), p[:, 1].max()),
            })
print("raw detections:", len(dets))

# 2. Remove duplicates from tile overlaps (keep the longer reading)
def iou(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    ua = (a[2]-a[0])*(a[3]-a[1]) + (b[2]-b[0])*(b[3]-b[1]) - inter
    return inter / ua if ua else 0

dets.sort(key=lambda d: -len(d["text"]))
kept = []
for d in dets:
    if not any(iou(d["bb"], k["bb"]) > 0.3 for k in kept):
        kept.append(d)

# 3. Filter out junk
def ok(d):
    t = d["text"]
    letters = sum(c.isalpha() for c in t)
    return (d["conf"] >= MIN_CONF and d["h"] >= MIN_H and letters >= 2
            and letters / len(t) >= 0.6 and t.upper() not in SKIP)

kept = [d for d in kept if ok(d)]
print("usable text lines:", len(kept))

# 4. Pair each line with the line directly below it (first name + surname)
kept.sort(key=lambda d: d["cy"])
used, badges = set(), []
for i, a in enumerate(kept):
    if i in used:
        continue
    used.add(i)
    best, best_d = None, 1e9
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
        if dist < best_d:
            best, best_d = j, dist
    if best is not None:
        used.add(best)
        b = kept[best]
        badges.append((a["cy"], a["cx"], f'{a["text"]} {b["text"]}'))
    else:
        badges.append((a["cy"], a["cx"], a["text"]))

# 5. Sort roughly top-to-bottom, left-to-right, and write CSV
badges.sort(key=lambda r: (int(r[0]) // 100, r[1]))
with open("badges.csv", "w", newline="", encoding="utf-8") as f:
    wr = csv.writer(f)
    wr.writerow(["text", "x", "y"])
    for cy, cx, t in badges:
        wr.writerow([t, int(cx), int(cy)])
print("badges written:", len(badges))

# 6. Debug image so you can check what was found
dbg = img.copy()
for d in kept:
    x1, y1, x2, y2 = map(int, d["bb"])
    cv2.rectangle(dbg, (x1, y1), (x2, y2), (0, 200, 0), 3)
cv2.imwrite("debug_text.png", cv2.resize(dbg, None, fx=0.5, fy=0.5))
