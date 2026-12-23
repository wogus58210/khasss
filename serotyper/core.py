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
import signal
import subprocess
import sys
import time
import zlib
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IS_WIN = sys.platform == "win32"
FROZEN = getattr(sys, "frozen", False)
RUNTIME = Path(os.environ.get("SEROTYPER_RUNTIME") or
               (Path(sys.executable).parent if FROZEN else ROOT) / "runtime")
TIMEOUT = 3600
THREADS = max(1, min(8, os.cpu_count() or 1))
# SeqSero2는 파일 전체의 k-mer를 메모리에 올린다. read 1,000개마다 약 0.15 GB가 들어
# Nanopore 한 barcode(수십만 read)를 그대로 주면 수십 GB가 필요하다.
# 혈청형 판정은 k-mer가 있는지만 보므로 고르게 뽑은 일부로 충분하다 (depth는 전체 read로 따로 잰다).
MAX_TOOL_READS = 5000
TOOLS_VERSION = "2"  # 도구나 DB를 바꾸면 올린다 (윈도우에서 다시 복사)

OK, REVIEW, FAIL, ERROR = "판정", "재확인", "판정불가", "오류"


class InputError(ValueError):
    pass


class Cancelled(Exception):
    pass


def _note(progress, text):
    """진행 단계를 화면에 알린다."""
    if progress:
        progress(text)


_safe = None


# 분석에 꼭 있어야 하는 파일. 하나라도 없으면 실행이 알 수 없는 오류로 죽는다.
NEEDED = ["usr/bin/kma.exe", "usr/bin/sh.exe"] if IS_WIN else ["stf/bin/kma"]
NEEDED += ["stf/bin/serotypefinder", "ss2/bin/SeqSero2_package.py",
           "serotypefinder_db/O_type.fsa", "ss2_kma/ref.comp.b"]


def missing_files():
    """사라진 프로그램 파일의 목록. 백신이나 보안 정책이 지우는 경우가 있다."""
    gone = [n for n in NEEDED if not (RUNTIME / n).exists()]
    if IS_WIN and FROZEN and not (Path(sys.executable).parent / "SerotyperTools.exe").exists():
        gone.append("SerotyperTools.exe")
    return gone


def check_install():
    gone = missing_files()
    if gone:
        where = Path(sys.executable).parent if FROZEN else RUNTIME
        raise InputError(
            f"프로그램 파일이 없습니다: {', '.join(gone[:4])}."
            f" 백신이나 보안 정책이 지웠을 수 있습니다. 압축을 다시 풀고,"
            f" 보안 담당자에게 '{where}' 폴더를 예외로 등록해 달라고 요청하세요")


def safe_root():
    """도구는 경로에 공백이나 한글이 있으면 실패한다.

    윈도우에서는 도구 스크립트와 DB를 C:\\ProgramData 아래로 한 번 복사해 쓴다.
    실행 파일(kma, sh)은 원래 폴더에 둔다.
    """
    global _safe
    if not IS_WIN:
        return RUNTIME
    if _safe:
        return _safe
    for base in (os.environ.get("PROGRAMDATA", r"C:\ProgramData"), r"C:\Users\Public"):
        dest = Path(base) / "Serotyper" / f"tools-{TOOLS_VERSION}"
        try:
            # 'ready' 표시만 보면, 복사해 둔 파일이 지워져도 알아채지 못한다.
            if not (dest / "ready").exists() or any(not (dest / n).exists() for n in NEEDED
                                                    if not n.startswith("usr/")):
                (dest / "ready").unlink(missing_ok=True)
                for name in ("ss2", "ss2_kma", "stf", "serotypefinder_db"):
                    shutil.copytree(RUNTIME / name, dest / name, dirs_exist_ok=True)
                (dest / "ready").touch()
            _safe = dest
            return dest
        except PermissionError:
            continue
    raise RuntimeError("도구를 준비할 폴더에 쓸 수 없습니다 (C:\\ProgramData, C:\\Users\\Public).")


def work_root():
    """분석 중간 파일을 둘 폴더 (윈도우 프로그램용)."""
    return safe_root().parent / "work" if IS_WIN else ROOT / "work"


def _open(path):
    with open(path, "rb") as fh:
        gz = fh.read(2) == b"\x1f\x8b"
    return (gzip.open if gz else open)(path, "rb")


