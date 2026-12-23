"""로컬 웹 화면. 실행: python -m serotyper.app"""
import argparse
import io
import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from flask import Flask, abort, jsonify, render_template, request, send_file

from . import core, samples
from .export import COLUMNS, HIT_COLUMNS, workbook

WORK = Path(os.environ.get("SEROTYPER_WORK", core.ROOT / "work"))

app = Flask(__name__)
jobs = {}
lock = threading.Lock()
pool = ThreadPoolExecutor(max_workers=1)


def sample_name(filename):
    return samples.stem(filename.replace("\\", "/").rsplit("/", 1)[-1])


def process(job_id, tasks, min_depth):
    for i, (name, path, species) in enumerate(tasks):
        with lock:
            jobs[job_id]["current"] = name
        row = core.analyze(name, path, species, WORK / job_id / f"{i:03d}", min_depth[species])
        with lock:
            jobs[job_id]["rows"].append(row)
    for path in {t[1] for t in tasks}:
        path.unlink(missing_ok=True)
    with lock:
        jobs[job_id].update(done=True, current="")


@app.get("/")
def index():
    return render_template("index.html", columns=COLUMNS[:-2], hit_columns=HIT_COLUMNS)


@app.post("/jobs")
def create_job():
    files = [f for f in request.files.getlist("files") if f.filename]
    species = {"both": ["ecoli", "salmonella"]}.get(
        request.form.get("species"), [request.form.get("species")])
    try:
        flat = {"ecoli_O": 30, "ecoli_H": 2, "salmonella": 20}
        flat = {k: float(request.form.get(f"min_depth_{k}", v)) for k, v in flat.items()}
        min_depth = {"ecoli": {"O": flat["ecoli_O"], "H": flat["ecoli_H"]},
                     "salmonella": flat["salmonella"], "_flat": flat}
    except ValueError:
        min_depth = {"": -1}
    if not files:
        return jsonify(error="FASTQ 파일을 선택하세요."), 400
    if any(s not in core.RUNNERS for s in species):
        return jsonify(error="균종을 선택하세요."), 400
    if not all(0 <= d < float("inf") for d in min_depth.get("_flat", {"": -1}).values()):
        return jsonify(error="최소 depth는 0 이상의 숫자여야 합니다."), 400
    bad = [f.filename for f in files if not samples.is_fastq(f.filename)]
    if bad:
        return jsonify(error="FASTQ 파일이 아닙니다: " + ", ".join(bad)), 400

    job_id = uuid.uuid4().hex
    folder = WORK / job_id
    folder.mkdir(parents=True)
    tasks = []
    for i, f in enumerate(files):
        path = folder / f"upload_{i:03d}"
        f.save(path)
        tasks += [(sample_name(f.filename), path, s) for s in species]
    with lock:
        jobs[job_id] = {"rows": [], "total": len(tasks), "done": False, "current": "", "min_depth": min_depth}
    pool.submit(process, job_id, tasks, min_depth)
    return jsonify(id=job_id)


def get_job(job_id):
    with lock:
        if job_id not in jobs:
            abort(404)
        return dict(jobs[job_id], rows=list(jobs[job_id]["rows"]))


@app.get("/jobs/<job_id>")
def job_status(job_id):
    return jsonify(get_job(job_id))


@app.get("/jobs/<job_id>/excel")
def excel(job_id):
    job = get_job(job_id)
    buf = io.BytesIO()
    workbook(job["rows"], job["min_depth"]["_flat"]).save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name="serotype_results.xlsx")


def main():
    p = argparse.ArgumentParser(description="대장균/살모넬라 혈청형 분석 프로그램")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    a = p.parse_args()
    print(f"브라우저에서 http://localhost:{a.port} 을 여세요. 종료: Ctrl+C")
    app.run(host=a.host, port=a.port, threaded=True)


if __name__ == "__main__":
    main()
