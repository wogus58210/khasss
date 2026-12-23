import gzip
import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
from openpyxl import load_workbook  # noqa: E402

from serotyper import core, desktop, samples  # noqa: E402
from tests.test_serotyper import ec, pick, reads, sal  # noqa: E402,F401


def test_find_groups_barcodes(tmp_path):
    for f in ("run/fastq_pass/barcode01/a_0.fastq.gz", "run/fastq_pass/barcode01/a_1.fastq.gz",
              "run/fastq_pass/unclassified/a_0.fastq.gz", "run/fastq_fail/barcode01/a_0.fastq.gz",
              "x/FAX1_pass_barcode02_ab_cd_0.fastq.gz", "x/FAX1_pass_barcode02_ab_cd_1.fastq.gz",
              "x/시료 A.fq", "x/barcode03.fastq.gz", "x/memo.txt"):
        p = tmp_path / f
        p.parent.mkdir(parents=True, exist_ok=True)
        p.touch()
    got = sorted((n, len(fs)) for n, fs in samples.find([tmp_path / "run", tmp_path / "x"]))
    assert got == [("barcode01", 2), ("barcode02", 2), ("barcode03", 1), ("시료 A", 1)]
    assert [(n, len(f)) for n, f in samples.find([tmp_path / "run/fastq_pass/barcode01"])] == [("barcode01", 2)]


def wait(app, window):
    end = time.time() + 120
    while window.worker and time.time() < end:
        app.processEvents()
        time.sleep(.01)
    assert not window.worker


def test_window(tmp_path, ec, sal):
    folder = tmp_path / "한글 폴더"
    chunk = folder / "barcode01"
    chunk.mkdir(parents=True)
    seqs = [next(s for k, s in ec.items() if k.endswith(t)) for t in ("_O157", "_H7")]
    for i, seq in enumerate(seqs):
        (chunk / f"part_{i}.fastq.gz").write_bytes(gzip.compress(reads([seq], 60)))
    (folder / "살모넬라 1.fq").write_bytes(reads(pick(sal, "O-4_wzx", "fliC_i_", "fljB_1,2_"), 60).rstrip())
    (folder / "z손상.fastq.gz").write_bytes(gzip.compress(b"@r\nA\n+\n5\n" * 999)[:-12])
    app = desktop.make_app()
    w = desktop.Window()
    w.show()
    w.add([str(folder)])
    w.add([str(folder)])  # 두 번 넣어도 겹치지 않는다
    row = {it["name"]: i for i, it in enumerate(w.items)}
    assert set(row) == {"barcode01", "살모넬라 1", "z손상"}
    w.table.cellWidget(row["살모넬라 1"], desktop.SPECIES_COL).setCurrentIndex(1)
    assert not w.counts[core.OK].isVisible()
    w.run_analysis()
    assert not w.start.isEnabled() and w.stop.isEnabled()
    wait(app, w)
    got = {it["name"]: it["result"] for it in w.items}
    assert got["barcode01"]["serotype"] == "O157:H7" and got["barcode01"]["reads"] == 120, got
    assert got["살모넬라 1"]["serotype"] == "Typhimurium (4:i:1,2)", got
    assert got["z손상"]["status"] == core.ERROR
    assert w.counts[core.OK].text() == "판정 2" and w.counts[core.ERROR].text() == "오류 1"
    assert w.table.cellWidget(row["barcode01"], desktop.STATUS_COL).label.text() == core.OK
    w.table.selectRow(row["barcode01"])
    assert "fliC" in w.detail_text() and "판정 근거" in w.panes["요약"].toPlainText()
    if os.environ.get("SHOT"):
        app.processEvents()
        w.grab().save(os.environ["SHOT"])
    w.write_excel(tmp_path / "결과.xlsx")
    assert load_workbook(tmp_path / "결과.xlsx")["결과"].max_row == 5
    # 균종을 바꾸면 예전 결과가 남지 않는다
    w.table.cellWidget(row["barcode01"], desktop.SPECIES_COL).setCurrentIndex(1)
    assert w.items[row["barcode01"]]["result"] is None
    # 중지
    w.run_analysis()
    w.stop_analysis()
    wait(app, w)
    assert not all(it["result"] for it in w.items) and w.start.isEnabled()
    w.close()
    left = core.work_root()
    assert not left.exists() or not any(d.is_dir() and len(d.name) == 12 for d in left.iterdir())


def test_o_and_h_rows_make_one_strain(tmp_path, ec):
    """O barcode와 H barcode에 같은 샘플 이름을 주면 한 균주로 묶인다."""
    folder = tmp_path / "분리증폭"
    folder.mkdir()
    wzx, wzy, flic = [next(s for k, s in ec.items() if k.startswith(g) and k.endswith("_" + t))
                      for g, t in (("wzx", "O157"), ("wzy", "O157"), ("fliC", "H7"))]
    (folder / "barcode25.fastq.gz").write_bytes(gzip.compress(reads([wzx, wzy], 60)))
    (folder / "barcode41.fastq.gz").write_bytes(gzip.compress(reads([flic], 60)))
    app = desktop.make_app()
    w = desktop.Window()
    w.add([str(folder)])
    row = {it["name"]: i for i, it in enumerate(w.items)}
    for name, part, sample in (("barcode25", "O", "M664"), ("barcode41", "H", "M664")):
        w.table.cellWidget(row[name], desktop.PART_COL).setCurrentIndex(
            [k for k, _ in desktop.PARTS].index(part))
        w.table.item(row[name], 0).setText(sample)
    assert list(w.groups()) == ["M664"]
    # 같은 내용을 목록 파일로도 채울 수 있다
    for name in ("M664",):
        pass
    (tmp_path / "목록.csv").write_text("barcode,샘플,구분\nbarcode25,M664,O\nbarcode41,M664,H\n",
                                      encoding="utf-8")
    w.table.item(row["barcode25"], 0).setText("barcode25")
    w.table.cellWidget(row["barcode25"], desktop.PART_COL).setCurrentIndex(0)
    w.load_list_file(tmp_path / "목록.csv")
    assert list(w.groups()) == ["M664"]
    assert w.table.cellWidget(row["barcode25"], desktop.PART_COL).currentData() == "O"
    w.run_analysis()
    wait(app, w)
    merged = w.results()
    assert len(merged) == 1 and merged[0]["serotype"] == "O157:H7", merged
    assert merged[0]["reads"] == 180 and merged[0]["status"] == core.OK
    # 결과는 묶음의 첫 행에만 적는다
    first, second = (row["barcode25"], row["barcode41"]) if row["barcode25"] < row["barcode41"] \
        else (row["barcode41"], row["barcode25"])
    sero = desktop.HEAD.index("혈청형")
    assert w.table.item(first, sero).text() == "O157:H7"
    assert w.table.item(second, sero).text() == ""
    assert w.counts[core.OK].text() == "판정 1"
    if os.environ.get("SHOT2"):
        w.show()
        w.table.selectRow(first)
        app.processEvents()
        w.grab().save(os.environ["SHOT2"])
    w.write_excel(tmp_path / "결과.xlsx")
    assert load_workbook(tmp_path / "결과.xlsx")["결과"].max_row == 3   # 머리글 + 균주 1 + 안내
    w.close()
