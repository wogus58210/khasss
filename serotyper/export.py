"""결과 표의 열 정의와 Excel 저장."""
from openpyxl import Workbook
from openpyxl.styles import Font

COLUMNS = [("sample", "샘플"), ("species", "균종"), ("status", "상태"), ("serotype", "혈청형"),
           ("O", "O"), ("H1", "H / H1"), ("H2", "H2"), ("reads", "read 수"),
           ("notes", "확인 사항"), ("tool", "분석 도구"), ("tool_note", "도구 원문 Note")]
CAND_COLUMNS = [("target", "항목"), ("antigen", "항원"), ("score", "k-mer 점수"), ("cutoff", "cutoff"),
                ("mark", "비고"), ("ref", "Reference")]
HIT_COLUMNS = [("ref", "Reference"), ("target", "항목"), ("gene", "유전자"), ("serotype", "항원"),
               ("identity", "Identity %"), ("coverage", "Coverage %"), ("depth", "Depth"),
               ("by", "판정 방법")]


def workbook(rows, min_depths):
    """min_depths: {"ecoli_O": 30, "ecoli_H": 2, "salmonella": 20}"""
    wb = Workbook()
    ws = wb.active
    ws.title = "결과"
    detail = wb.create_sheet("Reference 상세")
    cand = wb.create_sheet("SeqSero2 후보 점수")

    def add(sheet, values):
        n = sheet.max_row + 1
        for col, v in enumerate(values, 1):
            cell = sheet.cell(n, col, v)
            if isinstance(v, str):
                cell.data_type = "s"  # '='로 시작하는 이름이 수식이 되지 않게 한다.

    for sheet, head in ((ws, [t for _, t in COLUMNS]), (detail, ["샘플"] + [t for _, t in HIT_COLUMNS]),
                        (cand, ["샘플"] + [t for _, t in CAND_COLUMNS])):
        for col, title in enumerate(head, 1):
            sheet.cell(1, col, title).font = Font(bold=True)
            sheet.column_dimensions[sheet.cell(1, col).column_letter].width = 20
        sheet.freeze_panes = "A2"
    for row in rows:
        add(ws, [row[k] for k, _ in COLUMNS])
        for h in row["hits"]:
            add(detail, [row["sample"]] + [h.get(k, "") for k, _ in HIT_COLUMNS])
        for c in row.get("candidates", ()):
            add(cand, [row["sample"]] + [c[k] for k, _ in CAND_COLUMNS])
    add(ws, ["최소 depth: 대장균 O {ecoli_O:g}x, 대장균 H {ecoli_H:g}x,"
             " 살모넬라 {salmonella:g}x".format(**min_depths)])
    return wb
