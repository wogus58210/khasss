"""SerotypeFinder(대장균)와 SeqSero2(살모넬라)를 실행하고 결과를 정리한다.

혈청형 판정은 두 도구가 한다. 이 모듈은 입력 준비, 실행, depth 기준 적용,
재확인 표시만 맡는다.
"""
import csv
import gzip
import json
import os
import re
import shutil
import subprocess
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNTIME = Path(os.environ.get("SEROTYPER_RUNTIME", ROOT / "runtime"))
TIMEOUT = 3600

OK, REVIEW, FAIL, ERROR = "판정", "재확인", "판정불가", "오류"


class InputError(ValueError):
    pass


def prepare_fastq(src, dst):
    """압축을 풀어 dst에 저장하고 read 수를 돌려준다.

    SeqSero2의 Nanopore 모드는 .gz를 읽지 못하므로 항상 압축을 푼다.
    """
    with open(src, "rb") as fh:
        gz = fh.read(2) == b"\x1f\x8b"
    lines = 0
    try:
        with (gzip.open if gz else open)(src, "rb") as fi, open(dst, "wb") as fo:
            for line in fi:
                if lines == 0 and not line.startswith(b"@"):
                    raise InputError("FASTQ 형식이 아닙니다.")
                fo.write(line)
                lines += 1
    except (EOFError, gzip.BadGzipFile) as e:
        raise InputError("압축 파일이 손상되었거나 업로드가 덜 되었습니다.") from e
    if lines == 0:
        raise InputError("read가 없는 빈 파일입니다.")
    if lines % 4:
        raise InputError("FASTQ가 중간에 잘렸습니다.")
    return lines // 4


def _run(cmd, env_dir, log):
    env = dict(os.environ, PATH=f"{env_dir / 'bin'}{os.pathsep}{os.environ['PATH']}")
    env.pop("PYTHONPATH", None)
    with open(log, "w") as fh:
        p = subprocess.run([str(c) for c in cmd], env=env, cwd=Path(log).parent,
                           stdout=fh, stderr=subprocess.STDOUT, timeout=TIMEOUT)
    if p.returncode:
        tail = Path(log).read_text(errors="replace").strip().splitlines()[-1:]
        raise RuntimeError(f"{Path(cmd[1]).name} 실행 실패: {' '.join(tail)}")


# ---------- 대장균 ----------

def read_depths(res_file):
    """KMA .res 파일에서 {ref 이름: depth}를 읽는다."""
    with open(res_file) as fh:
        header = fh.readline().lstrip("#").strip().split("\t")
        col = header.index("Depth")
        rows = (line.rstrip("\n").split("\t") for line in fh if line.strip())
        return {r[0].strip(): float(r[col]) for r in rows}


def summarize_ecoli(results, depths, min_depth):
    hits, calls, flags = [], {}, []
    for kind, db in (("O", "O_type"), ("H", "H_type")):
        found = results.get(db)
        found = found if isinstance(found, dict) else {}
        # 비슷한 allele끼리 read가 나뉘므로 혈청형+유전자별로 depth를 합친다.
        depth = defaultdict(float)
        for name, h in found.items():
            d = depths.get(name, 0.0)
            depth[h["serotype"], h["gene"]] += d
            hits.append({"target": kind, "ref": name, "gene": h["gene"], "serotype": h["serotype"],
                         "identity": h["identity"], "coverage": h["coverage"], "depth": round(d, 1)})
        best = defaultdict(float)
        for (sero, _), d in depth.items():
            best[sero] = max(best[sero], d)
        passed = sorted((s for s, d in best.items() if d >= min_depth), key=lambda s: -best[s])
        calls[kind] = " / ".join(passed) or "-"
        if len(passed) > 1:
            flags.append(f"{kind} type이 여러 개 검출됨")
        elif not passed:
            low = max(best.values(), default=0)
            flags.append(f"{kind} type depth 부족 (최고 {low:.1f}x)" if best else f"{kind} type 검출 안 됨")
    hits.sort(key=lambda h: (h["target"] != "O", -h["depth"]))
    if calls["O"] == calls["H"] == "-":
        status = FAIL
    else:
        status = REVIEW if flags else OK
    return {"species": "대장균", "tool": "SerotypeFinder 2.0.2", "status": status,
            "serotype": f"{calls['O']}:{calls['H']}", "O": calls["O"], "H1": calls["H"], "H2": "",
            "notes": "; ".join(flags), "hits": hits}


