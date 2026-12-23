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
                               QFrame, QHBoxLayout, QHeaderView, QLabel, QMainWindow, QMessageBox,
                               QPlainTextEdit, QProgressBar, QPushButton, QSplitter, QTabWidget,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from . import core, samples
from .export import CAND_COLUMNS, HIT_COLUMNS, workbook

VERSION = "0.2.0"
SPECIES = [("ecoli", "대장균"), ("salmonella", "살모넬라")]
HEAD = ["샘플", "파일", "균종", "상태", "혈청형", "O", "H / H1", "H2", "read 수", "확인 사항"]
SPECIES_COL, STATUS_COL = 2, 3
# 상태 배지 색: (글자, 배경)
COLORS = {core.OK: ("#0f7b4f", "#dff3e6"), core.REVIEW: ("#8a5a00", "#fdf0d2"),
          core.FAIL: ("#9a2318", "#fbe0dd"), core.ERROR: ("#9a2318", "#fbe0dd"),
          "대기": ("#6b8086", "#eef2f4"), "분석 중": ("#0b6b74", "#dceff1")}
TABS = ["요약", "Reference 상세", "k-mer 점수", "도구 메시지"]
STYLE = """
* { font-family: 'Segoe UI','Malgun Gothic',sans-serif; color: #1b2a30; }
QMainWindow, QWidget#page { background: #eef2f4; }
QFrame#card { background: white; border: 1px solid #dde5e8; border-radius: 10px; }
QLabel#title { font-size: 16px; font-weight: 700; color: #0d2b31; }
QLabel#sub { color: #6b8086; font-size: 12px; }
QLabel#group { color: #6b8086; font-size: 11px; font-weight: 600; }
QPushButton { background: white; border: 1px solid #c3d0d4; border-radius: 6px; padding: 7px 13px; }
QPushButton:hover { background: #f2f7f8; border-color: #9fb4ba; }
QPushButton:disabled { color: #a8b8bd; border-color: #e2e9eb; background: white; }
QPushButton#primary { background: #0b6b74; color: white; border: 0; font-weight: 600; padding: 8px 20px; }
QPushButton#primary:hover { background: #0d7a84; }
QPushButton#primary:disabled { background: #b5cdd0; color: #eef5f6; }
QPushButton#ghost { border: 0; background: transparent; color: #4a6168; }
QPushButton#ghost:hover { background: #e4ecee; }
QPushButton#ghost:disabled { color: #a8b8bd; background: transparent; }
QTableWidget { background: white; border: 0; gridline-color: #eef2f4; outline: 0; }
QTableWidget::item { padding: 4px 6px; }
QTableWidget::item:selected { background: #e3f0f1; color: #11343a; }
QHeaderView::section { background: #f7fafb; border: 0; border-bottom: 1px solid #e3eaec;
                       padding: 9px 6px; font-weight: 600; color: #4a6168; }
QTabBar::tab { background: transparent; padding: 7px 14px; margin-right: 2px;
               border-bottom: 2px solid transparent; color: #6b8086; }
QTabBar::tab:selected { color: #0b6b74; border-bottom: 2px solid #0b6b74; font-weight: 600; }
QTabWidget::pane { border: 0; border-top: 1px solid #e3eaec; }
QPlainTextEdit { border: 0; background: white; }
QDoubleSpinBox, QComboBox { background: white; border: 1px solid #c3d0d4; border-radius: 6px; padding: 5px 7px; }
QComboBox:disabled, QDoubleSpinBox:disabled { color: #a8b8bd; background: #f7fafb; }
QProgressBar { border: 0; background: #dde5e8; border-radius: 4px; height: 8px;
               text-align: center; color: transparent; }
QProgressBar::chunk { background: #0b6b74; border-radius: 4px; }
QSplitter::handle { background: transparent; height: 10px; }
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


def badge(text):
    """표의 상태 칸에 넣는 알약 모양 표시. 행을 선택해도 색이 가려지지 않는다."""
    holder = QWidget()
    lay = QHBoxLayout(holder)
    lay.setContentsMargins(6, 0, 6, 0)
    label = QLabel(text)
    label.setAlignment(Qt.AlignCenter)
    lay.addWidget(label)
    lay.addStretch()
    holder.label = label
    return holder


def paint_badge(holder, text):
    fg, bg = COLORS.get(text, COLORS["대기"])
    holder.label.setText(text)
    holder.label.setStyleSheet(
        f"background:{bg}; color:{fg}; border-radius:9px; padding:3px 10px; font-weight:600;")


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"대장균 · 살모넬라 혈청형 분석 {VERSION}")
        self.resize(1280, 820)
        self.setAcceptDrops(True)
        self.items = []  # 표의 행 순서와 같다: {"name", "files", "result"}
        self.worker = None
        self.used_depth = {k: 20 for k, _ in SPECIES}

        def button(text, slot, name=""):
            b = QPushButton(text)
            b.clicked.connect(slot)
            if name:
                b.setObjectName(name)
            return b

        self.add_files = button("파일 추가", self.pick_files)
        self.add_folder = button("폴더 추가", self.pick_folder)
        self.remove = button("선택 삭제", self.remove_selected, "ghost")
        self.clear = button("모두 삭제", self.clear_all, "ghost")
        self.depth = {}
        for key, _ in SPECIES:
            spin = self.depth[key] = QDoubleSpinBox()
            spin.setRange(0, 1e6)
            spin.setDecimals(0)
            spin.setValue(20)
            spin.setSuffix("x")
            spin.setFixedWidth(78)
        self.start = button("분석 시작", self.run_analysis, "primary")
        self.stop = button("중지", self.stop_analysis, "ghost")
        self.save = button("Excel 저장", self.save_excel)

        page = QWidget(objectName="page")
        outer = QVBoxLayout(page)
        outer.setContentsMargins(14, 12, 14, 10)
        outer.setSpacing(10)
        outer.addLayout(self._header())
        outer.addWidget(self._toolbar())

        split = QSplitter(Qt.Vertical)
        split.addWidget(self._table_card())
        split.addWidget(self._detail_card())
        split.setSizes([460, 300])
        outer.addWidget(split, 1)
        outer.addLayout(self._footer())
        self.setCentralWidget(page)
        self.refresh()

    def _header(self):
        row = QHBoxLayout()
        box = QVBoxLayout()
        box.setSpacing(1)
        box.addWidget(QLabel("대장균 · 살모넬라 혈청형 분석", objectName="title"))
        box.addWidget(QLabel("Nanopore amplicon FASTQ · SerotypeFinder 2.0.2 / SeqSero2 1.3.2",
                             objectName="sub"))
        row.addLayout(box)
        row.addStretch()
        row.addWidget(QLabel(VERSION, objectName="sub"))
        return row

    def _toolbar(self):
        bar = QFrame(objectName="card")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(12, 9, 12, 9)
        lay.setSpacing(7)
        for w in (self.add_files, self.add_folder):
            lay.addWidget(w)
        line = QFrame(frameShape=QFrame.VLine)
        line.setStyleSheet("color:#dde5e8;")
        lay.addWidget(line)
        for w in (self.remove, self.clear):
            lay.addWidget(w)
        lay.addStretch()
        lay.addWidget(QLabel("최소 depth", objectName="group"))
        for key, text in SPECIES:
            lay.addWidget(QLabel(text, objectName="sub"))
            lay.addWidget(self.depth[key])
        lay.addSpacing(8)
        for w in (self.start, self.stop, self.save):
            lay.addWidget(w)
        return bar

    def _table_card(self):
        card = QFrame(objectName="card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(0, 0, 0, 0)
        self.table = QTableWidget(0, len(HEAD))
        self.table.setHorizontalHeaderLabels(HEAD)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(38)
        for col, width in enumerate((150, 56, 110, 100, 225, 64, 78, 64, 90)):
            self.table.setColumnWidth(col, width)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)  # 열 너비를 끌어서 조절
        header.setSectionResizeMode(len(HEAD) - 1, QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self.show_detail)
        lay.addWidget(self.table)
        return card

    def _detail_card(self):
        card = QFrame(objectName="card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(12, 8, 12, 8)
        self.detail_title = QLabel("", objectName="title")
        lay.addWidget(self.detail_title)
        self.detail = QTabWidget()
        mono = QFont("Consolas")
        mono.setStyleHint(QFont.Monospace)
        self.panes = {}
        for name in TABS:
            pane = self.panes[name] = QPlainTextEdit(readOnly=True)
            pane.setFont(mono)
            pane.setTabStopDistance(pane.fontMetrics().horizontalAdvance("0") * 14)
            self.detail.addTab(pane, name)
        lay.addWidget(self.detail)
        self.clear_detail()
        return card

    def _footer(self):
        row = QHBoxLayout()
        self.counts = {}
        for status in (core.OK, core.REVIEW, core.FAIL, core.ERROR):
            label = self.counts[status] = QLabel("")
            label.setStyleSheet(f"color:{COLORS[status][0]}; font-weight:600;")
            row.addWidget(label)
            row.addSpacing(10)
        row.addStretch()
        self.message = QLabel("Nanopore FASTQ 파일이나 폴더를 이 창에 끌어다 놓으세요.", objectName="sub")
        row.addWidget(self.message)
        self.bar = QProgressBar()
        self.bar.setFixedWidth(190)
        self.bar.hide()
        row.addWidget(self.bar)
        return row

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
            self.table.item(row, 8).setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.table.item(row, len(HEAD) - 1).setForeground(QColor("#6b8086"))
            font = self.table.item(row, 4).font()
            font.setBold(True)
            self.table.item(row, 4).setFont(font)
            combo = QComboBox()
            for key, text in SPECIES:
                combo.addItem(text, key)
            combo.currentIndexChanged.connect(lambda _, c=combo: self.reset_result(c))
            self.table.setCellWidget(row, SPECIES_COL, combo)
            self.table.setCellWidget(row, STATUS_COL, badge("대기"))
            paint_badge(self.table.cellWidget(row, STATUS_COL), "대기")
        self.message.setText(f"샘플 {len(found)}개를 추가했습니다. 균종을 확인하세요." if found
                             else "새로 추가할 FASTQ 파일이 없습니다 (.fastq, .fq, .gz).")
        self.refresh()

    def reset_result(self, combo):
        for row, it in enumerate(self.items):
            if self.table.cellWidget(row, SPECIES_COL) is combo and it["result"]:
                it["result"] = None
                self.show_result(row)
        self.refresh()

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
        self.worker.step.connect(self.on_step)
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
        paint_badge(self.table.cellWidget(row, STATUS_COL), "분석 중")
        self.message.setText(f"{self.items[row]['name']} 분석 중")

    def on_step(self, row, text):
        self.message.setText(f"{self.items[row]['name']} – {text}")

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
                paint_badge(self.table.cellWidget(row, STATUS_COL), "대기")
        self.bar.hide()
        check = sum(it["result"]["status"] != core.OK for it in done)
        self.message.setText(f"{len(self.items)}개 중 {len(done)}개를 분석했습니다. 확인이 필요한 샘플: {check}개")
        self.refresh()

    # ---- 결과 ----
    def set_text(self, row, col, text):
        self.table.item(row, col).setText(str(text))

    def show_result(self, row):
        r = self.items[row]["result"]
        values = [r[k] for k in ("serotype", "O", "H1", "H2", "reads", "notes")] if r else [""] * 6
        if r:
            values[4] = f"{r['reads']:,}"
        for col, v in enumerate(values, STATUS_COL + 1):
            self.set_text(row, col, v)
        self.table.item(row, len(HEAD) - 1).setToolTip(values[-1])
        paint_badge(self.table.cellWidget(row, STATUS_COL), r["status"] if r else "대기")
        self.update_counts()

    def update_counts(self):
        seen = [it["result"]["status"] for it in self.items if it["result"]]
        for status, label in self.counts.items():
            n = seen.count(status)
            label.setText(f"{status} {n}")
            label.setVisible(bool(n))

    def clear_detail(self):
        self.detail_title.setText("분석이 끝난 샘플을 고르면 여기에 결과가 나옵니다.")
        for pane in self.panes.values():
            pane.clear()

    def detail_text(self):
        """탭 전체의 글. 테스트와 복사용."""
        return "\n".join(p.toPlainText() for p in self.panes.values())

    def show_detail(self):
        rows = {i.row() for i in self.table.selectedIndexes()}
        r = self.items[min(rows)]["result"] if rows else None
        if not r:
            return self.clear_detail()
        self.detail_title.setText(f"{r['sample']}  ·  {r['serotype']}  [{r['status']}]")
        called = {h["target"]: h for h in reversed(r["hits"]) if h["target"]}
        lines = ["판정 근거"]
        for target in ("O", "H1", "H2", "H"):
            h = called.get(target)
            if h and h["serotype"] in (r.get(target), r.get("H1")):
                lines.append(f"  {target:<3}: {h['gene']:<6} {h['serotype']:<8} "
                             f"depth {h['depth']:>10,.1f}x   identity {h['identity']:>6.2f}%   "
                             f"coverage {h['coverage']:>6.2f}%")
        if len(lines) == 1:
            lines = ["판정에 쓰인 reference가 없습니다."]
        lines += ["", f"분석 도구   {r['tool'] or '-'}", f"read 수     {r['reads']:,}"]
        if r["notes"]:
            lines += ["", "확인 사항"] + ["  · " + n.strip() for n in r["notes"].split(";") if n.strip()]
        self.panes["요약"].setPlainText("\n".join(lines))

        cols = HIT_COLUMNS[1:] + HIT_COLUMNS[:1]  # 이름이 긴 Reference는 맨 뒤에
        hits = ["\t".join(t for _, t in cols)]
        hits += ["\t".join(str(h[k]) for k, _ in cols) for h in r["hits"]]
        self.panes["Reference 상세"].setPlainText("\n".join(hits) if r["hits"] else "결과가 없습니다.")

        if r.get("candidates"):
            score = ["cutoff를 넘은 항원 중 가장 높은 것을 고릅니다 (O는 25점, H는 40점).",
                     "같은 항원의 reference는 가장 높은 것만 적었습니다.", "",
                     "\t".join(t for _, t in CAND_COLUMNS)]
            score += ["\t".join(str(c[k]) for k, _ in CAND_COLUMNS) for c in r["candidates"]]
        else:
            score = ["살모넬라에서만 나옵니다."]
        self.panes["k-mer 점수"].setPlainText("\n".join(score))
        self.panes["도구 메시지"].setPlainText(r["tool_note"] or "도구가 남긴 메시지가 없습니다.")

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
        for w in (self.start, self.remove, self.clear):
            w.setEnabled(some and not busy)
        for row in range(len(self.items)):
            self.table.cellWidget(row, SPECIES_COL).setEnabled(not busy)
        self.stop.setEnabled(busy)
        self.save.setEnabled(not busy and any(it["result"] for it in self.items))
        self.update_counts()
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
