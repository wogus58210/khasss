"""윈도우 프로그램 화면. 실행: python -m serotyper.desktop"""
import argparse
import json
import shutil
import sys
import threading
import uuid
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QDoubleSpinBox, QFileDialog,
                               QHBoxLayout, QHeaderView, QLabel, QMainWindow, QMessageBox, QPlainTextEdit,
                               QProgressBar, QPushButton, QSplitter, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from . import core, samples
from .export import CAND_COLUMNS, HIT_COLUMNS, workbook

VERSION = "0.1.3"
SPECIES = [("ecoli", "대장균"), ("salmonella", "살모넬라")]
HEAD = ["샘플", "파일", "균종", "상태", "혈청형", "O", "H / H1", "H2", "read 수", "확인 사항"]
SPECIES_COL, STATUS_COL = 2, 3
COLORS = {core.OK: ("#dcf0e2", "#175c30"), core.REVIEW: ("#fdeec8", "#6f4a00"),
          core.FAIL: ("#f9dcd9", "#8a1f16"), core.ERROR: ("#f9dcd9", "#8a1f16")}
STYLE = """
QMainWindow, QWidget { background: #f3f6f7; color: #17252b; }
QTableWidget, QPlainTextEdit, QComboBox, QDoubleSpinBox { background: white; }
QTableWidget, QPlainTextEdit { border: 1px solid #d5dee1; gridline-color: #e6ecee; }
QHeaderView::section { background: #e9eff1; border: 0; border-right: 1px solid #d5dee1; padding: 6px; font-weight: 600; }
QPushButton { background: white; border: 1px solid #9babb1; border-radius: 5px; padding: 7px 14px; }
QPushButton:hover { background: #e9eff1; }
QPushButton:disabled { color: #9babb1; border-color: #d5dee1; }
QPushButton#primary { background: #0b6b74; color: white; border-color: #0b6b74; font-weight: 600; }
QPushButton#primary:disabled { background: #9cc0c4; border-color: #9cc0c4; }
"""


