"""리스크 관리: 얼마를 살지, 언제 팔지, 언제 멈출지."""
from __future__ import annotations

from .config import RiskConfig

FEE_BUFFER = 0.995  # 수수료/가격변동 대비 여유분


class RiskManager:
    def __init__(self, cfg: RiskConfig):
        self.cfg = cfg

    def position_size(self, price: int, cash: int, invested: int) -> int:
        """매수 수량. 종목당 한도, 봇 전체 한도, 실제 주문가능금액 중 가장 작은 값 기준."""
        if price <= 0:
            return 0
        per_position = self.cfg.capital_limit * self.cfg.position_pct
        remaining_limit = self.cfg.capital_limit - invested
        budget = min(per_position, remaining_limit, cash) * FEE_BUFFER
        return max(int(budget // price), 0)

    def can_open(self, n_positions: int, buys_today: int, halted: bool) -> tuple[bool, str]:
        if halted:
            return False, "일일 손실 한도 도달로 중단됨"
        if n_positions >= self.cfg.max_positions:
            return False, "최대 보유 종목 수 도달"
        if buys_today >= self.cfg.max_buys_per_day:
            return False, "하루 최대 매수 횟수 도달"
        return True, ""

    def exit_reason(self, avg_price: int, cur_price: int) -> str | None:
        if avg_price <= 0 or cur_price <= 0:
            return None
        ret = cur_price / avg_price - 1
        if ret <= -self.cfg.stop_loss_pct:
            return "손절"
        if self.cfg.take_profit_pct > 0 and ret >= self.cfg.take_profit_pct:
            return "익절"
        return None

    def daily_loss_hit(self, start_equity: float, equity_now: float) -> bool:
        """start_equity: 장 시작 시 봇 운용자산, equity_now: 현재 (실현+평가 포함)"""
        if start_equity <= 0:
            return False
        return (equity_now / start_equity - 1) <= -self.cfg.daily_loss_limit_pct