def run_ecoli(fastq, outdir, min_depth):
    outdir.mkdir(parents=True)
    env = RUNTIME / "stf"
    _run([env / "bin/python", env / "bin/serotypefinder", "-i", fastq, "-o", outdir,
          "-p", RUNTIME / "serotypefinder_db", "-x"], env, outdir / "run.log")
    data = json.loads((outdir / "data.json").read_text())
    depths = {}
    for db in ("O_type", "H_type"):
        for f in outdir.glob(f"kma_{db}_*.res"):
            depths.update(read_depths(f))
    return summarize_ecoli(data["serotypefinder"]["results"], depths, min_depth)


# ---------- 살모넬라 ----------

def summarize_salmonella(row):
    o, h1, h2 = (row[k].strip() for k in (
        "O antigen prediction", "H1 antigen prediction(fliC)", "H2 antigen prediction(fljB)"))
    note = row["Note"].strip()
    name, flags = row["Predicted serotype"].strip(), []
    if row["Predicted identification"].strip() in ("", "-"):
        # amplicon에는 종 확인용 invA가 없어, 이름이 Note에만 나온다.
        m = re.search(r"associated with serotype '(.+?)' in the Kauffman", note)
        name = m.group(1) if m else ""
        # 이 두 항원식은 이름이 Note에도 없어, SeqSero2 코드에 정해진 이름을 옮긴다.
        if (o, h1, h2) == ("9", "g,m", "-"):
            name = "Enteritidis" if "Detected Sdf I" in note else "Gallinarum or Enteritidis"
        elif (o, h1, h2) == ("4", "i", "-"):
            name = "I 4,[5],12:i:-"
        flags.append("종 확인 유전자(invA) 없음 – amplicon에서는 정상일 수 있음")
    name = re.sub(r"^N/A.*", "", name).strip()
    name = " or ".join(dict.fromkeys(name.split(" or ")))
    review = False
    for label, value in (("O", o), ("H1", h1)):
        if value in ("", "-"):
            flags.append(f"{label} 항원 검출 안 됨")
            review = True
    if h2 in ("", "-"):
        flags.append("H2 검출 안 됨 – 단상균이거나 fljB 증폭 실패")
        review = review or name != "Enteritidis"  # sdf 양성 Enteritidis는 H2가 없는 것이 정상
    if not name:
        flags.append("SeqSero2가 혈청형 이름을 제시하지 않음")
        review = True
    if " or " in name:
        flags.append("같은 항원식의 혈청형이 여러 개")
        review = True
    if "contamination" in note.lower().replace("check the input for taxonomic id, contamination", ""):
        flags.append("혼합 시료 의심")
        review = True
    status = FAIL if o in ("", "-") and h1 in ("", "-") and h2 in ("", "-") else REVIEW if review else OK
    return {"species": "살모넬라", "tool": "SeqSero2 1.3.2", "status": status,
            "serotype": f"{name} ({o}:{h1}:{h2})" if name else f"{o}:{h1}:{h2}",
            "O": o, "H1": h1, "H2": h2, "notes": "; ".join(flags), "tool_note": note, "hits": []}


def run_salmonella(fastq, outdir, min_depth):
    outdir.mkdir(parents=True)
    env = RUNTIME / "ss2"
    _run([env / "bin/python", env / "bin/SeqSero2_package.py", "-m", "k", "-t", "5",
          "-i", fastq, "-d", outdir / "result"], env, outdir / "run.log")
    with open(outdir / "result/SeqSero_result.tsv", newline="") as fh:
        return summarize_salmonella(next(csv.DictReader(fh, delimiter="\t")))


RUNNERS = {"ecoli": ("대장균", run_ecoli), "salmonella": ("살모넬라", run_salmonella)}


def analyze(sample, src, species, workdir, min_depth):
    """샘플 하나를 분석한다. 실패해도 예외 대신 '오류' 행을 돌려준다."""
    label, runner = RUNNERS[species]
    workdir = Path(workdir).resolve() / species
    base = {"sample": sample, "species": label, "tool": "", "reads": 0, "status": ERROR,
            "serotype": "-", "O": "", "H1": "", "H2": "", "notes": "", "tool_note": "", "hits": []}
    fastq = workdir / "reads.fastq"
    try:
        shutil.rmtree(workdir, ignore_errors=True)
        workdir.mkdir(parents=True)
        base["reads"] = prepare_fastq(src, fastq)
        base.update(runner(fastq, workdir / "out", min_depth))
    except subprocess.TimeoutExpired:
        base["notes"] = "분석 시간이 초과되었습니다."
    except Exception as e:
        base["notes"] = str(e)
    finally:
        fastq.unlink(missing_ok=True)
    return base
