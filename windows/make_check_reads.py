"""빌드 확인용 가상 read를 만든다."""
import gzip
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import os  # noqa: E402

os.environ.setdefault("SEROTYPER_RUNTIME", r"C:\st\runtime")
from tests.test_serotyper import SS2, STF, pick, reads, refs  # noqa: E402

out = Path(sys.argv[1])
out.mkdir(parents=True)
ec = refs(STF / "O_type.fsa", STF / "H_type.fsa")
seqs = [next(s for k, s in ec.items() if k.endswith(t)) for t in ("_O157", "_H7")]
(out / "ec.fastq.gz").write_bytes(gzip.compress(reads(seqs, 60)))
(out / "sal.fq.gz").write_bytes(gzip.compress(reads(pick(refs(SS2), "O-4_wzx", "fliC_i_", "fljB_1,2_"), 60)))
