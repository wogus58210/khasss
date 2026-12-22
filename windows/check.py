"""WSL 없이 윈도우에서 두 도구가 정답을 내는지 확인한다 (가상 read)."""
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests.test_serotyper import pick, reads, refs  # noqa: E402

root = Path(sys.argv[1]).resolve()
work = root / "check"
work.mkdir()
here = Path(__file__).resolve().parent


def tool(script, *args):
    p = subprocess.run([sys.executable, str(here / "toolrun.py"), str(script), *map(str, args)],
                       cwd=work, capture_output=True, text=True, errors="replace")
    if p.returncode:
        print("::error::" + (p.stdout + p.stderr)[-1500:].replace("\n", "%0A").replace("\r", ""))
        return False
    return True


def report(name, got, want):
    ok = want in got
    print(f"::{'notice' if ok else 'error'}::{name}: want {want} / got {got}")
    return ok


db = root / "serotypefinder_db"
ec = refs(db / "O_type.fsa", db / "H_type.fsa")
seqs = [next(s for k, s in ec.items() if k.startswith(g) and k.endswith(t))
        for g, t in (("wzx", "_O157"), ("wzy", "_O157"), ("fliC", "_H7"))]
(work / "ec.fastq").write_bytes(reads(seqs, 60))
(work / "ec").mkdir()
ok = tool(root / "stf/bin/serotypefinder", "-i", work / "ec.fastq", "-o", work / "ec", "-p", db, "-x")
if ok:
    rows = (work / "ec/results_tab.tsv").read_text().splitlines()[1:]
    ok = report("SerotypeFinder", ":".join(sorted({r.split("\t")[2] for r in rows}, reverse=True)), "O157:H7")
if not ok:
    p = subprocess.run(["kma", "-t_db", (db / "O_type").as_posix(), "-i", (work / "ec.fastq").as_posix(),
                        "-o", (work / "direct").as_posix()], capture_output=True, text=True, errors="replace")
    files = {f.name: f.stat().st_size for d in (db, work, work / "ec") for f in d.iterdir()}
    print("::warning::kma rc=%s %s %s" % (p.returncode, (p.stdout + p.stderr)[-1500:].replace("\n", "%0A"), files))

sal = refs(root / "ss2/seqsero2_db/H_and_O_and_specific_genes.fasta")
fq = reads(pick(sal, "O-4_wzx", "fliC_i_", "fljB_1,2_", "oafA-O-4_full"), 60).decode().split("\n")
(work / "sal.fasta").write_text("".join(f">{fq[i][1:]}\n{fq[i + 1]}\n" for i in range(0, len(fq) - 1, 4)))
ok2 = tool(root / "ss2/bin/SeqSero2_package.py", "-m", "k", "-t", "5", "-i", work / "sal.fasta", "-d", work / "sal")
if ok2:
    ok2 = report("SeqSero2", (work / "sal/SeqSero_result.tsv").read_text().splitlines()[1], "4:i:1,2")
sys.exit(not (ok and ok2))
