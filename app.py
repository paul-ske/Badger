# app.py
import csv, json, logging, re, threading, uuid
from datetime import datetime
from pathlib import Path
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

PAGE = """
<!doctype html><title>Badge OCR</title>
<body style="font-family:sans-serif;max-width:40em;margin:2em auto">
<h2>Badge OCR</h2>
{% if job %}
  <p id="s">Status: {{ job }}</p>
  <p id="d" {% if job != 'done' %}hidden{% endif %}>
    <a href="{{ url_for('download', job_id=jid) }}">Download CSV</a>
  </p>
  <script>
    const t = setInterval(async () => {
      const r = await (await fetch("{{ url_for('status', job_id=jid) }}")).json();
      document.getElementById("s").textContent = "Status: " + r.status;
      if (r.status === "done") { clearInterval(t); document.getElementById("d").hidden = false; }
      if (r.status === "error") clearInterval(t);
    }, 2000);
  </script>
  <p><a href="/">Upload another</a></p>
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
            with open(JOB_DIR / f"{job_id}.csv", "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["text", "x", "y"])
                w.writerows(rows)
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

@app.get("/download/<job_id>")
def download(job_id):
    if get_status(job_id) != "done":
        return "Not ready", 404
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    return send_file(JOB_DIR / f"{job_id}.csv", mimetype="text/csv",
                     as_attachment=True, download_name=f"badges_{stamp}.csv")

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080)
