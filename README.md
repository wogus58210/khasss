# 대장균 · 살모넬라 혈청형 분석 프로그램

Nanopore amplicon FASTQ를 브라우저에서 올리면 혈청형을 표로 보여주고 Excel로 저장합니다.

| 균종 | 분석 도구 | 방식 |
|---|---|---|
| 대장균 | SerotypeFinder 2.0.2 (DB 1.1.0) | read를 O/H ref FASTA에 KMA로 align |
| 살모넬라 | SeqSero2 1.3.2 | Nanopore 모드(`-m k -t 5`), O/H1/H2 ref와 k-mer 비교 |

두 도구는 수정 없이 실행합니다. 이 프로그램은 압축 해제, 일괄 실행, depth 기준, 재확인 표시, 결과 정리를 맡습니다.

## 실행

**Windows:** [Docker Desktop](https://www.docker.com/products/docker-desktop/)을 켜고 `start_windows.bat`을 더블클릭합니다. 첫 실행은 도구를 설치하느라 오래 걸립니다.

**Linux / WSL:** micromamba(또는 mamba, conda)가 필요합니다.

```bash
./install.sh   # 처음 한 번, 약 3 GB
./run.sh       # http://localhost:8000
```

로그인 기능이 없으므로 외부에 공개된 서버에서는 실행하지 마세요.

## 결과 보기

| 상태 | 의미 |
|---|---|
| 판정 | 필요한 항원이 하나씩 검출됨 |
| 재확인 | 항원 일부가 없거나, 여러 type이 나오거나, 이름이 하나로 정해지지 않음 |
| 판정불가 | 항원이 검출되지 않음 (대장균은 depth 부족 포함) |
| 오류 | 파일 손상 또는 도구 실행 실패 |

- **최소 depth**는 대장균에만 적용됩니다. SeqSero2는 depth를 출력하지 않으므로 살모넬라는 read 수를 함께 확인하세요.
- 기본값 20x는 임의로 정한 시작값입니다. 음성 대조군과 혈청형을 아는 시료로 조정하세요.
- 살모넬라 amplicon에는 보통 종 확인용 `invA`가 없어, SeqSero2가 "Salmonella로 확인할 수 없음"이라고 적습니다. 이때 혈청형 이름은 항원식이 맞는 후보이며, 균종은 따로 확인해야 합니다.
- 살모넬라 H2가 없으면 단상균인지 `fljB` 증폭 실패인지 구분할 수 없습니다.
- 패널이 증폭하지 않는 유전자의 type은 검출되지 않습니다.
- 연구용입니다. 진단이나 보고에 쓰기 전에 실제 시료로 검증하세요.

실행 로그와 원본 결과는 `work/`에 쌓이므로 필요 없으면 지우세요.

## 테스트

```bash
runtime/stf/bin/python -m pytest tests
```

ref 서열로 만든 가상 read를 사용합니다. 실제 시료의 정확도를 뜻하지는 않습니다.

## 인용과 라이선스

SerotypeFinder(Apache-2.0), SeqSero2(GPL-2.0 이상), KMA는 설치할 때 원 배포처에서 받으며 이 저장소에는 들어 있지 않습니다. 결과를 발표할 때는 각 도구의 논문을 인용하세요.
