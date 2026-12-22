"""실행: runtime/stf/bin/python -m pytest tests  (install.sh 실행 후)"""
import gzip
import io
import random
import time

import pytest
from openpyxl import load_workbook

from serotyper import app as web
from serotyper import core

STF = core.RUNTIME / "serotypefinder_db"
SS2 = core.RUNTIME / "ss2/seqsero2_db/H_and_O_and_specific_genes.fasta"


def refs(*paths):
    out, name = {}, None
    for path in paths:
        for line in open(path):
            if line.startswith(">"):
                name = line[1:].strip()
                out[name] = ""
            elif name:
                out[name] += line.strip().upper()
    return out


def reads(seqs, n, seed=1):
    """치환 2%, 삽입 1%, 결실 1%의 가상 Nanopore read."""
    rnd, comp, out = random.Random(seed), str.maketrans("ACGT", "TGCA"), []
    for seq in seqs:
        for _ in range(n):
            s = ""
            for b in seq:
                r = rnd.random()
                s += "" if r < .01 else rnd.choice("ACGT") if r < .03 else b + rnd.choice("ACGT") if r < .04 else b
            if rnd.random() < .5:
                s = s.translate(comp)[::-1]
            out.append(f"@r{len(out)}\n{s}\n+\n{'5' * len(s)}\n")
    return "".join(out).encode()


@pytest.fixture(scope="session")
def ec():
    return refs(STF / "O_type.fsa", STF / "H_type.fsa")


@pytest.fixture(scope="session")
def sal():
    return refs(SS2)


def pick(db, *prefixes):
    return [db[next(k for k in db if k.startswith(p))] for p in prefixes]


def run(tmp_path, data, species, min_depth=20):
    src = tmp_path / "in"
    src.write_bytes(data)
    return core.analyze("s", src, species, tmp_path / "w", min_depth)


@pytest.mark.parametrize("o,h", [("O157", "H7"), ("O26", "H11"), ("O111", "H8"), ("O103", "H2"),
                                 ("O121", "H19"), ("O145", "H28")])
def test_ecoli(tmp_path, ec, o, h):
    seqs = [next(s for k, s in ec.items() if k.startswith(g) and k.endswith("_" + t))
            for g, t in (("wzx", o), ("wzy", o), ("fliC", h))]
    r = run(tmp_path, gzip.compress(reads(seqs, 60)), "ecoli")
    assert (r["O"], r["H1"], r["status"], r["reads"]) == (o, h, core.OK, 180), r["notes"]


@pytest.mark.parametrize("genes,formula,name,status", [
    (("O-4_wzx", "fliC_i_", "fljB_1,2_", "oafA-O-4_full"), "4:i:1,2", "Typhimurium", core.OK),
    (("O-9,46_wbaV__", "tyr-O-9", "fliC_g,m_", "sdf"), "9:g,m:-", "Enteritidis", core.OK),
    (("O-9,46_wbaV__", "tyr-O-9", "fliC_g,m_"), "9:g,m:-", "Gallinarum or Enteritidis", core.REVIEW),
    (("O-4_wzx", "fliC_i_"), "4:i:-", "I 4,[5],12:i:-", core.REVIEW),
    (("O-8_wzy", "fliC_e,h", "fljB_1,2_"), "8:e,h:1,2", "Newport", core.OK),
    (("O-7_wzy", "fliC_r_", "fljB_1,5_"), "7:r:1,5", "Infantis", core.OK),
])
def test_salmonella(tmp_path, sal, genes, formula, name, status):
    r = run(tmp_path, gzip.compress(reads(pick(sal, *genes), 60)), "salmonella")
    assert f"{r['O']}:{r['H1']}:{r['H2']}" == formula, r
    assert r["serotype"] == f"{name} ({formula})" and r["status"] == status, r


def test_low_depth_is_not_called(tmp_path, ec):
    seqs = [next(s for k, s in ec.items() if k.endswith(t)) for t in ("_O157", "_H7")]
    r = run(tmp_path, reads(seqs, 5), "ecoli")
    assert r["status"] == core.FAIL and "depth 부족" in r["notes"], r


def test_mixed_sample_needs_review(tmp_path, ec):
    seqs = [next(s for k, s in ec.items() if k.endswith(t)) for t in ("_O157", "_O26", "_H7")]
    r = run(tmp_path, reads(seqs, 60), "ecoli")
    assert r["status"] == core.REVIEW and "O157" in r["O"] and "O26" in r["O"], r


@pytest.mark.parametrize("species", ["ecoli", "salmonella"])
def test_unrelated_reads(tmp_path, species):
    rnd = random.Random(3)
    r = run(tmp_path, reads(["".join(rnd.choices("ACGT", k=1200))], 60), species)
    assert r["status"] == core.FAIL, r


@pytest.mark.parametrize("data", [b"", b">x\nACGT\n", b"@r\nACGT\n+\n", gzip.compress(b"@r\nA\n+\n5\n" * 999)[:-12]])
def test_bad_input(tmp_path, data):
    r = run(tmp_path, data, "ecoli")
    assert r["status"] == core.ERROR and r["notes"]


def test_web(tmp_path, monkeypatch, ec):
    monkeypatch.setattr(web, "WORK", tmp_path)
    c = web.app.test_client()
    assert c.get("/").status_code == 200
    assert c.get("/jobs/none").status_code == 404
    seqs = [next(s for k, s in ec.items() if k.endswith(t)) for t in ("_O157", "_H7")]
    good = gzip.compress(reads(seqs, 60))
    post = lambda files, **kw: c.post("/jobs", data=dict({"species": "ecoli", "min_depth": "20", "files": files}, **kw))
    assert post([(io.BytesIO(b"x"), "a.txt")]).status_code == 400
    assert post([(io.BytesIO(good), "a.fastq")], min_depth="nan").status_code == 400
    assert post([(io.BytesIO(good), "a.fastq")], species="x").status_code == 400
    r = post([(io.BytesIO(good), "../=바코드01.fastq.gz"), (io.BytesIO(b"bad"), "barcode02.fastq")])
    url = "/jobs/" + r.json["id"]
    for _ in range(120):
        job = c.get(url).json
        if job["done"]:
            break
        time.sleep(.5)
    assert [x["status"] for x in job["rows"]] == [core.OK, core.ERROR], job
    ws = load_workbook(io.BytesIO(c.get(url + "/excel").data))["결과"]
    assert ws["A2"].value == "=바코드01" and ws["A2"].data_type == "s"
    assert ws["D2"].value == "O157:H7"


def test_failed_kma_is_an_error(tmp_path):
    (tmp_path / "x.res").touch()
    with pytest.raises(RuntimeError):
        core.read_depths(tmp_path / "x.res")
