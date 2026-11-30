"""백테스트: python run_backtest.py [--pages 3] [--csv 파일.csv --code 005930] [--grid]

- 기본: 키움 API(ka10081)로 watchlist 종목 일봉을 받아서 테스트 (1페이지 ≈ 600일)
- --csv: date,open,high,low,close 컬럼이 있는 CSV 로 테스트 (API 키 불필요)
"""
import argparse

import pandas as pd

from khasss.backtest import backtest, grid_search_k
from khasss.config import ROOT, load_settings


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--pages", type=int, default=1, help="일봉 조회 페이지 수")
    p.add_argument("--csv", help="CSV 파일 경로")
    p.add_argument("--code", default="CSV", help="CSV 사용 시 종목코드 표시용")
    p.add_argument("--grid", action="store_true", help="k 값별 성과 비교")
    a = p.parse_args()
    s = load_settings()

    if a.csv:
        data = {a.code: pd.read_csv(a.csv, parse_dates=["date"])}
    else:
        from khasss.kiwoom_client import KiwoomClient
        c = KiwoomClient(s.appkey, s.secretkey, mock=s.mock)
        data = {code: c.daily_chart(code, pages=a.pages) for code in s.watchlist}
        (ROOT / "data").mkdir(exist_ok=True)
        for code, df in data.items():
            df.to_csv(ROOT / "data" / f"{code}.csv", index=False)

    for code, df in data.items():
        print(f"\n=== {code} ({df['date'].min():%Y-%m-%d} ~ {df['date'].max():%Y-%m-%d}, {len(df)}일) ===")
        r = backtest(code, df, s.strategy, s.risk, s.costs)
        print(r.summary())
        if len(r.trades):
            print(r.trades.tail(5).to_string(index=False))
        if a.grid:
            print(grid_search_k(code, df, s.strategy, s.risk, s.costs).to_string(index=False))


if __name__ == "__main__":
    main()
