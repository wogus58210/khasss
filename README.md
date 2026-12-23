# 대장균 · 살모넬라 혈청형 분석 프로그램

Nanopore amplicon FASTQ를 브라우저에서 올리면 혈청형을 표로 보여주고 Excel로 저장합니다.

| 균종 | 분석 도구 | 방식 |
|---|---|---|
| 대장균 | SerotypeFinder 2.0.2 (DB 1.1.0) | read를 O/H ref FASTA에 KMA로 align |
| 살모넬라 | SeqSero2 1.3.2 + KMA | 혈청형은 SeqSero2 Nanopore 모드(`-m k -t 5`), depth는 SeqSero2 ref FASTA에 KMA로 align |

두 도구는 수정 없이 실행합니다. 이 프로그램은 압축 해제, 일괄 실행, depth 기준, 재확인 표시, 결과 정리를 맡습니다.

## 윈도우 프로그램 (권장)

설치, 인터넷, WSL, Docker가 필요 없습니다.

1. GitHub에 로그인하고 Actions → `windows-build` → 최근 성공한 실행 → Artifacts에서 `Serotyper-windows`를 받습니다.
2. 압축을 모두 풀고 `Serotyper.exe`를 실행합니다.
3. FASTQ 파일이나 폴더를 끌어다 놓고 균종을 고른 뒤 **분석 시작**을 누릅니다.

`barcode01` 같은 폴더 안에 나뉜 FASTQ는 한 샘플로 합칩니다. 자세한 내용은 [readme.txt](windows/readme.txt)에 있습니다.

KMA는 윈도우용 배포판이 없어 GitHub Actions에서 원본 소스를 MSYS2로 빌드합니다. 빌드할 때마다 가상 read로 exe의 결과를 확인합니다.

## 웹 버전

**Linux / WSL:** micromamba(또는 mamba, conda)가 필요합니다.

```bash
./install.sh   # 처음 한 번, 약 3 GB
./run.sh       # http://localhost:8000
```

**Docker:** `docker build -t serotyper .` 후 `docker run --rm -it -p 127.0.0.1:8000:8000 serotyper`. 윈도우에서는 `start_windows.bat`을 씁니다.

로그인 기능이 없으므로 외부에 공개된 서버에서는 실행하지 마세요.

## 결과 보기

| 상태 | 의미 |
|---|---|
| 판정 | 필요한 항원이 최소 depth 이상으로 하나씩 검출됨 |
| 재확인 | 항원 일부가 없거나 depth가 부족함, 여러 type이 나옴, 이름이 하나로 정해지지 않음 |
| 판정불가 | 항원이 없거나 모두 depth 부족 |
| 오류 | 파일 손상 또는 도구 실행 실패 |

- **최소 depth**는 균종별로 정합니다. SeqSero2는 depth를 쓰지 않아 read 몇 개로도 이름을 내므로, 이 프로그램이 따로 align해서 확인합니다.
- 살모넬라의 **혼합 의심**은 다른 항원이 최소 depth 이상이면서 판정 항원 depth의 10% 이상일 때 표시합니다. 그보다 적은 혼입은 상세 결과에서 확인하세요.
- 기본값 20x는 임의로 정한 시작값입니다. 음성 대조군과 혈청형을 아는 시료로 조정하세요.
- 살모넬라 amplicon에는 보통 종 확인용 `invA`가 없어, SeqSero2가 "Salmonella로 확인할 수 없음"이라고 적습니다. 이때 혈청형 이름은 항원식이 맞는 후보이며, 균종은 따로 확인해야 합니다.
- 살모넬라 H2가 없으면 단상균인지 `fljB` 증폭 실패인지 구분할 수 없습니다.
- 패널이 증폭하지 않는 유전자의 type은 검출되지 않습니다.
- 연구용입니다. 진단이나 보고에 쓰기 전에 실제 시료로 검증하세요.

웹 버전의 실행 로그와 원본 결과는 `work/`에 쌓이므로 필요 없으면 지우세요.

## 테스트

```bash
runtime/stf/bin/python -m pytest tests
```

ref 서열로 만든 가상 read를 사용합니다. 실제 시료의 정확도를 뜻하지는 않습니다.

## 인용과 라이선스

SerotypeFinder(Apache-2.0), SeqSero2(GPL-2.0 이상), KMA는 설치할 때 원 배포처에서 받으며 이 저장소에는 들어 있지 않습니다. 결과를 발표할 때는 각 도구의 논문을 인용하세요.
