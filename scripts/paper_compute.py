# 毎日の仮想取引（紙トレード）を、data/paper/ にためたデータから計算する。ネットにはつながない。注文は出さない。
# ルールは cowork_paper_trading_spec.md のとおり（仕様書の ② ③ を ① 下窓の寄り買い・② VWAP 押し目買い と呼ぶ）。
#   python scripts/paper_compute.py            … まだ計算していない日を計算して days.csv / trades.csv に足す
#   python scripts/paper_compute.py --rebuild  … 開始日（paper_common.START）から全部計算し直す
# 資金（2026-12-09 に追加したルール）：元本 300万円 + 前日までの累計損益（①＋②、複利）をその日の資金とする。
#   1回の金額（① 30万円・② 20万円）は変えない。持っている金額の合計（買値×株数）が「資金＋その日の確定損益」を
#   超えないように、① は窓の大きい順に、② は買う時点で、入るだけの株数（100株単位）に減らす。0株なら見送り。
# 出力：data/paper/days.csv・trades.csv（列は仕様書どおり）、data/paper/status.json（日ごとの状態・データの問題）
import logging
import math
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import paper_common as C  # noqa: E402
from paper_bot.engine import Engine  # noqa: E402
from paper_bot.market import Tick, tick_size  # noqa: E402

DAYS = C.P / "days.csv"
TRADES = C.P / "trades.csv"
STATUS = C.P / "status.json"
DAY_COLS = ["date", "us_pct", "rule_day", "gap_trades", "gap_wins", "gap_pnl", "vwap_trades", "vwap_wins", "vwap_pnl",
            "vwap_watch", "gap_cum", "vwap_cum"]
TRADE_COLS = ["date", "method", "symbol", "buy_time", "buy", "sell_time", "sell", "qty", "pnl", "ret_pct", "reason", "name", "sector"]   # 社名・セクター（33業種）は universe.csv から
GAP, VWAP = "① 下窓の寄り買い", "② VWAP 押し目買い"     # 仕様書の ② ③ を、2026-12-09 に ① ② と呼び直した
PRINCIPAL = 3_000_000                        # 元本
# ② の再生で、その日の最初の足（9:00）を使うか。仕様書は「その日の最初の足から」、C:\kabu_bot の再生は 9:05 から（9:00 の足を除く）
FIRST_BAR = "09:05" if "--skip0900" in sys.argv else "09:00"

logging.getLogger("bot").setLevel(logging.WARNING)


def tick2(p: float) -> float:
    """① 用の呼値：3,000円以下 1円、3,000円超 5円、5,000円超 10円、30,000円超 50円、50,000円超 100円"""
    return 1 if p <= 3_000 else 5 if p <= 5_000 else 10 if p <= 30_000 else 50 if p <= 50_000 else 100


def us_move(day: str) -> float | None:
    s = pd.read_csv(C.GSPC, dtype={"date": str})
    s = s[s["date"] < day]["close"]
    return float(s.iloc[-1] / s.iloc[-2] - 1) if len(s) >= 2 else None


