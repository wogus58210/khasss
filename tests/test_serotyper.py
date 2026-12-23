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


def run(tmp_path, data, species, min_depth=20, limit=None, part=""):
    src = tmp_path / "in"
    src.write_bytes(data)
    old = core.MAX_TOOL_READS
    core.MAX_TOOL_READS = limit or old
    try:
        return core.analyze("s", src, species, tmp_path / "w", min_depth, part=part)
    finally:
        core.MAX_TOOL_READS = old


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
    # 1위를 적되 2위가 가까우면 경고한다 (실제 시료 15개로 정한 2배 기준)
    assert r["status"] == core.REVIEW and r["O"] in ("O157", "O26"), r
    assert "1·2위가 가깝습니다" in r["notes"] and "O26" in r["notes"] and "O157" in r["notes"], r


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
    post = lambda files, **kw: c.post("/jobs", data=dict({"species": "ecoli", "files": files}, **kw))
    assert post([(io.BytesIO(b"x"), "a.txt")]).status_code == 400
    assert post([(io.BytesIO(good), "a.fastq")], min_depth_salmonella="nan").status_code == 400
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
        core.read_res(tmp_path / "x.res")


TYPHIMURIUM = ("O-4_wzx", "fliC_i_", "fljB_1,2_")


def test_salmonella_low_depth_is_not_called(tmp_path, sal):
    r = run(tmp_path, reads(pick(sal, *TYPHIMURIUM), 5), "salmonella")
    assert r["status"] == core.FAIL and r["serotype"] == "-" and "depth 부족" in r["notes"], r
    assert "Typhimurium" in r["notes"]


def test_salmonella_one_weak_gene_needs_review(tmp_path, sal):
    data = reads(pick(sal, *TYPHIMURIUM[:2]), 60) + reads(pick(sal, TYPHIMURIUM[2]), 5, 2)
    r = run(tmp_path, data, "salmonella")
    assert r["status"] == core.REVIEW and "depth 부족: H2 1,2" in r["notes"], r


def test_salmonella_mix_needs_review(tmp_path, sal):
    data = reads(pick(sal, *TYPHIMURIUM), 100) + reads(pick(sal, "O-7_wzy", "fliC_r_", "fljB_1,5_"), 30, 2)
    r = run(tmp_path, data, "salmonella")
    assert r["status"] == core.REVIEW, r
    for text in ("다른 O: 7", "다른 H1: r", "다른 H2: 1,5"):
        assert text in r["notes"], r["notes"]


@pytest.mark.parametrize("genes,o", [
    (("O-9,46_wbaV__", "O-9,46_wzy__"), "9,46"), (("O-3,10_wzx", "O-9,46_wzy__", "O-3,10_not"), "3,10"),
    (("O-3,10_wzx", "O-9,46_wzy__", "O-1,3,19_not"), "1,3,19"), (("O-9,46_wbaV__", "tyr-O-2"), "2"),
    (("O-9,46_wbaV__", "O-9,46,27_partial_wzy"), "9,46,27")])
def test_salmonella_multi_gene_o_groups(tmp_path, sal, genes, o):
    r = run(tmp_path, reads(pick(sal, *genes, "fliC_e,h", "fljB_1,5_"), 60), "salmonella")
    assert r["O"] == o and "depth 부족" not in r["notes"] and "혼합" not in r["notes"], r


def test_subsample_keeps_requested_count(tmp_path):
    src = tmp_path / "a.fasta"
    src.write_text("".join(f">r{i}\nACGT{i}\n" for i in range(1000)))
    dst, kept = core.subsample(src, tmp_path / "b.fasta", 1000, 100)
    assert (dst, kept) == (tmp_path / "b.fasta", 100)
    names = [l[1:] for l in dst.read_text().splitlines() if l.startswith(">")]
    assert len(names) == 100 and names[0] == "r0" and names[-1] == "r990"  # 전체에 고르게
    assert core.subsample(src, tmp_path / "c.fasta", 1000, 5000) == (src, 1000)


