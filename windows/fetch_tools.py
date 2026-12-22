"""SeqSero2와 SerotypeFinder(파이썬 코드, OS 무관)를 bioconda에서 받는다."""
import io
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

import zstandard

BASE = "https://conda.anaconda.org/bioconda/noarch/"
root = Path(sys.argv[1])


def get(name):
    return io.BytesIO(urllib.request.urlopen(BASE + name, timeout=120).read())


def extract(tar, dest, prefixes):
    for m in tar:
        if m.name.startswith(prefixes) and m.isfile():
            out = dest / m.name.replace("python-scripts/", "bin/", 1)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(tar.extractfile(m).read())


z = zipfile.ZipFile(get("seqsero2-1.3.2-pyhdfd78af_0.conda"))
pkg = next(n for n in z.namelist() if n.startswith("pkg-"))
with tarfile.open(fileobj=zstandard.ZstdDecompressor().stream_reader(z.open(pkg)), mode="r|") as t:
    extract(t, root / "ss2", ("python-scripts/", "seqsero2_db/", "site-packages/version.py"))
v = root / "ss2/site-packages/version.py"
v.replace(root / "ss2/bin/version.py")
with tarfile.open(fileobj=get("serotypefinder-2.0.2-py312hdfd78af_1.tar.bz2"), mode="r:bz2") as t:
    extract(t, root / "stf", ("bin/", "python-scripts/"))
