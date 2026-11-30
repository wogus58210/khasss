from datetime import datetime, time

import numpy as np
import pandas as pd
import pytest

from khasss.backtest import backtest
from khasss.config import CostConfig, RiskConfig, ScheduleConfig, Settings, StrategyConfig
from khasss.kiwoom_client import Holding, price, to_int
from khasss.notifier import Notifier
from khasss.risk import RiskManager
from khasss.strategy import make_plan, should_buy
from khasss.trader import KST, Trader


def hist(closes, rng=1000):
    d = pd.date_range("2025-01-01", periods=len(closes), freq="B")
    c = np.array(closes, dtype=float)
    return pd.DataFrame({"date": d, "open": c, "high": c + rng / 2, "low": c - rng / 2, "close": c, "volume": 1})


def test_number_parsing():
    assert to_int("+600") == 600 and to_int("-600") == -600
    assert price("-42900") == 42900 and to_int("000000017598258") == 17598258
    assert to_int("") == 0 and to_int(None) == 0


def test_plan_target_and_filters():
    cfg = StrategyConfig(k=0.5, ma_window=5)
    plan = make_plan("X", hist([10000] * 5), 10200, cfg)
    assert plan.tradable and plan.target == 10200 + 500
    assert should_buy(plan, 10700, cfg) and not should_buy(plan, 10699, cfg)
    assert not should_buy(plan, 10900, cfg)  # 1% 넘게 추격 금지
    assert not make_plan("X", hist([10000] * 5), 9900, cfg).tradable  # 시가 < 이동평균


def test_risk():
    r = RiskManager(RiskConfig(capital_limit=1_000_000, position_pct=0.45, max_positions=2))
    assert r.position_size(70000, 2_000_000, 0) == 6          # 450,000*0.995 // 70,000
    assert r.position_size(70000, 100_000, 0) == 1            # 실제 현금이 더 적음
    assert r.position_size(70000, 2_000_000, 900_000) == 1    # 봇 전체 한도 남은 100,000
    assert r.exit_reason(10000, 9800) == "손절" and r.exit_reason(10000, 9900) is None
    assert not r.can_open(2, 0, False)[0] and not r.can_open(0, 0, True)[0]
    assert r.daily_loss_hit(1_000_000, 970_000) and not r.daily_loss_hit(1_000_000, 980_000)


def test_backtest_costs_make_flat_market_lose():
    # 매일 같은 패턴: 시가 10000, 고가 10600(돌파), 종가 10000 → 매번 손실이어야 함
    n = 30
    d = pd.date_range("2025-01-01", periods=n, freq="B")
    df = pd.DataFrame({"date": d, "open": 10000.0, "high": 10600.0, "low": 9990.0, "close": 10000.0})
    df.loc[0:4, "close"] = 9900.0  # 이동평균 필터 통과용
    r = backtest("X", df, StrategyConfig(k=0.5, ma_window=5), RiskConfig(stop_loss_pct=0.5), CostConfig())
    assert r.n_trades > 0 and r.total_return < 0 and r.win_rate == 0


# ---------- 가짜 API로 하루 매매 흐름 테스트 ----------
class FakeClient:
    def __init__(self):
        self.px = {"005930": 70000}
        self.orders = []

    def daily_chart(self, code, base_dt=None, pages=1):
        return hist([69000] * 10, rng=2000)

    def quote(self, code):
        return {"price": self.px[code], "open": 69500}

    def orderable_cash(self):
        return 1_000_000

    def holdings(self):
        return [Holding(c, "", q, 70000, self.px[c]) for c, q in self._held().items()]

    def _held(self):
        h = {}
        for side, c, q in self.orders:
            h[c] = h.get(c, 0) + (q if side == "B" else -q)
        return {c: q for c, q in h.items() if q > 0}

    def buy_market(self, code, qty):
        self.orders.append(("B", code, qty))

    def sell_market(self, code, qty):
        self.orders.append(("S", code, qty))


def make_trader(tmp_path, client):
    s = Settings(watchlist=["005930"], strategy=StrategyConfig(), risk=RiskConfig(),
                 schedule=ScheduleConfig(), costs=CostConfig(), dry_run=False)
    return Trader(s, client, Notifier(), state_dir=tmp_path)


def at(h, m):
    return datetime.now(KST).replace(hour=h, minute=m)


def test_trading_day(tmp_path):
    c = FakeClient()
    t = make_trader(tmp_path, c)
    # 목표가 = 69500 + 2000*0.5 = 70500
    c.px["005930"] = 70000
    assert t.tick(at(9, 10)) is False and c.orders == []
    c.px["005930"] = 70600
    t.tick(at(9, 20))
    assert c.orders == [("B", "005930", 6)]          # 450,000*0.995//70600 = 6
    t.tick(at(9, 30))
    assert len(c.orders) == 1                         # 같은 날 중복 매수 없음
    t.tick(at(15, 15))
    assert c.orders[-1] == ("S", "005930", 6)         # 장마감 청산


def test_stop_loss_and_restart(tmp_path):
    c = FakeClient()
    t = make_trader(tmp_path, c)
    c.px["005930"] = 70600
    t.tick(at(9, 20))
    c.px["005930"] = 68000                            # 평균단가 70000 대비 -2.9%
    t.tick(at(10, 0))
    assert c.orders[-1] == ("S", "005930", 6)
    # 프로그램 재시작해도 다시 사지 않음
    c.px["005930"] = 70600
    t2 = make_trader(tmp_path, c)
    t2.tick(at(10, 30))
    assert len(c.orders) == 2


def test_backtest_breakout_day_wins():
    d = pd.date_range("2025-01-01", periods=6, freq="B")
    df = pd.DataFrame({"date": d, "open": [9900.0] * 5 + [10000.0], "high": [10100.0] * 5 + [11000.0],
                       "low": [9800.0] * 5 + [9950.0], "close": [9900.0] * 5 + [10900.0]})
    r = backtest("X", df, StrategyConfig(k=0.5, ma_window=5), RiskConfig(), CostConfig())
    # 목표가 10000 + 300*0.5 = 10150 매수 → 종가 10900 청산
    assert r.n_trades == 1 and r.trades["reason"][0] == "종가청산" and r.total_return > 0.06
