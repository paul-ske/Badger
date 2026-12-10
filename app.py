# app.py
import csv, json, logging, re, threading, uuid
from datetime import datetime
from pathlib import Path

import cv2
from flask import (Flask, request, redirect, url_for, jsonify,
                   send_file, render_template_string)
from extract import extract_badges

logging.basicConfig(filename="app.log", level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("badger")

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024

JOB_DIR = Path("jobs")
JOB_DIR.mkdir(exist_ok=True)
lock = threading.Lock()          # one OCR job at a time
ID_RE = re.compile(r"[0-9a-f]{32}")
VIEW_WIDTH = 3000                # width of the photo copy shown in the browser

PAGE = """
<!doctype html>
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Shed Badge Finder</title>
<style>
  body { font-family: sans-serif; margin: 1em auto; max-width: 1200px; padding: 0 1em; }
  #stage { overflow: auto; max-height: 70vh; border: 1px solid #888; margin: .5em 0; }
  #wrap { position: relative; width: 100%; min-height: 120px; background: #ddd; }
  #wrap img { display: block; width: 100%; }
  #wrap svg { position: absolute; top: 0; left: 0; width: 100%; height: 100%; }
  #list { max-height: 35vh; overflow: auto; }
  table { border-collapse: collapse; width: 100%; }
  td, th { padding: .25em .5em; border-bottom: 1px solid #ddd; text-align: left; }
  tbody tr { cursor: pointer; }
  tr.sel { background: #fde68a; }
  #q { font-size: 1.1em; padding: .3em; width: 18em; }
  button { font-size: 1em; padding: .3em .7em; }
  .brand { display: flex; align-items: center; gap: 1em; margin-bottom: .5em; }
  .brand img { height: 64px; width: auto; }
  .brand h2 { margin: 0; }`
</style>
<div class="brand">
  <img src="{{ url_for('static', filename='Mens-shed-logo-Sm.jpg') }}" alt="Men's Shed logo">
  <h2>Badge Finder</h2>
</div>
{% if job %}
  <p id="s">Status: {{ job }}</p>
  <p id="d" hidden><a href="{{ url_for('download', job_id=jid) }}">Download CSV</a></p>
  <div id="results" hidden>
    <input id="q" type="search" placeholder="Filter names..." autocomplete="off">
    <button id="clearfilter" type="button">Clear filter</button>
    <span id="count"></span>
    &nbsp; <label>Zoom <input id="zoom" type="range" min="100" max="300" step="25" value="100"></label>
    <div id="stage"><div id="wrap">
      <img id="photo" alt="">
      <svg id="ov"></svg>
    </div></div>
    <div id="list"><table>
      <thead><tr><th>#</th><th>Text</th></tr></thead>
      <tbody id="rows"></tbody>
    </table></div>
  </div>
  <p>
    <a href="/">Upload another</a>
    <span id="delbox" hidden>
      <form method="post" action="{{ url_for('delete_job', job_id=jid) }}"
            style="display:inline;margin-left:1em"
            onsubmit="return confirm('Delete this job, its photo and its results?')">
        <button>Clear results</button>
      </form>
    </span>
  </p>
  <script>
    const NS = "http://www.w3.org/2000/svg";
    const $ = id => document.getElementById(id);
    let data = null, selected = null;

    async function poll() {
      const r = await (await fetch("{{ url_for('status', job_id=jid) }}")).json();
      $("s").textContent = "Status: " + r.status;
      if (r.status === "done") {
        $("d").hidden = false;
        $("delbox").hidden = false;
        await load();
        return;
      }
      if (r.status === "error") { $("delbox").hidden = false; return; }
      setTimeout(poll, 2000);
    }

    async function load() {
      const resp = await fetch("{{ url_for('results', job_id=jid) }}");
      if (!resp.ok) { $("s").textContent = "Status: done (no results data; upload again)"; return; }
      data = await resp.json();
      $("ov").setAttribute("viewBox", "0 0 " + data.width + " " + data.height);
      // Only request the photo now that the job is finished
      $("photo").onerror = () => { $("s").textContent = "Status: done, but the photo failed to load (see app.log)"; };
      $("photo").src = "{{ url_for('image', job_id=jid) }}";
      $("results").hidden = false;
      render();
    }

    function addRect(parent, box, hit) {
      const el = document.createElementNS(NS, "rect");
      el.setAttribute("x", box[0]);
      el.setAttribute("y", box[1]);
      el.setAttribute("width", box[2] - box[0]);
      el.setAttribute("height", box[3] - box[1]);
      el.setAttribute("fill", hit ? "rgba(255,0,0,0.25)" : "none");
      el.setAttribute("stroke", hit ? "red" : "rgba(0,200,0,0.6)");
      el.setAttribute("stroke-width", hit ? 8 : 3);
      parent.appendChild(el);
    }

    function render() {
      const q = $("q").value.trim().toLowerCase();
      const ov = $("ov"), tb = $("rows");
      ov.replaceChildren();
      tb.replaceChildren();
      let hits = 0, first = null;

      const isHit = (r, i) => (q && r.text.toLowerCase().includes(q)) || i === selected;
      data.rows.forEach((r, i) => { if (!isHit(r, i)) addRect(ov, r.box, false); });
      data.rows.forEach((r, i) => {
        const hit = isHit(r, i);
        if (hit) { addRect(ov, r.box, true); hits++; if (first === null) first = i; }
        if (q && !hit) return;
        const tr = document.createElement("tr");
        if (hit) tr.className = "sel";
        const td1 = document.createElement("td"); td1.textContent = i + 1;
        const td2 = document.createElement("td"); td2.textContent = r.text;
        tr.append(td1, td2);
        tr.onclick = () => { selected = i; render(); scrollToBox(r.box); };
        tb.appendChild(tr);
      });

      $("count").textContent = q
        ? hits + (hits === 1 ? " match" : " matches")
        : data.rows.length + " badges";
      return first;
    }

    function scrollToBox(box) {
      const stage = $("stage"), k = $("wrap").clientWidth / data.width;
      stage.scrollTo({
        left: box[0] * k - stage.clientWidth / 2,
        top: box[1] * k - stage.clientHeight / 2,
        behavior: "smooth"
      });
    }

    $("q").addEventListener("input", () => {
      selected = null;
      const first = render();
      if (first !== null) scrollToBox(data.rows[first].box);
    });
    $("clearfilter").addEventListener("click", () => {
      $("q").value = "";
      selected = null;
      render();
      $("stage").scrollTo({ left: 0, top: 0, behavior: "smooth" });
      $("q").focus();
    });
    $("zoom").addEventListener("input", () => {
      $("wrap").style.width = $("zoom").value + "%";
    });
    poll();
  </script>
{% else %}
  <form method="post" action="/upload" enctype="multipart/form-data">
    <input type="file" name="photo" accept="image/*" required>
    <button>Extract names</button>
  </form>
{% endif %}
"""

def set_status(job_id, status):
    (JOB_DIR / f"{job_id}.json").write_text(json.dumps({"status": status}))


def get_status(job_id):
    if not ID_RE.fullmatch(job_id):
        return None
    p = JOB_DIR / f"{job_id}.json"
    return json.loads(p.read_text())["status"] if p.exists() else None


def run(job_id, path):
    with lock:
        set_status(job_id, "running")
        log.info("job %s started", job_id)
        try:
            rows = extract_badges(path, debug_path=str(JOB_DIR / f"{job_id}_debug.png"))

            # Browser copy of the photo (orientation already applied by OpenCV)
            img = cv2.imread(path)
            h, w = img.shape[:2]
            if w > VIEW_WIDTH:
                s = VIEW_WIDTH / w
                img = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
            cv2.imwrite(str(JOB_DIR / f"{job_id}_view.jpg"), img,
                        [cv2.IMWRITE_JPEG_QUALITY, 85])

            (JOB_DIR / f"{job_id}_results.json").write_text(
                json.dumps({"width": w, "height": h, "rows": rows}))

            with open(JOB_DIR / f"{job_id}.csv", "w", newline="", encoding="utf-8") as f:
                wr = csv.writer(f)
                wr.writerow(["text", "x", "y", "x1", "y1", "x2", "y2"])
                for r in rows:
                    wr.writerow([r["text"], r["x"], r["y"], *r["box"]])

            set_status(job_id, "done")
            log.info("job %s done, %d rows", job_id, len(rows))
        except Exception:
            log.exception("job %s failed", job_id)
            set_status(job_id, "error")


@app.get("/")
def index():
    return render_template_string(PAGE, job=None)


@app.post("/upload")
def upload():
    f = request.files["photo"]
    job_id = uuid.uuid4().hex
    path = JOB_DIR / f"{job_id}_upload.jpg"
    f.save(path)
    set_status(job_id, "queued")
    log.info("job %s uploaded (%s)", job_id, f.filename)
    threading.Thread(target=run, args=(job_id, str(path)), daemon=True).start()
    return redirect(url_for("job_page", job_id=job_id))


@app.get("/job/<job_id>")
def job_page(job_id):
    status = get_status(job_id)
    if status is None:
        log.warning("unknown job requested: %s", job_id)
        return "Unknown job (it may have been deleted, or the ID is wrong)", 404
    return render_template_string(PAGE, job=status, jid=job_id)


@app.get("/status/<job_id>")
def status(job_id):
    return jsonify(status=get_status(job_id) or "unknown")


@app.get("/image/<job_id>")
def image(job_id):
    p = JOB_DIR / f"{job_id}_view.jpg"
    if get_status(job_id) != "done" or not p.exists():
        return "Not ready", 404
    return send_file(p, mimetype="image/jpeg")


@app.get("/results/<job_id>")
def results(job_id):
    p = JOB_DIR / f"{job_id}_results.json"
    if get_status(job_id) != "done" or not p.exists():
        return "Not ready", 404
    return send_file(p, mimetype="application/json")


@app.get("/download/<job_id>")
def download(job_id):
    if get_status(job_id) != "done":
        return "Not ready", 404
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    return send_file(JOB_DIR / f"{job_id}.csv", mimetype="text/csv",
                     as_attachment=True, download_name=f"badges_{stamp}.csv")

@app.post("/delete/<job_id>")
def delete_job(job_id):
    status = get_status(job_id)
    if status is None:
        return "Unknown job", 404
    if status in ("queued", "running"):
        return "Job is still processing; try again once it has finished.", 409
    for p in JOB_DIR.glob(f"{job_id}*"):
        p.unlink(missing_ok=True)
    log.info("job %s deleted", job_id)
    return redirect(url_for("index"))

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080)
