"""실시간 자동매매 루프.

하루 흐름:
  09:00 이후  오늘 시가 확인 → 종목별 목표가 계산
  09:05~14:30 목표가 돌파 시 시장가 매수 (리스크 한도 내)
  장중 계속    손절(-2%) / 일일 손실 한도 체크
  15:15       보유 종목 전량 시장가 매도 → 종료
"""
from __future__ import annotations

import json
import logging
import time as _time
from datetime import datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import ROOT, Settings
from .kiwoom_client import KiwoomClient, KiwoomError
from .notifier import Notifier
from .risk import RiskManager
from .strategy import BreakoutPlan, make_plan, should_buy

log = logging.getLogger("khasss")
KST = ZoneInfo("Asia/Seoul")
MARKET_OPEN = time(9, 0)
MARKET_CLOSE = time(15, 30)


def now_kst() -> datetime:
    return datetime.now(KST)


class Trader:
    def __init__(self, settings: Settings, client: KiwoomClient, notifier: Notifier, state_dir: Path | None = None):
        self.s = settings
        self.c = client
        self.n = notifier
        self.risk = RiskManager(settings.risk)
        self.today = now_kst().strftime("%Y%m%d")
        self.state_path = (state_dir or ROOT / "state") / f"{self.today}.json"
        self.plans: dict[str, BreakoutPlan] = {}
        self.state = self._load_state()

    # ---------- 상태 저장 (프로그램이 재시작돼도 같은 날 중복 매수 방지) ----------
    def _load_state(self) -> dict:
        if self.state_path.exists():
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        return {"positions": {}, "bought_codes": [], "buys_today": 0, "halted": False,
                "start_equity": None, "realized_pnl": 0}

    def _save_state(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(self.state, ensure_ascii=False, indent=2), encoding="utf-8")

    @property
    def positions(self) -> dict:
        return self.state["positions"]  # code -> {"qty", "avg_price"}

    # ---------- 준비 ----------
    def build_plans(self) -> None:
        today = datetime.strptime(self.today, "%Y%m%d")
        for code in self.s.watchlist:
            try:
                hist = self.c.daily_chart(code)
                hist = hist[hist["date"] < today]  # 오늘(미완성) 봉 제외
                q = self.c.quote(code)
                plan = make_plan(code, hist, q["open"], self.s.strategy)
            except (KiwoomError, OSError, KeyError, ValueError) as e:
                log.warning("%s 계획 생성 실패: %s", code, e)
                continue
            self.plans[code] = plan
            log.info("[계획] %s 시가 %s 목표가 %s (%s)", code, plan.today_open, plan.target, plan.reason)

        if self.state["start_equity"] is None:
            cash = self.c.orderable_cash()
            self.state["start_equity"] = min(self.s.risk.capital_limit, cash) if cash > 0 else self.s.risk.capital_limit
            self._save_state()
        self.n.send(f"[시작] {'모의' if self.s.mock else '실전'}{' / DRY_RUN' if self.s.dry_run else ''} "
                    f"운용금액 {self.state['start_equity']:,}원, 매수후보 "
                    f"{[c for c, p in self.plans.items() if p.tradable]}")

    # ---------- 주문 ----------
    def _buy(self, code: str, qty: int, px: int, reason: str) -> None:
        if not self.s.dry_run:
            self.c.buy_market(code, qty)
        self.positions[code] = {"qty": qty, "avg_price": px}
        self.state["bought_codes"].append(code)
        self.state["buys_today"] += 1
        self.n.record_trade("BUY", code, qty, px, reason, self.s.dry_run)
        self.n.send(f"[매수] {code} {qty}주 @ {px:,} ({reason})")

    def _sell(self, code: str, px: int, reason: str) -> None:
        pos = self.positions.get(code)
        if not pos:
            return
        if not self.s.dry_run:
            self.c.sell_market(code, pos["qty"])
        c = self.s.costs
        pnl = (px - pos["avg_price"]) * pos["qty"] - px * pos["qty"] * (c.fee_pct * 2 + c.tax_pct)
        self.state["realized_pnl"] += int(pnl)
        del self.positions[code]
        self.n.record_trade("SELL", code, pos["qty"], px, reason, self.s.dry_run)
        self.n.send(f"[매도] {code} {pos['qty']}주 @ {px:,} ({reason}) 손익 약 {int(pnl):+,}원")

    def _sync_with_account(self) -> None:
        """실제 체결 결과(수량, 평균단가)를 계좌에서 다시 읽어 맞춘다."""
        if self.s.dry_run:
            return
        held = {h.code: h for h in self.c.holdings()}
        for code, pos in self.positions.items():
            if code in held:
                pos["qty"] = held[code].qty
                pos["avg_price"] = held[code].avg_price

    def liquidate_all(self, reason: str, prices: dict[str, int]) -> None:
        for code in list(self.positions):
            px = prices.get(code) or self.c.quote(code)["price"]
            self._sell(code, px, reason)

    # ---------- 한 번의 루프 ----------
    def tick(self, now: datetime) -> bool:
        """True 를 반환하면 오늘 매매 종료."""
        t = now.time()
        if not self.plans:
            self.build_plans()

        codes = set(self.positions) | {c for c, p in self.plans.items() if p.tradable}
        prices = {}
        for code in codes:
            try:
                prices[code] = self.c.quote(code)["price"]
            except (KiwoomError, OSError) as e:
                log.warning("%s 시세 조회 실패: %s", code, e)
        self._sync_with_account()

        # 1) 장 마감 전 일괄 청산
        if t >= self.s.schedule.force_close:
            self.liquidate_all("장마감 청산", prices)
            self._save_state()
            return True

        # 2) 일일 손실 한도
        unrealized = sum((prices.get(c, p["avg_price"]) - p["avg_price"]) * p["qty"] for c, p in self.positions.items())
        start = self.state["start_equity"]
        if not self.state["halted"] and self.risk.daily_loss_hit(start, start + self.state["realized_pnl"] + unrealized):
            self.state["halted"] = True
            self.n.send("[중단] 일일 손실 한도 도달 → 전량 청산, 오늘은 더 이상 매수하지 않음")
            self.liquidate_all("일일손실한도", prices)

        # 3) 손절 / 익절
        for code, pos in list(self.positions.items()):
            reason = self.risk.exit_reason(pos["avg_price"], prices.get(code, 0))
            if reason:
                self._sell(code, prices[code], reason)

        # 4) 신규 매수
        if self.s.schedule.buy_start <= t <= self.s.schedule.buy_end:
            for code, plan in self.plans.items():
                if code in self.state["bought_codes"] or code not in prices:
                    continue
                ok, why = self.risk.can_open(len(self.positions), self.state["buys_today"], self.state["halted"])
                if not ok:
                    break
                px = prices[code]
                if not should_buy(plan, px, self.s.strategy):
                    continue
                invested = sum(p["qty"] * p["avg_price"] for p in self.positions.values())
                cash = self.c.orderable_cash() if not self.s.dry_run else self.state["start_equity"] - invested
                qty = self.risk.position_size(px, cash, invested)
                if qty <= 0:
                    log.info("%s 목표가 돌파했지만 살 수 있는 수량 0 (가격 %s)", code, px)
                    self.state["bought_codes"].append(code)  # 오늘은 다시 시도 안 함
                    continue
                self._buy(code, qty, px, f"목표가 {plan.target:,} 돌파")

        self._save_state()
        return False

    # ---------- 메인 루프 ----------
    def run(self) -> None:
        now = now_kst()
        if now.weekday() >= 5:
            log.info("주말이라 종료합니다.")
            return
        while now_kst().time() < MARKET_OPEN:
            log.info("장 시작 대기 중...")
            _time.sleep(30)

        while now_kst().time() < MARKET_CLOSE:
            try:
                if self.tick(now_kst()):
                    break
            except KiwoomError as e:
                # API 오류 시 주문하지 않고 다음 루프에서 재시도 (fail-safe)
                self.n.send(f"[오류] {e}")
            _time.sleep(self.s.schedule.loop_seconds)

        start = self.state["start_equity"] or 0
        self.n.send(f"[종료] 오늘 실현손익 약 {self.state['realized_pnl']:+,}원 "
                    f"({self.state['realized_pnl'] / start * 100 if start else 0:+.2f}%)")
