# 売買の判断：VWAP 押し目買い（1銘柄ごとの状態を持つ）。
#   足が完成するたび（on_bar）：上昇中か・押し目の足か・取りやめか を更新する
#   時価が来るたび（on_tick）：押し目の足の高値を抜けたら「買い」、持っていれば損切り・利確を判定する
from dataclasses import dataclass

from . import settings as S
from .market import Bar, Tick


@dataclass
class Signal:
    action: str        # "BUY" / "SELL"
    symbol: str
    reason: str
    stop: float | None = None


class VwapPullback:
    def __init__(self, symbol: str):
        self.symbol = symbol
        self.was_above = False         # それまでに VWAP+ABOVE 以上で引けた足があるか
        self.setup: Bar | None = None  # 押し目の足
        self.setup_age = 0
        self.entered = False           # 今日すでに買ったか
        self.holding = False
        self.entry_price = 0.0
        self.stop = 0.0
        self.target = 0.0
        self.last_bar: Bar | None = None  # 直前に完成した足（momentum 用）
        self.trend_ok = False             # 直前の足が VWAP+ABOVE 以上で引けたか（momentum 用）

    # ---- 足が完成したとき
    def on_bar(self, b: Bar) -> str | None:
        """状態の変化を説明する文を返す（ログ用）"""
        note = None
        prev_bar, self.last_bar = self.last_bar, b
        self.trend_ok = b.close >= b.vwap * (1 + S.ABOVE)
        if S.ENTRY_MODE == "reversal":
            return self._reversal_bar(b, prev_bar)
        if S.ENTRY_MODE == "momentum":
            if b.close >= b.vwap * (1 + S.ABOVE) and not self.was_above:
                self.was_above = True
                note = f"上昇中と判定（終値 {b.close:g} ≥ VWAP {b.vwap:.1f} の +{S.ABOVE * 100:.0f}%）→ 足の高値を抜けたら買い"
            return note
        if self.setup is not None:
            self.setup_age += 1
            if b.close < b.vwap * (1 - S.CANCEL_BELOW):
                note = f"押し目取りやめ（終値 {b.close:g} が VWAP {b.vwap:.1f} を割った）"
                self.setup = None
            elif self.setup_age > S.SETUP_MAX_BARS:
                note = "押し目取りやめ（時間切れ）"
                self.setup = None
        if self.was_above and not self.holding and not self.entered and b.start.time() < S.ENTRY_UNTIL \
                and b.low <= b.vwap * (1 + S.TOUCH_BAND) and b.close > b.vwap:
            self.setup, self.setup_age = b, 0
            note = f"押し目の足を検出（安値 {b.low:g}・VWAP {b.vwap:.1f}）→ 高値 {b.high:g} を抜けたら買い"
        if b.close >= b.vwap * (1 + S.ABOVE) and not self.was_above:
            self.was_above = True
            note = f"上昇中と判定（終値 {b.close:g} ≥ VWAP {b.vwap:.1f} の +{S.ABOVE * 100:.0f}%）"
        return note

    # ---- 反転買い（ENTRY_MODE="reversal"）：判断はすべて足の終値で行い、次の時価で注文する
    #   買い：前日比 -REV_DROP 以下の足が、前の足の高値を終値で上回った（9:25 以降の足）
    #   売り：持っている間に、終値がその足より前の当日安値を割った ／ 14:50
    prev_close: float | None = None       # 前日終値（ボットの起動時に渡す。本番では /board の PreviousClose）
    pending: str | None = None            # 次の時価で出す注文（"BUY" / "SELL"）
    day_low: float | None = None          # これまでに完成した足の安値の最小

    def _reversal_bar(self, b: Bar, prev_bar: Bar | None) -> str | None:
        note = None
        low_before = self.day_low
        self.day_low = b.low if self.day_low is None else min(self.day_low, b.low)
        if self.holding:
            if low_before is not None and b.close < low_before:
                self.pending = "SELL"
                note = f"当日安値 {low_before:g} を終値 {b.close:g} で割った → 次の時価で売り"
            return note
        if self.entered or self.prev_close is None or prev_bar is None or b.start.time() < S.REV_FROM:
            return None
        chg = b.close / self.prev_close - 1
        if chg <= -S.REV_DROP and b.close > prev_bar.high:
            self.pending = "BUY"
            note = f"前日比 {chg * 100:+.1f}% から前の足の高値 {prev_bar.high:g} を終値 {b.close:g} で上回った → 次の時価で買い"
        return note

    def _reversal_tick(self, tk: Tick) -> Signal | None:
        t = tk.time.time()
        if self.holding:
            if self.pending == "SELL":
                self.pending = None
                return Signal("SELL", self.symbol, "反転失敗（当日安値割れ）")
            if t >= S.FLATTEN_AT:
                return Signal("SELL", self.symbol, "時間切れ（14:50）")
            return None
        if self.pending == "BUY":
            self.pending = None
            if not self.entered and S.ENTRY_FROM <= t <= S.ENTRY_UNTIL:
                return Signal("BUY", self.symbol, f"反転の買い（{tk.price:g}）", stop=0.0)
        return None

    # ---- 時価が来たとき
    def on_tick(self, tk: Tick) -> Signal | None:
        if S.ENTRY_MODE == "reversal":
            return self._reversal_tick(tk)
        t = tk.time.time()
        if self.holding:
            if tk.price <= self.stop:
                return Signal("SELL", self.symbol, f"損切り（{tk.price:g} ≤ {self.stop:g}）")
            if S.TAKE_PROFIT is not None and tk.price >= self.target:
                return Signal("SELL", self.symbol, f"利確（{tk.price:g} ≥ {self.target:g}）")
            if t >= S.FLATTEN_AT:
                return Signal("SELL", self.symbol, "時間切れ（14:50）")
            return None
        if S.ENTRY_MODE == "momentum":
            b = self.last_bar
            if b is not None and self.trend_ok and not self.entered and S.ENTRY_FROM <= t <= S.ENTRY_UNTIL \
                    and tk.price > b.high:
                return Signal("BUY", self.symbol, f"上昇中の足の高値 {b.high:g} を抜けた（{tk.price:g}）", stop=b.low)
            return None
        if self.setup is not None and not self.entered and S.ENTRY_FROM <= t <= S.ENTRY_UNTIL \
                and tk.price > self.setup.high:
            return Signal("BUY", self.symbol, f"押し目の高値 {self.setup.high:g} を抜けた（{tk.price:g}）",
                          stop=self.setup.low)
        return None

    # ---- 約定したら呼ぶ
    def filled_buy(self, price: float, stop: float) -> None:
        self.holding, self.entered = True, True
        self.entry_price = price
        self.stop = stop if S.STOP_MODE == "setup_low" else price * (1 - S.STOP_PCT)
        if S.ENTRY_MODE == "reversal":
            self.stop = 0.0                # 損切りは足の終値で判断する（当日安値割れ）
        self.target = price * (1 + S.TAKE_PROFIT) if S.TAKE_PROFIT is not None else float("inf")
        self.setup = None

    def filled_sell(self) -> None:
        self.holding = False
