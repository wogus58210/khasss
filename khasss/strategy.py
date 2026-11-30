"""변동성 돌파 전략.

아이디어: 전날 많이 움직인 종목이 오늘 '시가 + 전날 변동폭 x k' 를 돌파하면
그 방향으로 추세가 이어질 가능성에 베팅한다. 매수한 날 장 마감 전에 청산한다.
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from .config import StrategyConfig


@dataclass
class BreakoutPlan:
    code: str
    today_open: int
    target: int        # 이 가격 이상이면 매수
    prev_range: int    # 전일 고가 - 전일 저가
    tradable: bool     # 필터 통과 여부
    reason: str = ""


def make_plan(code: str, history: pd.DataFrame, today_open: int, cfg: StrategyConfig) -> BreakoutPlan:
    """history: 오늘을 제외한 '완성된' 과거 일봉 (오름차순). today_open: 오늘 시가."""
    if len(history) < max(cfg.ma_window, 1) or today_open <= 0:
        return BreakoutPlan(code, today_open, 0, 0, False, "데이터 부족")

    prev = history.iloc[-1]
    prev_range = int(prev["high"] - prev["low"])
    target = int(round(today_open + prev_range * cfg.k))
    ma = float(history["close"].tail(cfg.ma_window).mean())

    if prev_range < prev["close"] * cfg.min_range_pct:
        return BreakoutPlan(code, today_open, target, prev_range, False, "전일 변동폭 너무 작음")
    if today_open <= ma:
        return BreakoutPlan(code, today_open, target, prev_range, False, f"시가가 {cfg.ma_window}일 평균 이하")
    return BreakoutPlan(code, today_open, target, prev_range, True, "OK")


def should_buy(plan: BreakoutPlan, cur_price: int, cfg: StrategyConfig) -> bool:
    """목표가 돌파 + 목표가에서 너무 멀리 오르지 않았을 때만 매수."""
    if not plan.tradable or cur_price <= 0:
        return False
    return plan.target <= cur_price <= plan.target * (1 + cfg.max_chase_pct)