def test_big_sample_uses_fewer_reads_but_same_call(tmp_path, sal):
    data = reads(pick(sal, *TYPHIMURIUM), 60)
    r = run(tmp_path, data, "salmonella", limit=50)
    assert r["serotype"] == "Typhimurium (4:i:1,2)" and r["status"] == core.OK, r
    assert "고르게 뽑은 50개로 혈청형을 정했습니다" in r["notes"], r["notes"]
    assert max(h["depth"] for h in r["hits"]) > 50, "depth는 전체 read로 잰다"


def test_candidates_show_runner_up(tmp_path, sal):
    r = run(tmp_path, reads(pick(sal, *TYPHIMURIUM), 60), "salmonella")
    top = {}
    for c in r["candidates"]:
        top.setdefault(c["target"], c)
    assert top["H1"]["antigen"] == "i" and top["H2"]["antigen"] == "1,2" and top["O"]["antigen"] == "4", r["candidates"]
    assert all(c["score"] > 0 for c in r["candidates"])


def test_undetermined_target_is_a_hint_not_a_mixture(tmp_path, sal):
    # O 유전자를 일부만 넣어 SeqSero2가 O를 못 정하게 한다.
    data = reads(pick(sal, "fliC_i_", "fljB_1,2_"), 60) + reads([sal[next(
        k for k in sal if k.startswith("O-4_wzx"))][:260]], 300, 2)
    r = run(tmp_path, data, "salmonella")
    assert r["O"] in ("", "-"), r
    assert "참고 – O는 정해지지 않았지만 ref에서는 4가 가장 높음" in r["notes"], r["notes"]
    assert "혼합" not in r["notes"], r["notes"]


def test_candidate_scores_show_cutoff_and_other_antigens(tmp_path, sal):
    r = run(tmp_path, reads(pick(sal, *TYPHIMURIUM), 60), "salmonella")
    by = {}
    for c in r["candidates"]:
        by.setdefault(c["target"], []).append(c)
    assert [c["cutoff"] for c in by["O"]][0] == 25 and by["H1"][0]["cutoff"] == 40
    for target, call in (("O", "4"), ("H1", "i"), ("H2", "1,2")):
        rows = by[target]
        assert rows[0]["antigen"] == call and "SeqSero2 판정" in rows[0]["mark"], rows
        assert len({c["antigen"] for c in rows}) == len(rows), "같은 항원이 여러 줄 나오면 안 된다"
        assert all(c["score"] >= CUT or "cutoff 미만" in c["mark"] for c in rows for CUT in (rows[0]["cutoff"],))


def test_ecoli_without_any_hit_explains_why(tmp_path, sal):
    # 대장균 DB에 맞지 않는 read를 대장균으로 분석한다.
    r = run(tmp_path, reads(pick(sal, "fliC_i_"), 60), "ecoli")
    assert r["status"] == core.FAIL and "reference에 맞은 read가 하나도 없습니다" in r["notes"], r
    assert "super-accuracy" in r["notes"]


# ---- O와 H를 따로 증폭한 경우 ----

def test_h_only_does_not_complain_about_o(tmp_path, ec):
    """H amplicon만 넣은 행은 O가 없다고 경고하지 않는다."""
    r = run(tmp_path, reads(pick(ec, "fliC_"), 60), "ecoli", part="H")
    assert r["status"] == core.OK and r["H1"] and not r["O"], r
    assert "O type" not in r["notes"], r


def test_o_only_does_not_complain_about_h(tmp_path, ec):
    seqs = [next(s for k, s in ec.items() if k.startswith(g) and k.endswith("_O157"))
            for g in ("wzx", "wzy")]
    r = run(tmp_path, reads(seqs, 60), "ecoli", part="O")
    assert (r["O"], r["H1"], r["status"]) == ("O157", "", core.OK), r
    assert "H type" not in r["notes"], r


