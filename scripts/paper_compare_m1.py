# 比較用：② VWAP 押し目買いを、5分足の再生と1分足の再生で計算して並べる（毎日の計算には使わない）。
#   python scripts/paper_compare_m1.py 2026-12-03 2026-12-09
# どちらもボット本体は同じ（判断は5分足）。違うのは時価の作り方だけ：
#   5分足：1本を4つの時価（足の開始 +0:01/1:11/2:21/3:31）
#   1分足：1本を4つの時価（足の開始 +0:01/0:16/0:31/0:46）。5分足はボットが時価から自分で作る
# 監視銘柄は fetch_status.json の m5[日付].watch。資金の上限は考えない（12/3〜12/9 は上限に届いていない）。
import logging
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import paper_common as C  # noqa: E402
from paper_bot.engine import Engine  # noqa: E402
from paper_bot.market import Tick  # noqa: E402

logging.getLogger("bot").setLevel(logging.WARNING)
STEP = {"5m": [timedelta(minutes=k, seconds=10 * k + 1) for k in range(4)],
        "1m": [timedelta(seconds=15 * k + 1) for k in range(4)]}


def ticks(bars: pd.DataFrame, day: str, kind: str) -> list[Tick]:
    ev = []
    for s, b in bars.groupby("code", sort=False):
        cum = 0.0
        for _, r in b.sort_values("time").iterrows():
            t0 = datetime.fromisoformat(f"{day} {r['time']}")
            seq = [r["open"], r["low"], r["high"], r["close"]] if r["close"] >= r["open"] else \
                  [r["open"], r["high"], r["low"], r["close"]]
            for dt, p in zip(STEP[kind], seq):
                cum += r["volume"] / 4
                ev.append(Tick(s, t0 + dt, float(p), cum))
    ev.sort(key=lambda x: x.time)
    return ev


def run(day: str, watch: list[str], kind: str) -> list[dict]:
    bars = pd.read_csv((C.M5 if kind == "5m" else C.P / "m1") / f"{day}.csv", dtype={"code": str, "time": str})
    eng = Engine(watch, mode="paper")
    for tk in ticks(bars[bars["code"].isin(watch)], day, kind):
        eng.on_tick(tk)
    for s in list(eng.broker.positions):
        eng.broker.sell_market(s, eng.last_price[s], eng.broker.positions[s].time, "引け（最後の時価）")
    return [{"day": day, "kind": kind, "symbol": t["symbol"], "buy_time": t["buy_time"].strftime("%H:%M:%S"),
             "buy": t["buy"], "sell_time": t["sell_time"].strftime("%H:%M:%S"), "sell": t["sell"], "qty": t["qty"],
             "pnl": round(t["pnl"]), "reason": t["reason"].split("（")[0]} for t in eng.broker.trades]


def main() -> None:
    fetch = C.load_json(C.FETCH_STATUS, {})
    out = []
    for day in C.weekdays(sys.argv[1], sys.argv[2]):
        m = fetch.get("m5", {}).get(day)
        if not m or not (C.P / "m1" / f"{day}.csv").exists():
            continue
        for kind in ["5m", "1m"]:
            out += run(day, m["watch"], kind)
    df = pd.DataFrame(out)
    df.to_csv(C.P / "compare_m1.csv", index=False)
    print(df.to_string())
    print(df.groupby(["day", "kind"])["pnl"].agg(["count", "sum"]).unstack("kind").to_string())


if __name__ == "__main__":
    main()