class Worker(QThread):
    started_row = Signal(int)
    step = Signal(int, str)
    finished_row = Signal(int, dict)
    failed = Signal(str)

    def __init__(self, tasks, min_depths):
        super().__init__()
        self.tasks, self.min_depths, self.cancel = tasks, min_depths, threading.Event()

    def run(self):
        folder = None
        try:
            folder = core.work_root() / uuid.uuid4().hex[:12]
            for row, name, files, species in self.tasks:
                self.started_row.emit(row)
                self.finished_row.emit(row, core.analyze(
                    name, files, species, folder / str(row), self.min_depths[species], self.cancel,
                    keep=False, progress=lambda text, r=row: self.step.emit(r, text)))
        except core.Cancelled:
            pass
        except Exception as e:
            self.failed.emit(str(e))
        finally:
            if folder:
                shutil.rmtree(folder, ignore_errors=True)


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"대장균 · 살모넬라 혈청형 분석 {VERSION}")
        self.resize(1240, 760)
        self.setAcceptDrops(True)
        self.items = []  # 표의 행 순서와 같다: {"name", "files", "result"}
        self.worker = None

        def button(text, slot, primary=False):
            b = QPushButton(text)
            b.clicked.connect(slot)
            if primary:
                b.setObjectName("primary")
            return b

        self.add_files = button("파일 추가", self.pick_files)
        self.add_folder = button("폴더 추가", self.pick_folder)
        self.all_species = QComboBox()
        self.all_species.addItem("균종 한꺼번에 바꾸기")
        self.all_species.addItems([t for _, t in SPECIES])
        self.all_species.activated.connect(self.set_all_species)
        self.remove = button("선택 삭제", self.remove_selected)
        self.clear = button("모두 삭제", self.clear_all)
        self.depth = {}
        for key, _ in SPECIES:
            spin = self.depth[key] = QDoubleSpinBox()
            spin.setRange(0, 1e6)
            spin.setDecimals(0)
            spin.setValue(20)
            spin.setSuffix("x")
        self.start = button("분석 시작", self.run_analysis, True)
        self.stop = button("중지", self.stop_analysis)
        self.save = button("Excel 저장", self.save_excel)

        top = QHBoxLayout()
        for w in (self.add_files, self.add_folder, self.remove, self.clear, self.all_species):
            top.addWidget(w)
        top.addStretch()
        top.addWidget(QLabel("최소 depth"))
        for key, text in SPECIES:
            top.addWidget(QLabel(text))
            top.addWidget(self.depth[key])
        for w in (self.start, self.stop, self.save):
            top.addWidget(w)

        self.table = QTableWidget(0, len(HEAD))
        self.table.setHorizontalHeaderLabels(HEAD)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setDefaultSectionSize(34)
        for col, width in enumerate((170, 60, 110, 90, 230, 80, 80, 80, 80)):
            self.table.setColumnWidth(col, width)
        self.table.horizontalHeader().setSectionResizeMode(len(HEAD) - 1, QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self.show_detail)
        self.detail = QPlainTextEdit(readOnly=True)
        self.detail.setPlaceholderText("분석이 끝난 샘플을 고르면 reference별 결과와 도구 메시지가 나옵니다.")
        mono = QFont("Consolas")
        mono.setStyleHint(QFont.Monospace)
        self.detail.setFont(mono)
        split = QSplitter(Qt.Vertical)
        split.addWidget(self.table)
        split.addWidget(self.detail)
        split.setSizes([470, 190])

        self.message = QLabel("Nanopore FASTQ 파일이나 폴더를 이 창에 끌어다 놓으세요.")
        self.bar = QProgressBar()
        self.bar.setFixedWidth(240)
        self.bar.hide()
        bottom = QHBoxLayout()
        bottom.addWidget(self.message, 1)
        bottom.addWidget(self.bar)

        box = QWidget()
        layout = QVBoxLayout(box)
        layout.addLayout(top)
        layout.addWidget(split, 1)
        layout.addLayout(bottom)
        self.setCentralWidget(box)
        self.refresh()

    # ---- 입력 ----
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() and not self.worker:
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.add([u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()])

    def pick_files(self):
        self.add(QFileDialog.getOpenFileNames(self, "FASTQ 파일", "", "FASTQ (*.fastq *.fq *.fastq.gz *.fq.gz)")[0])

    def pick_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "FASTQ가 있는 폴더")
        if folder:
            self.add([folder])

    def add(self, paths):
        if not paths or self.worker:
            return
        have = {f for it in self.items for f in it["files"]}
        found = [(n, [f for f in fs if f not in have]) for n, fs in samples.find(paths)]
        found = [(n, fs) for n, fs in found if fs]
        for name, files in found:
            row = self.table.rowCount()
            self.table.insertRow(row)
            self.items.append({"name": name, "files": files, "result": None})
            for col in range(len(HEAD)):
                self.table.setItem(row, col, QTableWidgetItem(""))
            self.set_text(row, 0, name)
            self.table.item(row, 0).setToolTip("\n".join(map(str, files[:20])))
            self.set_text(row, 1, f"{len(files)}개")
            combo = QComboBox()
            for key, text in SPECIES:
                combo.addItem(text, key)
            combo.currentIndexChanged.connect(lambda _, c=combo: self.reset_result(c))
            self.table.setCellWidget(row, SPECIES_COL, combo)
            self.set_text(row, STATUS_COL, "대기")
        self.message.setText(f"샘플 {len(found)}개를 추가했습니다. 균종을 확인하세요." if found
                             else "새로 추가할 FASTQ 파일이 없습니다 (.fastq, .fq, .gz).")
        self.refresh()

    def reset_result(self, combo):
        for row, it in enumerate(self.items):
            if self.table.cellWidget(row, SPECIES_COL) is combo and it["result"]:
                it["result"] = None
                self.show_result(row)
        self.refresh()

    def set_all_species(self, index):
        for row in range(len(self.items) if index else 0):
            self.table.cellWidget(row, SPECIES_COL).setCurrentIndex(index - 1)
        self.all_species.setCurrentIndex(0)

    def remove_selected(self):
        for row in sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True):
            del self.items[row]
            self.table.removeRow(row)
        self.refresh()

    def clear_all(self):
        self.items.clear()
        self.table.setRowCount(0)
        self.refresh()

    # ---- 분석 ----
    def run_analysis(self):
        tasks = [(row, it["name"], it["files"], self.table.cellWidget(row, SPECIES_COL).currentData())
                 for row, it in enumerate(self.items)]
        for row, it in enumerate(self.items):
            it["result"] = None
            self.show_result(row)
        self.used_depth = {k: w.value() for k, w in self.depth.items()}
        self.bar.setRange(0, len(tasks))
        self.bar.setValue(0)
        self.bar.show()
        self.worker = Worker(tasks, self.used_depth)
        self.worker.started_row.connect(self.on_started)
        self.worker.step.connect(lambda row, text: self.set_text(row, STATUS_COL, text))
        self.worker.finished_row.connect(self.on_result)
        self.worker.failed.connect(lambda m: QMessageBox.critical(self, "분석 오류", m))
        self.worker.finished.connect(self.on_done)
        self.message.setText("분석을 준비하고 있습니다. 처음 한 번은 도구를 복사하느라 조금 더 걸립니다.")
        self.refresh()
        self.worker.start()

    def stop_analysis(self):
        self.worker.cancel.set()
        self.stop.setEnabled(False)
        self.message.setText("중지하고 있습니다.")

    def on_started(self, row):
        self.set_text(row, STATUS_COL, "분석 중")
        self.message.setText(f"{self.items[row]['name']} 분석 중")

    def on_result(self, row, result):
        self.items[row]["result"] = result
        self.show_result(row)
        self.bar.setValue(self.bar.value() + 1)
        self.show_detail()

    def on_done(self):
        self.worker.wait()
        self.worker = None
        done = [it for it in self.items if it["result"]]
        for row, it in enumerate(self.items):
            if not it["result"]:
                self.set_text(row, STATUS_COL, "대기")
        self.bar.hide()
        check = sum(it["result"]["status"] != core.OK for it in done)
        self.message.setText(f"{len(self.items)}개 중 {len(done)}개를 분석했습니다. 확인이 필요한 샘플: {check}개")
        self.refresh()

    # ---- 결과 ----
    def set_text(self, row, col, text):
        self.table.item(row, col).setText(str(text))

    def show_result(self, row):
        r = self.items[row]["result"]
        values = [r[k] for k in ("status", "serotype", "O", "H1", "H2", "reads", "notes")] if r else ["대기"] + [""] * 6
        for col, v in enumerate(values, STATUS_COL):
            self.set_text(row, col, v)
        self.table.item(row, len(HEAD) - 1).setToolTip(values[-1])
        item, plain = self.table.item(row, STATUS_COL), QTableWidgetItem()
        bg, fg = COLORS[r["status"]] if r else (None, None)
        item.setBackground(QColor(bg) if bg else plain.background())
        item.setForeground(QColor(fg) if fg else plain.foreground())

    def show_detail(self):
        rows = {i.row() for i in self.table.selectedIndexes()}
        r = self.items[min(rows)]["result"] if rows else None
        if not r:
            return self.detail.clear()
        lines = [f"{r['sample']}  {r['serotype']}  [{r['status']}]  {r['tool']}"]
        if r["notes"]:
            lines += ["", "확인 사항: " + r["notes"]]
        if r["hits"]:
            cols = HIT_COLUMNS[1:] + HIT_COLUMNS[:1]  # 이름이 긴 Reference는 맨 뒤에
            lines += ["", "\t".join(t for _, t in cols)]
            lines += ["\t".join(str(h[k]) for k, _ in cols) for h in r["hits"]]
            if r.get("candidates"):
                lines += ["", "SeqSero2 k-mer 점수 – cutoff를 넘은 항원 중 가장 높은 것을 고릅니다"
                              " (O는 25점, H는 40점). 같은 항원의 reference는 가장 높은 것만 적었습니다.",
                          "\t".join(t for _, t in CAND_COLUMNS)]
                lines += ["\t".join(str(c[k]) for k, _ in CAND_COLUMNS) for c in r["candidates"]]
            self.detail.setTabStopDistance(self.detail.fontMetrics().horizontalAdvance("0") * 16)
        if r["tool_note"]:
            lines += ["", "도구 메시지:", r["tool_note"]]
        self.detail.setPlainText("\n".join(lines))

    def save_excel(self):
        path = QFileDialog.getSaveFileName(self, "Excel 저장", "혈청형_결과.xlsx", "Excel (*.xlsx)")[0]
        if path:
            self.write_excel(path)

    def write_excel(self, path):
        try:
            workbook([it["result"] for it in self.items if it["result"]], self.used_depth).save(path)
        except OSError as e:
            QMessageBox.warning(self, "저장 실패", f"파일이 Excel에서 열려 있으면 닫고 다시 저장하세요.\n{e}")
        else:
            self.message.setText(f"저장했습니다: {path}")

    def refresh(self):
        busy, some = self.worker is not None, bool(self.items)
        for w in (self.add_files, self.add_folder, *self.depth.values()):
            w.setEnabled(not busy)
        for w in (self.start, self.remove, self.clear, self.all_species):
            w.setEnabled(some and not busy)
        for row in range(len(self.items)):
            self.table.cellWidget(row, SPECIES_COL).setEnabled(not busy)
        self.stop.setEnabled(busy)
        self.save.setEnabled(not busy and any(it["result"] for it in self.items))
        self.show_detail()

    def closeEvent(self, e):
        if self.worker:
            self.worker.cancel.set()
            self.worker.wait()
        e.accept()


def make_app():
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    app.setFont(QFont("Malgun Gothic", 10))
    app.setStyleSheet(STYLE)
    return app


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--check", nargs="+", metavar="균종=파일", help="창 없이 분석해 --out에 JSON으로 저장 (빌드 확인용)")
    p.add_argument("--out")
    a = p.parse_args()
    if a.check:
        rows = []
        for i, item in enumerate(a.check):
            species, path = item.split("=", 1)
            for name, files in samples.find([path]):
                rows.append(core.analyze(name, files, species, core.work_root() / f"check{i}", 20, keep=False))
        Path(a.out).write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        return 0
    app = make_app()
    w = Window()
    w.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
