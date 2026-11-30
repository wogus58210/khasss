"""키움증권 REST API 클라이언트 (필요한 기능만).

공식 문서: https://openapi.kiwoom.com  (API ID 별 요청/응답 스펙 참고)
- 운영: https://api.kiwoom.com
- 모의투자: https://mockapi.kiwoom.com (KRX 종목만 지원)
"""
from __future__ import annotations

import logging
import time as _time
from dataclasses import dataclass
from datetime import datetime, timedelta

import pandas as pd
import requests

log = logging.getLogger(__name__)

REAL_HOST = "https://api.kiwoom.com"
MOCK_HOST = "https://mockapi.kiwoom.com"


class KiwoomError(RuntimeError):
    pass


def to_int(value) -> int:
    """키움 응답 숫자 문자열 → int.

    "+70100", "-42900"(하락 표시용 부호), "000000017598258" 같은 형식을 처리한다.
    가격 필드의 부호는 '전일 대비 등락'을 뜻하므로 가격으로 쓸 때는 abs() 해야 한다.
    """
    if value is None:
        return 0
    s = str(value).strip().replace(",", "")
    if s in ("", "+", "-"):
        return 0
    return int(float(s))


def price(value) -> int:
    return abs(to_int(value))


@dataclass
class Holding:
    code: str
    name: str
    qty: int
    avg_price: int
    cur_price: int

    @property
    def pnl_pct(self) -> float:
        return (self.cur_price / self.avg_price - 1) if self.avg_price else 0.0


class KiwoomClient:
    def __init__(
        self,
        appkey: str,
        secretkey: str,
        mock: bool = True,
        min_interval: float = 0.25,
        session: requests.Session | None = None,
    ):
        if not appkey or not secretkey:
            raise KiwoomError(".env 에 KIWOOM_APPKEY / KIWOOM_SECRETKEY 를 설정하세요.")
        self.appkey = appkey
        self.secretkey = secretkey
        self.host = MOCK_HOST if mock else REAL_HOST
        self.mock = mock
        self.min_interval = min_interval  # 초당 호출 제한 대비
        self.session = session or requests.Session()
        self._token: str | None = None
        self._token_exp: datetime = datetime.min
        self._last_call = 0.0

    # ---------- 공통 ----------
    def _throttle(self) -> None:
        wait = self.min_interval - (_time.monotonic() - self._last_call)
        if wait > 0:
            _time.sleep(wait)
        self._last_call = _time.monotonic()

    def token(self) -> str:
        if self._token and datetime.now() < self._token_exp - timedelta(minutes=10):
            return self._token
        self._throttle()
        r = self.session.post(
            f"{self.host}/oauth2/token",
            json={"grant_type": "client_credentials", "appkey": self.appkey, "secretkey": self.secretkey},
            headers={"Content-Type": "application/json;charset=UTF-8"},
            timeout=10,
        )
        r.raise_for_status()
        data = r.json()
        if not data.get("token"):
            raise KiwoomError(f"토큰 발급 실패: {data.get('return_msg', data)}")
        self._token = data["token"]
        try:
            self._token_exp = datetime.strptime(data.get("expires_dt", ""), "%Y%m%d%H%M%S")
        except ValueError:
            self._token_exp = datetime.now() + timedelta(hours=6)
        log.info("접근토큰 발급 완료 (만료 %s, %s)", self._token_exp, "모의" if self.mock else "실전")
        return self._token

    def request(self, path: str, api_id: str, body: dict, cont_key: str | None = None):
        headers = {
            "Content-Type": "application/json;charset=UTF-8",
            "authorization": f"Bearer {self.token()}",
            "api-id": api_id,
        }
        if cont_key:
            headers["cont-yn"] = "Y"
            headers["next-key"] = cont_key
        for attempt in range(3):
            self._throttle()
            r = self.session.post(f"{self.host}{path}", json=body, headers=headers, timeout=10)
            if r.status_code == 429:  # 호출 제한 초과 → 잠시 대기 후 재시도
                _time.sleep(1.0 * (attempt + 1))
                continue
            r.raise_for_status()
            data = r.json()
            if to_int(data.get("return_code", 0)) != 0:
                raise KiwoomError(f"[{api_id}] {data.get('return_msg')}")
            next_key = r.headers.get("next-key") if r.headers.get("cont-yn") == "Y" else None
            return data, next_key
        raise KiwoomError(f"[{api_id}] 호출 제한으로 3회 실패")

    # ---------- 시세 ----------
    def daily_chart(self, code: str, base_dt: str | None = None, pages: int = 1) -> pd.DataFrame:
        """일봉 (ka10081). 날짜 오름차순 DataFrame: date, open, high, low, close, volume"""
        body = {"stk_cd": code, "base_dt": base_dt or datetime.now().strftime("%Y%m%d"), "upd_stkpc_tp": "1"}
        rows, key = [], None
        for _ in range(pages):
            data, key = self.request("/api/dostk/chart", "ka10081", body, key)
            rows += data.get("stk_dt_pole_chart_qry", [])
            if not key:
                break
        df = pd.DataFrame(
            {
                "date": pd.to_datetime([r["dt"] for r in rows], format="%Y%m%d"),
                "open": [price(r["open_pric"]) for r in rows],
                "high": [price(r["high_pric"]) for r in rows],
                "low": [price(r["low_pric"]) for r in rows],
                "close": [price(r["cur_prc"]) for r in rows],
                "volume": [to_int(r["trde_qty"]) for r in rows],
            }
        )
        return df.drop_duplicates("date").sort_values("date").reset_index(drop=True)

    def quote(self, code: str) -> dict:
        """주식기본정보 (ka10001): 현재가, 시가 등"""
        data, _ = self.request("/api/dostk/stkinfo", "ka10001", {"stk_cd": code})
        return {
            "code": code,
            "name": data.get("stk_nm", ""),
            "price": price(data.get("cur_prc")),
            "open": price(data.get("open_pric")),
            "high": price(data.get("high_pric")),
            "low": price(data.get("low_pric")),
        }

    # ---------- 계좌 ----------
    def orderable_cash(self) -> int:
        """예수금상세현황 (kt00001) → 주문가능금액"""
        data, _ = self.request("/api/dostk/acnt", "kt00001", {"qry_tp": "3"})
        return to_int(data.get("ord_alow_amt"))

    def holdings(self) -> list[Holding]:
        """계좌평가잔고내역 (kt00018)"""
        data, _ = self.request("/api/dostk/acnt", "kt00018", {"qry_tp": "1", "dmst_stex_tp": "KRX"})
        out = []
        for r in data.get("acnt_evlt_remn_indv_tot", []):
            qty = to_int(r.get("rmnd_qty"))
            if qty <= 0:
                continue
            out.append(
                Holding(
                    code=str(r.get("stk_cd", "")).lstrip("A"),
                    name=r.get("stk_nm", ""),
                    qty=qty,
                    avg_price=price(r.get("pur_pric")),
                    cur_price=price(r.get("cur_prc")),
                )
            )
        return out

    # ---------- 주문 ----------
    def _order(self, api_id: str, code: str, qty: int) -> str:
        body = {"dmst_stex_tp": "KRX", "stk_cd": code, "ord_qty": str(qty), "ord_uv": "", "trde_tp": "3", "cond_uv": ""}  # 3 = 시장가
        data, _ = self.request("/api/dostk/ordr", api_id, body)
        return str(data.get("ord_no", ""))

    def buy_market(self, code: str, qty: int) -> str:
        return self._order("kt10000", code, qty)

    def sell_market(self, code: str, qty: int) -> str:
        return self._order("kt10001", code, qty)