def gap_trades(day: str, cap: float) -> list[dict]:
    pn = C.panel(upto=day, n=25)
    O, Cl, V = pn["open"], pn["close"], pn["volume"]
    prev = Cl[Cl.index < day]
    to20 = (prev * V.loc[prev.index]).where(V.loc[prev.index] > 0).tail(20).mean()
    o, c, pc = O.loc[day], Cl.loc[day], prev.iloc[-1]
    gap = o / pc - 1
    ok = (to20 >= 3e8) & (gap <= -0.03) & (o * 100 <= 300_000) & (o >= C.MIN_PRICE) & o.notna() & c.notna() & (o > 0)
    out, room = [], cap
    for code in gap[ok].sort_values().head(10).index:
        op, cl = float(o[code]), float(c[code])
        sh = min(int(300_000 // (op * 100)), int(room // (op * 100))) * 100     # 資金に入るだけ
        if sh <= 0:
            print(f"   ① {code} 資金が足りないので見送り（残り {room:,.0f} 円）")
            continue
        room -= sh * op
        r = cl - op - tick2(op) - tick2(cl)
        out.append({"date": day, "method": GAP, "symbol": code, "buy_time": "09:00", "buy": op, "sell_time": "15:30",
                    "sell": cl, "qty": sh, "pnl": round(sh * r), "ret_pct": round(r / op * 100, 3),
                    "reason": f"窓 {round(gap[code] * 100, 2):.1f}%・大引けで売り"})
    return out


def replay_ticks(bars: pd.DataFrame, day: str) -> list[Tick]:
    """1分足1本を4つの時価に分ける（陽線 始→安→高→終、陰線 始→高→安→終）。時刻は足の開始 +0:01/0:16/0:31/0:46、出来高は4等分を累計。
    ボットはこの時価から5分足と VWAP を自分で作って判断する（2026-12-09 に5分足の再生から1分足の再生に変更）"""
    ev = []
    for s, b in bars.groupby("code", sort=False):
        b = b[b["time"] >= FIRST_BAR].sort_values("time")
        cum = 0.0
        for _, r in b.iterrows():
            t0 = datetime.fromisoformat(f"{day} {r['time']}")
            seq = [r["open"], r["low"], r["high"], r["close"]] if r["close"] >= r["open"] else \
                  [r["open"], r["high"], r["low"], r["close"]]
            for k, p in enumerate(seq):
                cum += r["volume"] / 4
                ev.append(Tick(s, t0 + timedelta(seconds=15 * k + 1), float(p), cum))
    ev.sort(key=lambda x: x.time)
    return ev


def vwap_trades(day: str, watch: list[str], cap: float, gap_cost: float) -> list[dict]:
    bars = pd.read_csv(C.M1 / f"{day}.csv", dtype={"code": str, "time": str})
    bars = bars[bars["code"].isin(watch)]
    eng = Engine(watch, mode="paper")
    allow = eng.risk.allow_buy

    def allow_with_cash(symbol: str, price: float, open_positions: int):
        ok, qty, why = allow(symbol, price, open_positions)
        if not ok:
            return ok, qty, why
        fill = price + tick_size(price)
        held = sum(p.price * p.qty for p in eng.broker.positions.values())
        room = cap + eng.risk.realized_pnl - gap_cost - held           # 資金＋その日の確定損益 − 持っている金額
        q = min(qty, int(room // (fill * 100)) * 100)
        return (True, q, "") if q > 0 else (False, 0, f"資金が足りない（残り {room:,.0f} 円）")

    eng.risk.allow_buy = allow_with_cash
    for tk in replay_ticks(bars, day):
        eng.on_tick(tk)
    for s in list(eng.broker.positions):                      # その日の最後まで持っていたら最後の時価で売る
        p = eng.last_price[s]
        pnl = eng.broker.sell_market(s, p, eng.broker.positions[s].time, "引け（最後の時価）")
        eng.risk.on_close(pnl)
    out = []
    for t in eng.broker.trades:
        out.append({"date": day, "method": VWAP, "symbol": t["symbol"], "buy_time": t["buy_time"].strftime("%H:%M"),
                    "buy": t["buy"], "sell_time": t["sell_time"].strftime("%H:%M"), "sell": t["sell"], "qty": t["qty"],
                    "pnl": round(t["pnl"]), "ret_pct": round((t["sell"] / t["buy"] - 1) * 100, 3), "reason": t["reason"]})
    return out


def max_held(v: list[dict]) -> float:
    """② の同時保有金額の最大（同じ時刻は売りを先に数える）"""
    ev = sorted([(x["buy_time"], 1, x["buy"] * x["qty"]) for x in v] + [(x["sell_time"], 0, -x["buy"] * x["qty"]) for x in v])
    cur = mx = 0.0
    for _, _, a in ev:
        cur += a
        mx = max(mx, cur)
    return mx


def ready(day: str, fetch: dict) -> str | None:
    """計算してよいか。だめなら理由を返す"""
    have = C.daily_dates()
    if day not in have:
        return "その日の日足がまだありません"
    prev = [d for d in have if d < day]
    if not prev:
        return "前営業日の日足がありません"
    n_day = C.read_daily(day)["close"].notna().sum()
    n_prev = C.read_daily(prev[-1])["close"].notna().sum()
    if n_day < 0.97 * n_prev:
        return f"その日の日足がそろっていません（{n_day} / 前営業日 {n_prev} 銘柄）"
    if fetch.get("daily_failed"):
        return f"日足の取得に失敗した銘柄があります：{' '.join(fetch['daily_failed'][:20])}"
    if fetch.get("gspc_failed") or us_move(day) is None:
        return "S&P500 の終値が取れていません"
    m = fetch.get("m1", {}).get(day)
    if not m:
        return "1分足をまだ取得していません"
    if m["failed"]:
        return f"1分足の取得に失敗した銘柄があります：{' '.join(m['failed'])}"
    if not m["last_bar"] or m["last_bar"] < "15:00":
        return f"1分足が最後までそろっていません（最後の足 {m['last_bar']}）"
    if m["watch"] != C.screen(day):
        return "監視銘柄が日足の更新で変わったので、1分足を取り直します"
    return None


def main() -> None:
    rebuild = "--rebuild" in sys.argv
    fetch = C.load_json(C.FETCH_STATUS, {})
    status = {k: v for k, v in C.load_json(STATUS, {}).items() if not rebuild or v.get("state") == "引き継ぎ"}
    days = pd.read_csv(DAYS, dtype=str) if DAYS.exists() else pd.DataFrame(columns=DAY_COLS)
    trades = pd.read_csv(TRADES, dtype=str) if TRADES.exists() else pd.DataFrame(columns=TRADE_COLS)
    if rebuild:     # 計算し直すときも、PC で計算した記録を引き継いだ日（status が「引き継ぎ」）は残す
        keep = {d for d, v in status.items() if v.get("state") == "引き継ぎ"}
        days, trades = days[days["date"].isin(keep)], trades[trades["date"].isin(keep)]
    now = C.now_jst()
    today = now.date().isoformat()
    have = C.daily_dates()
    new_days, new_trades = [], []
    for day in C.weekdays(C.START, today):
        if day in set(days["date"]):
            continue
        if day == today and now.strftime("%H:%M") < "15:40":
            status[day] = {"state": "待ち", "note": "大引け後（15:40以降）に計算します"}
            continue
        if day not in have and any(d > day for d in have):
            status[day] = {"state": "休場", "note": "その日の日足が無いので休場とみなしました"}
            continue
        why = ready(day, fetch)
        if why:
            status[day] = {"state": "待ち", "note": why}
            print(f"{day}: 待ち（{why}）")
            continue
        us = us_move(day)
        rule = us <= -0.01
        watch = fetch["m1"][day]["watch"]
        cap = PRINCIPAL + pd.to_numeric(days["gap_pnl"]).sum() + pd.to_numeric(days["vwap_pnl"]).sum() \
            + sum(x["gap_pnl"] + x["vwap_pnl"] for x in new_days)
        g = gap_trades(day, cap)
        gap_cost = sum(x["buy"] * x["qty"] for x in g)
        v = vwap_trades(day, watch, cap, gap_cost)
        new_trades += g + v
        new_days.append({"date": day, "us_pct": round(us * 100, 2), "rule_day": "取引する日" if rule else "取引しない日（参考）",
                         "gap_trades": len(g), "gap_wins": sum(x["pnl"] > 0 for x in g), "gap_pnl": sum(x["pnl"] for x in g),
                         "vwap_trades": len(v), "vwap_wins": sum(x["pnl"] > 0 for x in v), "vwap_pnl": sum(x["pnl"] for x in v),
                         "vwap_watch": " ".join(watch)})
        status[day] = {"state": "確定", "note": f"{now:%Y-%m-%d %H:%M} に計算", "first_bar": FIRST_BAR,
                       "capital": round(cap), "max_held": round(gap_cost + max_held(v))}
        print(f"{day}: S&P500 {us * 100:+.2f}% / ① {len(g)}件 {sum(x['pnl'] for x in g):+,}円 / ② {len(v)}件 {sum(x['pnl'] for x in v):+,}円")
        for x in g + v:
            print(f"   {x['method'][:1]} {x['symbol']} {x['buy_time']} {x['buy']} → {x['sell_time']} {x['sell']} {x['qty']}株 {x['pnl']:+,} {x['reason']}")
    if new_days:
        days = pd.concat([days, pd.DataFrame(new_days)], ignore_index=True)
        trades = pd.concat([trades, pd.DataFrame(new_trades, columns=TRADE_COLS)], ignore_index=True)
    days = days.sort_values("date").reset_index(drop=True)
    for k in ["gap", "vwap"]:
        days[f"{k}_cum"] = pd.to_numeric(days[f"{k}_pnl"]).cumsum().astype("Int64")
    trades["method"] = trades["method"].replace({"② 下窓の寄り買い": GAP, "③ VWAP 押し目買い": VWAP})
    uni = pd.read_csv(C.P / "universe.csv", dtype=str).set_index("code")
    trades["name"] = trades["symbol"].map(uni["name"])
    trades["sector"] = trades["symbol"].map(uni["sector33"])
    trades = trades.sort_values(["date"], kind="stable")
    days[DAY_COLS].to_csv(DAYS, index=False)
    trades[TRADE_COLS].to_csv(TRADES, index=False)
    C.save_json(STATUS, dict(sorted(status.items())))


if __name__ == "__main__":
    main()
