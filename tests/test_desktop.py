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
