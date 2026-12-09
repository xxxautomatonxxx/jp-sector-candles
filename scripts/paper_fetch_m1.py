# 比較用：② の監視15銘柄の1分足を yfinance から取って data/paper/m1/<日付>.csv に保存する（毎日の計算には使わない）。
#   python scripts/paper_fetch_m1.py 2026-12-03 2026-12-09
# 1分足は直近約30日分まで、1回の取得は7日以内。監視銘柄は fetch_status.json の m5[日付].watch と同じ。
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import yfinance as yf

sys.path.insert(0, str(Path(__file__).resolve().parent))
import paper_common as C  # noqa: E402

M1 = C.P / "m1"


def main() -> None:
    start, end = sys.argv[1], sys.argv[2]
    fetch = C.load_json(C.FETCH_STATUS, {})
    M1.mkdir(parents=True, exist_ok=True)
    for day in C.weekdays(start, end):
        m = fetch.get("m5", {}).get(day)
        if not m:
            continue
        watch = m["watch"]
        nxt = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
        rows, failed = [], []
        for attempt in range(3):
            todo = [s for s in watch if s not in {r[0] for r in rows}]
            if not todo:
                break
            df = yf.download([f"{s}.T" for s in todo], start=day, end=nxt, interval="1m", auto_adjust=False,
                             progress=False, threads=True, group_by="column")
            for s in todo:
                t = f"{s}.T"
                if df is None or df.empty or t not in df["Close"].columns or df["Close"][t].dropna().empty:
                    continue
                b = pd.DataFrame({k.lower(): df[k][t] for k in ["Open", "High", "Low", "Close", "Volume"]}).dropna(subset=["close"])
                b.index = pd.to_datetime(b.index).tz_convert("Asia/Tokyo").tz_localize(None)
                for ts, r in b[b.index.normalize() == pd.Timestamp(day)].iterrows():
                    rows.append([s, ts.strftime("%H:%M"), r["open"], r["high"], r["low"], r["close"], r["volume"]])
            time.sleep(5)
        failed = [s for s in watch if s not in {r[0] for r in rows}]
        pd.DataFrame(rows, columns=["code", "time", "open", "high", "low", "close", "volume"]) \
            .to_csv(M1 / f"{day}.csv", index=False, float_format="%.10g")
        print(f"{day}: {len(rows)} 本・取れなかった銘柄 {failed}")


if __name__ == "__main__":
    main()
