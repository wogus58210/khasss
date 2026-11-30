"""일봉 기반 변동성 돌파 백테스트.

가정 (실전보다 보수적으로):
- 매수: 고가가 목표가 이상이면 목표가에 매수 (시가가 이미 목표가보다 높으면 시가)
         단, 시가가 목표가보다 max_chase_pct 이상 높으면 매수하지 않음 (실전 추격매수 금지와 동일)
- 매도: 당일 종가에 청산. 손절은 일봉의 장중 경로를 다음처럼 가정해 판단
         양봉(종가>=시가): 시가→저가→고가→종가  → 매수 이후 최저가는 종가
         음봉(종가<시가) : 시가→고가→저가→종가  → 매수 이후 최저가는 저가
         (일봉만으로는 순서를 알 수 없으므로 실제 성과와 차이가 있음. 분봉 검증 권장)
- 비용: 매수/매도 수수료, 매도 세금, 슬리피지 반영
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .config import CostConfig, RiskConfig, StrategyConfig
from .strategy import make_plan


@dataclass
class BacktestResult:
    code: str
    trades: pd.DataFrame
    equity: pd.Series
    total_return: float
    buy_hold_return: float
    mdd: float
    win_rate: float
    n_trades: int

    def summary(self) -> str:
        return (
            f"{self.code}: 수익률 {self.total_return:+.1%} (단순보유 {self.buy_hold_return:+.1%}) | "
            f"MDD {self.mdd:.1%} | 거래 {self.n_trades}회 | 승률 {self.win_rate:.0%}"
        )


def backtest(
    code: str,
    df: pd.DataFrame,
    strategy: StrategyConfig,
    risk: RiskConfig,
    costs: CostConfig,
    capital: float | None = None,
    alloc_pct: float = 1.0,
) -> BacktestResult:
    """df: date, open, high, low, close 오름차순 일봉. alloc_pct: 매 거래에 자본의 몇 %를 쓸지."""
    df = df.sort_values("date").reset_index(drop=True)
    capital = float(capital or risk.capital_limit)
    equity = capital
    curve, rows = [], []
    start = max(strategy.ma_window, 1)

    for i in range(start, len(df)):
        day = df.iloc[i]
        plan = make_plan(code, df.iloc[:i], int(day["open"]), strategy)
        if plan.tradable and day["high"] >= plan.target and day["open"] <= plan.target * (1 + strategy.max_chase_pct):
            entry = max(day["open"], plan.target) * (1 + costs.slippage_pct)
            stop = entry * (1 - risk.stop_loss_pct)
            low_after_entry = day["close"] if day["close"] >= day["open"] else day["low"]
            if low_after_entry <= stop:
                exit_px, reason = stop * (1 - costs.slippage_pct), "손절"
            else:
                exit_px, reason = day["close"] * (1 - costs.slippage_pct), "종가청산"
            qty = int(equity * alloc_pct * (1 - costs.fee_pct) // entry)
            if qty > 0:
                pnl = (exit_px - entry) * qty - entry * qty * costs.fee_pct - exit_px * qty * (costs.fee_pct + costs.tax_pct)
                equity += pnl
                rows.append({"date": day["date"], "entry": round(entry), "exit": round(exit_px), "qty": qty,
                             "pnl": round(pnl), "ret": pnl / (entry * qty), "reason": reason})
        curve.append((day["date"], equity))

    eq = pd.Series([v for _, v in curve], index=[d for d, _ in curve], dtype=float)
    trades = pd.DataFrame(rows, columns=["date", "entry", "exit", "qty", "pnl", "ret", "reason"])
    peak = eq.cummax() if len(eq) else eq
    mdd = float(((eq - peak) / peak).min()) if len(eq) else 0.0
    bh = float(df["close"].iloc[-1] / df["close"].iloc[start] - 1) if len(df) > start else 0.0
    return BacktestResult(
        code=code,
        trades=trades,
        equity=eq,
        total_return=equity / capital - 1,
        buy_hold_return=bh,
        mdd=mdd,
        win_rate=float((trades["pnl"] > 0).mean()) if len(trades) else 0.0,
        n_trades=len(trades),
    )


def grid_search_k(code, df, strategy, risk, costs, ks=np.arange(0.3, 0.81, 0.1)) -> pd.DataFrame:
    """k 값별 성과 비교. 주의: 가장 좋은 k 를 고르면 과최적화되기 쉬움 → 기간을 나눠 검증할 것."""
    out = []
    for k in ks:
        s = StrategyConfig(**{**strategy.__dict__, "k": round(float(k), 2)})
        r = backtest(code, df, s, risk, costs)
        out.append({"k": s.k, "return": r.total_return, "mdd": r.mdd, "trades": r.n_trades, "win_rate": r.win_rate})
    return pd.DataFrame(out)