def prepare_reads(srcs, dst, fasta=False, cancel=None):
    """FASTQ(.gz) 여러 개를 압축을 풀어 dst 하나로 합치고 read 수를 돌려준다.

    SeqSero2의 Nanopore 모드는 .gz를 읽지 못하고 FASTQ에는 seqtk가 필요해,
    fasta=True로 직접 바꿔서 넘긴다.
    """
    total = 0
    opener = (lambda f: gzip.open(f, "wb", compresslevel=1)) if str(dst).endswith(".gz") else \
        (lambda f: open(f, "wb"))
    with opener(dst) as fo:
        for src in srcs:
            name = f" ({Path(src).name})" if len(srcs) > 1 else ""
            n = 0
            try:
                with _open(src) as fi:
                    for line in fi:
                        line = line.rstrip(b"\r\n")
                        k = n % 4
                        if k == 0 and not line.startswith(b"@"):
                            raise InputError(f"FASTQ 형식이 아닙니다.{name}")
                        if not fasta:
                            fo.write(line + b"\n")
                        elif k == 0:
                            fo.write(b">" + line[1:] + b"\n")
                        elif k == 1:
                            fo.write(line + b"\n")
                        n += 1
                        if n % 40000 == 0 and cancel and cancel.is_set():
                            raise Cancelled
            except (EOFError, zlib.error, gzip.BadGzipFile) as e:
                raise InputError(f"압축 파일이 손상되었거나 복사가 덜 되었습니다.{name}") from e
            if n % 4:
                raise InputError(f"FASTQ가 중간에 잘렸습니다.{name}")
            total += n // 4
    if not total:
        raise InputError("read가 없는 빈 파일입니다.")
    return total


def subsample(src, dst, total, limit=None):
    """FASTA에서 전체에 고르게 limit개만 뽑아 dst에 쓴다.

    SeqSero2는 .gz를 읽지 못하므로, src가 압축돼 있으면 적더라도 풀어서 dst에 쓴다.
    """
    limit = limit or MAX_TOOL_READS
    packed = str(src).endswith(".gz")
    if total <= limit and not packed:
        return src, total
    step = total / max(limit, 1)
    kept = 0
    with _open(src) as fi, open(dst, "wb") as fo:
        for i in range(total):
            head, seq = fi.readline(), fi.readline()
            if total <= limit or int(i / step) >= kept:
                fo.write(head + seq)
                kept += 1
    return dst, kept


def _command(env_dir, script):
    if not IS_WIN:
        return [env_dir / "bin/python", env_dir / "bin" / script]
    path = safe_root() / env_dir.name / "bin" / script
    if FROZEN:
        return [Path(sys.executable).parent / "SerotyperTools.exe", path]
    return [sys.executable, ROOT / "windows/toolrun.py", path]


