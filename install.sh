#!/usr/bin/env bash
# SeqSero2와 SerotypeFinder는 요구하는 Biopython 버전이 달라 환경을 나눠 설치합니다.
set -euo pipefail
cd "$(dirname "$0")"
RUNTIME="${SEROTYPER_RUNTIME:-$PWD/runtime}"
MM="${MICROMAMBA:-$(command -v micromamba || command -v mamba || command -v conda || true)}"
[ -n "$MM" ] || { echo "micromamba, mamba, conda 중 하나가 필요합니다." >&2; exit 1; }
DB_COMMIT=d9be114411a6561e8b5c43db292737c7275195f5
mkdir -p "$RUNTIME"

# SerotypeFinder 2.0.2는 distutils를 쓰므로 setuptools<81이 필요합니다.
"$MM" create -y -p "$RUNTIME/stf" -c conda-forge -c bioconda \
  serotypefinder=2.0.2 'setuptools<81' flask openpyxl pytest
"$MM" create -y -p "$RUNTIME/ss2" -c conda-forge -c bioconda seqsero2=1.3.2

export PATH="$RUNTIME/stf/bin:$PATH"
rm -rf "$RUNTIME/serotypefinder_db"
git clone -q https://bitbucket.org/genomicepidemiology/serotypefinder_db.git "$RUNTIME/serotypefinder_db"
git -C "$RUNTIME/serotypefinder_db" checkout -q "$DB_COMMIT"
(cd "$RUNTIME/serotypefinder_db" && python INSTALL.py "$RUNTIME/stf/bin/kma_index")
mkdir -p "$RUNTIME/ss2_kma"
kma_index -i "$RUNTIME/ss2/seqsero2_db/H_and_O_and_specific_genes.fasta" -o "$RUNTIME/ss2_kma/ref"
echo "설치 완료. 실행: ./run.sh"
