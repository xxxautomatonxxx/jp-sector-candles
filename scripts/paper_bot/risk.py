# 安全装置：発注の前に必ず通す。上限に届いたら「停止」状態にして、新規の買いを止め、全部売らせる。
import logging

from . import settings as S

log = logging.getLogger("bot")


class RiskManager:
    def __init__(self):
        self.orders_today = 0
        self.realized_pnl = 0.0
        self.halted = False
        self.halt_reason = ""
        self.traded_symbols: set[str] = set()

    def halt(self, reason: str) -> None:
        if not self.halted:
            self.halted, self.halt_reason = True, reason
            log.warning(f"■ 停止：{reason}（新規の買いをやめ、持っている銘柄はすべて売ります）")

    def check_global(self) -> None:
        """毎回の時価ごとに確認：緊急停止ファイル・1日の最大損失・発注回数"""
        if S.KILL_SWITCH.exists():
            self.halt(f"緊急停止ファイル {S.KILL_SWITCH.name} があります")
        if self.realized_pnl <= -S.MAX_DAILY_LOSS:
            self.halt(f"1日の損失が上限 {S.MAX_DAILY_LOSS:,} 円に達しました（{self.realized_pnl:+,.0f} 円）")
        if self.orders_today >= S.MAX_ORDERS_PER_DAY:
            self.halt(f"発注回数が上限 {S.MAX_ORDERS_PER_DAY} 回に達しました")

    def allow_buy(self, symbol: str, price: float, open_positions: int) -> tuple[bool, int, str]:
        """買ってよいか。よければ株数も返す"""
        if self.halted:
            return False, 0, f"停止中（{self.halt_reason}）"
        if open_positions >= S.MAX_POSITIONS:
            return False, 0, f"同時保有の上限 {S.MAX_POSITIONS} 銘柄"
        if S.ONE_ENTRY_PER_SYMBOL and symbol in self.traded_symbols:
            return False, 0, "この銘柄は今日すでに売買済み"
        if price < S.MIN_PRICE:
            return False, 0, f"株価 {price:,.1f} 円は下限 {S.MIN_PRICE} 円未満"
        qty = int(S.MAX_ORDER_VALUE // (price * S.LOT)) * S.LOT
        if qty <= 0:
            return False, 0, f"100株で {price * S.LOT:,.0f} 円となり、1回の上限 {S.MAX_ORDER_VALUE:,} 円を超える"
        if self.orders_today + 2 > S.MAX_ORDERS_PER_DAY:      # 売りの分も残しておく
            return False, 0, "発注回数の残りが足りない"
        return True, qty, ""

    def on_order(self) -> None:
        self.orders_today += 1

    def on_close(self, pnl: float) -> None:
        self.realized_pnl += pnl