def _run(env_name, script, args, log, cancel=None):
    """env_name 환경에서 도구를 실행한다. script가 None이면 KMA를 직접 실행한다."""
    env_dir = RUNTIME / env_name
    bin_dir = RUNTIME / "usr/bin" if IS_WIN else env_dir / "bin"
    env = dict(os.environ, PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    env.pop("PYTHONPATH", None)
    kw = {}
    if IS_WIN:
        env.update(SEROTYPER_SH=str(bin_dir / "sh.exe"), PYTHONUTF8="1", LC_ALL="C.UTF-8")
        kw["creationflags"] = subprocess.CREATE_NO_WINDOW
    else:
        kw["start_new_session"] = True
    tool = _command(env_dir, script) if script else [bin_dir / ("kma.exe" if IS_WIN else "kma")]
    cmd = [str(c) for c in (*tool, *args)]
    with open(log, "w", encoding="utf-8") as fh:
        p = subprocess.Popen(cmd, env=env, cwd=Path(log).parent, stdin=subprocess.DEVNULL,
                             stdout=fh, stderr=subprocess.STDOUT, **kw)
        deadline = time.monotonic() + TIMEOUT
        while True:
            try:
                p.wait(0.3)
                break
            except subprocess.TimeoutExpired:
                cancelled = cancel and cancel.is_set()
                if cancelled or time.monotonic() > deadline:
                    _kill_tree(p)
                    if cancelled:
                        raise Cancelled from None
                    raise RuntimeError("분석 시간이 초과되었습니다.") from None
    if p.returncode:
        gone = missing_files()
        why = (f" 분석 도중 프로그램 파일이 사라졌습니다: {', '.join(gone[:4])}."
               " 백신이나 보안 정책이 지웠을 수 있습니다" if gone else f" {free_text(log)}")
        raise RuntimeError(f"{script or 'KMA'} 실행 실패 (코드 {p.returncode}): {log_tail(log)}.{why}")


def log_tail(log, lines=4):
    """로그의 마지막 여러 줄. 마지막 한 줄만 보면 '<no Python frame>' 처럼 뜻이 없다."""
    try:
        text = Path(log).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "로그를 읽지 못했습니다"
    kept = [ln.strip() for ln in text.splitlines() if ln.strip()]
    skip = ("warning:", "deprecationwarning", "futurewarning")
    body = [ln for ln in kept if not any(w in ln.lower() for w in skip)] or kept
    return " | ".join(body[-lines:]) or "메시지 없음"


def free_text(path):
    """작업 폴더의 디스크 여유 공간. 중간 파일이 쌓여 생기는 실패를 가려내려고 적는다."""
    try:
        free = shutil.disk_usage(Path(path).parent).free
    except OSError:
        return ""
    return f"({Path(path).anchor or '작업 폴더'} 남은 공간 {free / 2 ** 30:.1f} GB)"


def _kill_tree(p):
    """도구가 띄운 kma, sh까지 함께 끝낸다."""
    if IS_WIN:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        os.killpg(p.pid, signal.SIGKILL)
    p.wait()


# ---------- 대장균 ----------

def read_res(res_file):
    """KMA .res 파일에서 {ref 이름: (identity, coverage, depth)}를 읽는다."""
    with open(res_file) as fh:
        header = fh.readline().lstrip("#").strip().split("\t")
        if "Depth" not in header:  # KMA가 중간에 실패하면 빈 파일이 남는다. '검출 안 됨'으로 오해하면 안 된다.
            raise RuntimeError("KMA가 결과를 만들지 못했습니다.")
        cols = [header.index(c) for c in ("Template_Identity", "Template_Coverage", "Depth")]
        rows = (line.rstrip("\n").split("\t") for line in fh if line.strip())
        return {r[0].strip(): tuple(float(r[c]) for c in cols) for r in rows}


# O amplicon이 wzx의 일부만 덮으면 SerotypeFinder는 판정하지 못한다(coverage 기준 60%).
# 그때는 같은 DB에 KMA로 맞춰 depth를 견준다. 실제 시료 15개에서 1위가 2위의 2배 이상이면
# 기존 판정과 전부 일치했고, 1.5배 미만이면 전부 어긋났다. 그래서 2배를 기준으로 삼는다.
MARGIN = 2.0
# Nanopore read용 KMA 옵션. SerotypeFinder가 쓰는 -mrs 0.75는 오류가 많은 read를 거의 다 거른다.
KMA_NANO = ["-bcNano", "-mrs", "0.3", "-e", "1.0",
            "-gapopen", "-5", "-gapextend", "-1", "-penalty", "-3", "-reward", "1"]


def ecoli_type(ref):
    """SerotypeFinder ref 이름 → (유전자, 혈청형). 예: wzx_162_AB812065_O156 → ('wzx', 'O156')"""
    parts = ref.split("_")
    return parts[0], parts[-1]


def floor_of(min_depth, kind):
    """min_depth는 숫자이거나 {'O': 30, 'H': 2} 꼴이다."""
    if isinstance(min_depth, dict):
        return min_depth.get(kind, 0)
    return min_depth


def pick(best, min_depth, kind):
    """{혈청형: depth} → (판정, 경고 목록). 1위가 2위의 MARGIN배 이상일 때만 판정한다."""
    order = sorted(best.items(), key=lambda kv: (-kv[1], kv[0]))
    if not order:
        return "-", [f"{kind} type 검출 안 됨"]
    (top, d1), *rest = order
    if d1 < min_depth:
        return "-", [f"{kind} type depth 부족 (최고 {d1:.1f}x, 기준 {min_depth:g}x)"]
    d2 = rest[0][1] if rest else 0.0
    if d2 and d1 < d2 * MARGIN:
        return top, [f"{kind} type 1·2위가 가깝습니다 – {top} {d1:,.0f}x 대 {rest[0][0]} {d2:,.0f}x"
                     f" ({d1 / d2:.2f}배, 기준 {MARGIN:g}배)"]
    return top, []


def kma_o_depth(reads, outdir, cancel=None, progress=None):
    """SerotypeFinder의 O_type DB에 Nanopore 설정으로 직접 맞춘다. {ref: (identity, coverage, depth)}"""
    _note(progress, "O depth 계산 중")
    base = outdir / "o_depth"
    _run("stf", None, ["-t_db", safe_root() / "serotypefinder_db/O_type", "-i", reads,
                       "-o", base, "-t", THREADS] + KMA_NANO, outdir / "o_depth.log", cancel)
    return read_res(base.with_suffix(".res"))


def summarize_ecoli(results, depths, min_depth, kinds=("O", "H"), extra=None):
    """SerotypeFinder 결과 → 결과 행. extra는 O의 depth 비교 결과(없으면 쓰지 않는다)."""
    hits, calls, flags, notes = [], {}, [], []
    for kind, db in (("O", "O_type"), ("H", "H_type")):
        if kind not in kinds:
            continue
        found = results.get(db)
        found = found if isinstance(found, dict) else {}
        # 비슷한 allele끼리 read가 나뉘므로 혈청형+유전자별로 depth를 합친다.
        per_gene = defaultdict(float)
        for name, h in found.items():
            d = depths.get(name, 0.0)
            per_gene[h["serotype"], h["gene"]] += d
            hits.append({"target": kind, "ref": name, "gene": h["gene"], "serotype": h["serotype"],
                         "identity": h["identity"], "coverage": h["coverage"], "depth": round(d, 1),
                         "by": "SerotypeFinder"})
        best = defaultdict(float)
        for (sero, _), d in per_gene.items():
            best[sero] = max(best[sero], d)
        if not best and kind == "O" and extra:
            for name, (ident, cov, d) in extra.items():
                gene, sero = ecoli_type(name)
                best[sero] = max(best[sero], d)
                hits.append({"target": kind, "ref": name, "gene": gene, "serotype": sero,
                             "identity": ident, "coverage": cov, "depth": round(d, 1),
                             "by": "depth 비교"})
            if best:
                notes.append("O는 amplicon이 유전자의 일부만 덮어 SerotypeFinder의 coverage 기준(60%)에"
                             " 못 미쳤습니다. 같은 DB에 KMA로 맞춘 depth로 견주었습니다"
                             " – SerotypeFinder의 판정이 아닙니다")
        call, flag = pick(best, floor_of(min_depth, kind), kind)
        calls[kind] = call
        flags += flag
    hits.sort(key=lambda h: (h["target"] != "O", -h["depth"]))
    o, h = calls.get("O", ""), calls.get("H", "")
    if set(filter(None, calls.values())) <= {"-"}:
        status = FAIL
    else:
        status = REVIEW if flags else OK
    return {"species": "대장균", "tool": "SerotypeFinder 2.0.2", "status": status,
            "serotype": f"{o or '-'}:{h or '-'}",
            "O": "" if o == "-" else o, "H1": "" if h == "-" else h, "H2": "",
            "part": "".join(k for k in ("O", "H") if k in kinds),
            "notes": "; ".join(flags + notes), "hits": hits}


def run_ecoli(reads, outdir, min_depth, n_reads=0, cancel=None, progress=None, part=""):
    """part가 'O'면 O만, 'H'면 H만 본다. 비어 있으면 둘 다 본다."""
    kinds = ("O",) if part == "O" else ("H",) if part == "H" else ("O", "H")
    outdir.mkdir(parents=True)
    _note(progress, "SerotypeFinder 실행 중")
    _run("stf", "serotypefinder", ["-i", reads, "-o", outdir, "-p", safe_root() / "serotypefinder_db", "-x"],
         outdir / "run.log", cancel)
    data = json.loads((outdir / "data.json").read_text())
    depths, rows = {}, 0
    for db in ("O_type", "H_type"):
        for f in outdir.glob(f"kma_{db}_*.res"):
            found = read_res(f)
            rows += len(found)
            depths.update({name: v[2] for name, v in found.items()})
    extra = None
    sf = data["serotypefinder"]["results"]
    found_o = sf.get("O_type")
    if "O" in kinds and not (isinstance(found_o, dict) and found_o):
        extra = kma_o_depth(reads, outdir, cancel, progress)
    result = summarize_ecoli(sf, depths, min_depth, kinds, extra)
    if not rows and not extra:
        # SerotypeFinder는 KMA를 -mrs 0.75로 고정해 부른다. read 오류가 많으면 모두 걸러져
        # reference가 한 줄도 남지 않는다. 시료가 대장균이 아닌 경우와 구별되지 않는다.
        result["notes"] = "; ".join(filter(None, [
            "reference에 맞은 read가 하나도 없습니다 – 대장균이 아니거나, read 오류율이 높아"
            " SerotypeFinder의 기준(-mrs 0.75)을 넘지 못한 경우입니다."
            " Nanopore를 fast로 basecalling했다면 super-accuracy로 다시 만들어 시도해 보세요",
            result["notes"]]))
    return result


def merge(parts):
    """한 균주의 부분 결과(O 행, H 행)를 한 줄로 합친다."""
    parts = [p for p in parts if p]
    if len(parts) == 1:
        return dict(parts[0])
    out = dict(parts[0])
    out["O"] = next((p["O"] for p in parts if p.get("part") in ("O", "OH") and p.get("O")), "")
    out["H1"] = next((p["H1"] for p in parts if p.get("part") in ("H", "OH") and p.get("H1")), "")
    out["serotype"] = f"{out['O'] or '-'}:{out['H1'] or '-'}"
    out["reads"] = sum(p.get("reads", 0) for p in parts)
    out["hits"] = [h for p in parts for h in p.get("hits", [])]
    out["candidates"] = [c for p in parts for c in p.get("candidates", [])]
    out["notes"] = "; ".join(dict.fromkeys(n for p in parts for n in p.get("notes", "").split("; ") if n))
    out["tool_note"] = "\n".join(p.get("tool_note", "") for p in parts if p.get("tool_note"))
    out["part"] = "".join(dict.fromkeys("".join(p.get("part", "") for p in parts)))
    order = {OK: 0, REVIEW: 1, FAIL: 2, ERROR: 3}
    out["status"] = max((p["status"] for p in parts), key=lambda s: order.get(s, 9))
    return out


# ---------- 살모넬라 ----------

MIX_RATIO = 0.1  # 다른 항원의 depth가 판정 항원의 이 비율 이상이면 혼합 의심

# SeqSero2가 여러 유전자를 조합해 정하는 O group: 필요한 유전자 묶음(각 묶음에서 하나 이상)
_WBAV = ("O-9,46_wbaV",)
_WZY946 = ("O-9,46_wzy",)
O_GENES = {"2": [_WBAV], "9": [_WBAV], "9,46": [_WBAV, _WZY946], "9,46,27": [_WBAV, ("O-9,46,27_partial_wzy",)],
           "3,10": [("O-3,10_wzx",), _WZY946], "1,3,19": [("O-3,10_wzx",), _WZY946]}
# 함께 나와도 혼합이 아닌 O ref
O_RELATED = {"2": {"9", "9,46"}, "9": {"9,46"}, "9,46": {"9"}, "9,46,27": {"9", "9,46"},
             "3,10": {"1,3,19", "9,46"}, "1,3,19": {"3,10", "9,46"}, "4": {"9,46,27"}}


def salmonella_target(ref):
    """SeqSero2 ref 이름 → (항목, 유전자, 항원). 보조 유전자는 항목이 빈 문자열."""
    head, _, rest = ref.partition("_")
    if head in ("fliC", "fljB"):
        return ("H1" if head == "fliC" else "H2"), head, rest.split("_")[0]
    if head.startswith("O-"):
        return "O", re.split(r"_\d+$", rest)[0].strip("_").split("-from")[0], head[2:]
    return "", head, ""


def check_salmonella_depth(result, res, min_depth):
    """SeqSero2의 판정을 ref align depth로 확인한다. 혈청형 이름은 바꾸지 않는다."""
    hits, by_antigen = [], {"O": defaultdict(float), "H1": defaultdict(float), "H2": defaultdict(float)}
    for ref, (identity, coverage, depth) in res.items():
        target, gene, antigen = salmonella_target(ref)
        hits.append({"target": target, "ref": ref, "gene": gene, "serotype": antigen,
                     "identity": identity, "coverage": coverage, "depth": round(depth, 1),
                     "by": "SeqSero2 판정 확인"})
        # O-1,3,19_not_in_3,10 등은 짧은 구분용 표지라 O group depth에 넣지 않는다.
        if target and not (target == "O" and "not_in" in gene):
            by_antigen[target][antigen] += depth
    order = {"O": 0, "H1": 1, "H2": 2, "": 3}
    result["hits"] = sorted(hits, key=lambda h: (order[h["target"]], -h["depth"]))

    best_id = defaultdict(float)
    for ref, (identity, _c, depth) in res.items():
        target, gene, antigen = salmonella_target(ref)
        if target and depth >= by_antigen[target][antigen] * 0.5:
            best_id[target, antigen] = max(best_id[target, antigen], identity)

    called, low, flags = {}, [], []
    for target, found in by_antigen.items():
        call = result[target]
        if call in ("", "-"):
            # SeqSero2가 못 정한 항목은 혼합이 아니다. ref에서 가장 높은 것을 참고로 적는다.
            top = max(found, key=lambda a: found[a], default=None)
            if top is not None and found[top] >= max(min_depth, 1):
                flags.append(f"참고 – {target}는 정해지지 않았지만 ref에서는 {top}가 가장 높음"
                             f" ({found[top]:.0f}x, identity {best_id[target, top]:.0f}%)")
            continue
        if target == "O" and call in O_GENES:
            depth = min(sum(v[2] for ref, v in res.items() if ref.startswith(genes)) for genes in O_GENES[call])
        else:
            depth = found[call]
        called[target] = depth
        if depth < min_depth:
            low.append(f"{target} {call} {depth:.1f}x")
        ignore = {call} | (O_RELATED.get(call, set()) if target == "O" else set())
        limit = max(min_depth, 1, MIX_RATIO * (depth or 0))
        other = sorted((a for a, d in found.items() if a not in ignore and d >= limit), key=lambda a: -found[a])
        if other:
            flags.append(f"혼합 의심 – 다른 {target}: " + ", ".join(f"{a} ({found[a]:.0f}x)" for a in other))
    if low:
        flags.insert(0, "depth 부족: " + ", ".join(low))
    if flags:
        result["notes"] = "; ".join(flags + ([result["notes"]] if result["notes"] else []))
    if called and len(low) == len(called):
        result["notes"] = f"SeqSero2 결과 {result['serotype']}; " + result["notes"]
        result.update(status=FAIL, serotype="-", O="-", H1="-", H2="-")
    elif flags and result["status"] == OK:
        result["status"] = REVIEW
    return result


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


# SeqSero2가 항원을 인정하는 cutoff (SeqSero2_package.py의 get_kmer_dict)
CUTOFF = {"O": 25, "H1": 40, "H2": 40}


def read_scores(log_file, calls, top=5):
    """SeqSero2가 남긴 ref별 k-mer 점수를 항원별로 정리한다.

    점수만 보면 높은지 낮은지 알 수 없어, cutoff과 판정 여부를 함께 붙인다.
    같은 항원의 ref가 여러 개면 가장 높은 것만 남겨, 2순위는 '다른 항원'이 되게 한다.
    """
    best = {}
    try:
        for line in log_file.read_text(encoding="utf-8", errors="replace").splitlines():
            name, _, value = line.partition("\t")
            try:
                score = round(float(value), 1)
            except ValueError:
                continue
            target, _, antigen = salmonella_target(name)
            if target and score > best.get((target, antigen), (-1,))[0]:
                best[target, antigen] = (score, name)
    except OSError:
        return []
    out = []
    for target in ("O", "H1", "H2"):
        rows = sorted(((s, a, n) for (t, a), (s, n) in best.items() if t == target), reverse=True)
        for score, antigen, name in rows[:top]:
            mark = "← SeqSero2 판정" if antigen == calls.get(target) else ""
            if score < CUTOFF[target]:
                mark = (mark + " " if mark else "") + "cutoff 미만"
            out.append({"target": target, "antigen": antigen, "score": score,
                        "cutoff": CUTOFF[target], "mark": mark, "ref": name})
    return out


def run_salmonella(reads, outdir, min_depth, n_reads=0, cancel=None, progress=None):
    outdir.mkdir(parents=True)
    few, kept = subsample(reads, outdir / "sub.fasta", n_reads)
    _note(progress, f"SeqSero2 실행 중 (read {kept:,}개)")
    _run("ss2", "SeqSero2_package.py", ["-m", "k", "-t", "5", "-i", few, "-d", outdir / "result"],
         outdir / "run.log", cancel)
    with open(outdir / "result/SeqSero_result.tsv", newline="", encoding="utf-8") as fh:
        result = summarize_salmonella(next(csv.DictReader(fh, delimiter="\t")))
    result["candidates"] = read_scores(outdir / "result/SeqSero_log.txt",
                                       {k: result[k] for k in ("O", "H1", "H2")})
    if kept < n_reads:
        result["notes"] = "; ".join(filter(None, [
            f"SeqSero2는 read가 많을수록 메모리를 크게 쓰고 판정이 흔들려, 전체 {n_reads:,}개에서 "
            f"고르게 뽑은 {kept:,}개로 혈청형을 정했습니다 (depth는 전체 read로 쟀습니다)",
            result["notes"]]))
    _note(progress, "depth 계산 중")
    # Nanopore read는 오류가 많아 SerotypeFinder의 기본값(-mrs 0.75)으로는 대부분 걸러진다.
    _run("stf", None, ["-t_db", safe_root() / "ss2_kma/ref", "-i", reads, "-o", outdir / "kma",
                       "-t", THREADS, "-bcNano", "-mrs", "0.3", "-e", "1.0",
                       "-gapopen", "-5", "-gapextend", "-1", "-penalty", "-3", "-reward", "1"],
         outdir / "run.log", cancel)
    return check_salmonella_depth(result, read_res(outdir / "kma.res"), min_depth)


RUNNERS = {"ecoli": ("대장균", run_ecoli), "salmonella": ("살모넬라", run_salmonella)}


def analyze(sample, srcs, species, workdir, min_depth, cancel=None, keep=True, progress=None, part=""):
    """샘플 하나를 분석한다. 실패하면 '오류' 행을 돌려주고, 중지하면 Cancelled를 낸다.

    srcs는 FASTQ 경로 하나 또는 목록(한 샘플로 합침). keep=False면 중간 파일을 지운다.
    """
    srcs = list(srcs) if isinstance(srcs, (list, tuple)) else [srcs]
    label, runner = RUNNERS[species]
    workdir = Path(workdir).resolve() / species
    base = {"sample": sample, "species": label, "tool": "", "reads": 0, "status": ERROR,
            "serotype": "-", "O": "", "H1": "", "H2": "", "notes": "", "tool_note": "",
            "hits": [], "candidates": [], "part": part}
    fasta = species == "salmonella"
    # 중간 파일은 압축해 둔다. 원본의 몇 배가 되면 디스크가 금방 찬다.
    reads = workdir / ("reads.fasta.gz" if fasta else "reads.fastq.gz")
    try:
        shutil.rmtree(workdir, ignore_errors=True)
        workdir.mkdir(parents=True)
        need = sum(Path(f).stat().st_size for f in srcs) * 4
        free = shutil.disk_usage(workdir).free
        if free < max(need, 2 * 2 ** 30):
            raise InputError(
                f"디스크 여유 공간이 부족합니다 – 남은 공간 {free / 2 ** 30:.1f} GB,"
                f" 이 샘플에 필요한 공간 약 {need / 2 ** 30:.1f} GB."
                f" 중간 파일은 {workdir.anchor or workdir} 에 만들어집니다")
        check_install()
        _note(progress, "FASTQ 읽는 중")
        base["reads"] = prepare_reads(srcs, reads, fasta, cancel)
        extra = {"part": part} if species == "ecoli" else {}
        base.update(runner(reads, workdir / "out", min_depth, base["reads"], cancel, progress, **extra))
    except Cancelled:
        raise
    except Exception as e:
        base["notes"] = str(e) or type(e).__name__
        log = workdir / "out/run.log"
        if log.exists():
            base["tool_note"] = log.read_text(encoding="utf-8", errors="replace")[-3000:]
    finally:
        reads.unlink(missing_ok=True)
        if not keep:
            shutil.rmtree(workdir, ignore_errors=True)
    return base
