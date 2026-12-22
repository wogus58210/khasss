"""파일과 폴더에서 샘플을 찾는다. barcode별로 나뉜 FASTQ는 한 샘플로 묶는다."""
import re
from pathlib import Path

FASTQ = re.compile(r"\.(fastq|fq)(\.gz)?$", re.I)
BARCODE_DIR = re.compile(r"^barcode\d+$", re.I)
# MinKNOW 파일 이름: FAX00000_pass_barcode01_ab12cd34_ef56ab78_0.fastq.gz
CHUNK = re.compile(r"_(barcode\d+)_.+_\d+$", re.I)
SKIP_DIRS = {"fastq_fail", "unclassified", "mixed"}


def is_fastq(name):
    return bool(FASTQ.search(str(name)))


def stem(name):
    return FASTQ.sub("", Path(name).name) or "sample"


def find(paths):
    """경로 목록 → [(샘플 이름, [파일, ...])].

    barcodeNN 폴더 안의 파일과 MinKNOW가 번호를 붙여 나눈 파일만 합친다.
    그 밖의 파일은 하나가 샘플 하나다.
    """
    files = []
    for p in map(Path, paths):
        if p.is_dir():
            files += sorted(f for f in p.rglob("*") if f.is_file() and is_fastq(f)
                            and not SKIP_DIRS & {d.lower() for d in f.relative_to(p.parent).parts[:-1]})
        elif is_fastq(p):
            files.append(p)
    groups = {}
    for f in dict.fromkeys(files):
        chunk = CHUNK.search(stem(f))
        if BARCODE_DIR.match(f.parent.name):
            key, name = f.parent, f.parent.name
        elif chunk:
            key, name = (f.parent, chunk[1].lower()), chunk[1]
        else:
            key, name = f, stem(f)
        groups.setdefault(key, (name, []))[1].append(f)
    return list(groups.values())
