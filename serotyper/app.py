"""로컬 웹 화면. 실행: python -m serotyper.app"""
import argparse
import io
import os
import re
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from flask import Flask, abort, jsonify, render_template, request, send_file
from openpyxl import Workbook
from openpyxl.styles import Font

from . import core

WORK = Path(os.environ.get("SEROTYPER_WORK", core.ROOT / "work"))
COLUMNS = [("sample", "샘플"), ("species", "균종"), ("status", "상태"), ("serotype", "혈청형"),
           ("O", "O"), ("H1", "H / H1"), ("H2", "H2"), ("reads", "read 수"),
           ("notes", "확인 사항"), ("tool", "분석 도구"), ("tool_note", "도구 원문 Note")]
HIT_COLUMNS = [("ref", "Reference"), ("gene", "유전자"), ("serotype", "혈청형"),
               ("identity", "Identity %"), ("coverage", "Coverage %"), ("depth", "Depth")]

app = Flask(__name__)
jobs = {}
lock = threading.Lock()
pool = ThreadPoolExecutor(max_workers=1)


def sample_name(filename):
    name = filename.replace("\\", "/").rsplit("/", 1)[-1]
    return re.sub(r"\.(fastq|fq)(\.gz)?$", "", name, flags=re.I) or "sample"


def process(job_id, tasks, min_depth):
    for i, (name, path, species) in enumerate(tasks):
        with lock:
            jobs[job_id]["current"] = name
        row = core.analyze(name, path, species, WORK / job_id / f"{i:03d}", min_depth)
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
        min_depth = float(request.form.get("min_depth", 20))
    except ValueError:
        min_depth = -1
    if not files:
        return jsonify(error="FASTQ 파일을 선택하세요."), 400
    if any(s not in core.RUNNERS for s in species):
        return jsonify(error="균종을 선택하세요."), 400
    if not 0 <= min_depth < float("inf"):
        return jsonify(error="최소 depth는 0 이상의 숫자여야 합니다."), 400
    bad = [f.filename for f in files if not re.search(r"\.(fastq|fq)(\.gz)?$", f.filename, re.I)]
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
    wb = Workbook()
    ws = wb.active
    ws.title = "결과"
    detail = wb.create_sheet("대장균 상세")

    def add(sheet, values):
        for col, v in enumerate(values, 1):
            cell = sheet.cell(sheet.max_row + (col == 1), col, v)
            if isinstance(v, str):
                cell.data_type = "s"  # '='로 시작하는 이름이 수식이 되지 않게 한다.

    for sheet, head in ((ws, [t for _, t in COLUMNS]), (detail, ["샘플"] + [t for _, t in HIT_COLUMNS])):
        for col, title in enumerate(head, 1):
            sheet.cell(1, col, title).font = Font(bold=True)
            sheet.column_dimensions[sheet.cell(1, col).column_letter].width = 20
        sheet.freeze_panes = "A2"
    for row in job["rows"]:
        add(ws, [row[k] for k, _ in COLUMNS])
        for h in row["hits"]:
            add(detail, [row["sample"]] + [h[k] for k, _ in HIT_COLUMNS])
    add(ws, [f"최소 depth(대장균): {job['min_depth']:g}x"])
    buf = io.BytesIO()
    wb.save(buf)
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