def test_partial_gene_falls_back_to_depth(tmp_path, ec):
    """amplicon이 유전자의 일부만 덮으면 SerotypeFinder가 못 보므로 depth로 견준다."""
    whole = next(s for k, s in ec.items() if k.startswith("wzx") and k.endswith("_O157"))
    part = whole[len(whole) // 3: len(whole) // 3 * 2]       # 가운데 3분의 1만
    r = run(tmp_path, reads([part], 400), "ecoli", min_depth={"O": 30, "H": 2}, part="O")
    assert r["O"] == "O157" and r["status"] == core.OK, r
    assert "SerotypeFinder의 판정이 아닙니다" in r["notes"], r
    assert all(h["by"] == "depth 비교" for h in r["hits"]), r["hits"][:3]


def test_merge_joins_o_and_h():
    o = {"sample": "M1", "part": "O", "status": core.OK, "O": "O156", "H1": "", "H2": "",
         "serotype": "O156:-", "reads": 10, "hits": [{"target": "O"}], "notes": "", "tool_note": ""}
    h = dict(o, part="H", O="", H1="H2", serotype="-:H2", reads=20, hits=[{"target": "H"}])
    m = core.merge([o, h])
    assert (m["serotype"], m["O"], m["H1"], m["reads"], len(m["hits"])) == ("O156:H2", "O156", "H2", 30, 2)
    assert m["status"] == core.OK


def test_merge_keeps_the_worst_status():
    a = {"part": "O", "status": core.OK, "O": "O156", "H1": "", "H2": "", "reads": 1,
         "hits": [], "notes": "a", "tool_note": "", "serotype": "O156:-"}
    b = dict(a, part="H", status=core.REVIEW, O="", H1="H2", notes="b")
    assert core.merge([a, b])["status"] == core.REVIEW
    assert core.merge([a, b])["notes"] == "a; b"


def test_margin_rule():
    assert core.pick({"O156": 352.0, "O6": 158.0}, 30, "O") == ("O156", [])
    call, flags = core.pick({"O156": 293.0, "O177": 285.0}, 30, "O")
    assert call == "O156" and "1·2위가 가깝습니다" in flags[0] and "1.03배" in flags[0]
    assert core.pick({"H19": 2.2}, 2, "H") == ("H19", [])
    assert core.pick({"O156": 5.0}, 30, "O")[0] == "-"
    assert core.pick({}, 30, "O")[0] == "-"


def test_log_tail_keeps_the_meaningful_lines(tmp_path):
    log = tmp_path / "run.log"
    log.write_text("serotypefinder:248: DeprecationWarning: Use shutil.which\n"
                   "Fatal Python error: Cannot recover from MemoryError\n"
                   "Python runtime state: initialized\n\n"
                   "Current thread 0x1a4 (most recent call first):\n"
                   "  <no Python frame>\n", encoding="utf-8")
    tail = core.log_tail(log)
    assert "MemoryError" in tail and "DeprecationWarning" not in tail
    assert core.log_tail(tmp_path / "없는파일") == "로그를 읽지 못했습니다"


def test_low_disk_space_is_reported(tmp_path, monkeypatch, ec):
    import shutil as sh
    Usage = type("U", (), {"free": 100 * 2 ** 20, "total": 0, "used": 0})
    monkeypatch.setattr(core.shutil, "disk_usage", lambda p: Usage())
    r = run(tmp_path, reads(pick(ec, "fliC_"), 10), "ecoli")
    assert r["status"] == core.ERROR and "디스크 여유 공간이 부족합니다" in r["notes"], r
    assert "0.1 GB" in r["notes"], r["notes"]
    assert sh.disk_usage  # 원래 함수는 그대로다


def test_deleted_program_file_is_reported(tmp_path, monkeypatch, ec):
    """회사 보안 정책이 exe 를 지우면 알 수 없는 오류로 죽는다. 무엇이 없는지 알려 준다."""
    monkeypatch.setattr(core, "NEEDED", core.NEEDED + ["usr/bin/없는파일.exe"])
    r = run(tmp_path, reads(pick(ec, "fliC_"), 10), "ecoli")
    assert r["status"] == core.ERROR, r
    assert "프로그램 파일이 없습니다" in r["notes"] and "없는파일.exe" in r["notes"], r["notes"]
    assert "보안" in r["notes"], r["notes"]
