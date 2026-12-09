# C:\kabu_bot\bot\settings.py をそのまま移したもの（保存先のパスだけ変更）
# ボットの設定。金額や上限はここだけで変える。
from datetime import time
from pathlib import Path

import tempfile
ROOT = Path(__file__).resolve().parent
LOG_DIR = Path(tempfile.gettempdir()) / "paper_bot_logs"   # GitHub Actions 用：記録は一時フォルダへ
KILL_SWITCH = LOG_DIR / "__never__"   # 紙トレードの再生では緊急停止ファイルは使わない

# ---- 足と VWAP
BAR_MINUTES = 5                      # 判断に使う足の長さ（バックテストと同じ5分足）

# ---- 売買ルール（VWAP 押し目買い。backtest/strategy_vwap.py と同じ考え方）
ABOVE = 0.01                         # それまでに終値が VWAP の +1% 以上になった足があること（上昇中）
TOUCH_BAND = 0.002                   # 安値が VWAP の +0.2% 以内まで下がった足 ＝ 押し目の候補
CANCEL_BELOW = 0.003                 # 終値が VWAP を -0.3% 以上割ったら押し目は取りやめ
SETUP_MAX_BARS = 6                   # 押し目の足から何本以内に高値を抜けたら買うか
TAKE_PROFIT = 0.01                   # 買値 +1% で利確（None なら利確せず、損切りか 14:50 まで持つ）
ENTRY_MODE = "pullback"              # "pullback"＝押し目の高値抜けで買う / "momentum"＝上昇中の足の高値を抜けたら押し目を待たずに買う
STOP_MODE = "setup_low"              # "setup_low"＝押し目の足（momentum では直前の足）の安値で損切り / "pct"＝買値 -STOP_PCT で損切り
STOP_PCT = 0.01
REV_DROP = 0.05                      # reversal：前日比この割合以上 下げた銘柄が対象
REV_FROM = time(9, 25)               # reversal：この時刻以降に始まる足で判断
ENTRY_FROM = time(9, 30)             # 新規の買いはこの時刻から
ENTRY_UNTIL = time(14, 0)            # 新規の買いはこの時刻まで
FLATTEN_AT = time(14, 50)            # この時刻に持っているものは全部売る

# ---- 安全装置
LOT = 100                            # 売買単位
MAX_ORDER_VALUE = 200_000            # 1回の買いの金額の上限（円）
MIN_PRICE = 300                      # この値段（円）未満の株は買わない（1ティックのズレが大きすぎるため。②・③共通）
MAX_POSITIONS = 3                    # 同時に持つ銘柄数の上限
MAX_DAILY_LOSS = 10_000              # 1日の損失がこれを超えたら、その日は新規の買いをやめて全部売る（円）
MAX_ORDERS_PER_DAY = 20              # 1日の発注回数の上限（買い・売りの合計）
ONE_ENTRY_PER_SYMBOL = True          # 1銘柄につき1日1回まで

# ---- 仮想の売買（PaperBroker）
PAPER_SLIPPAGE_TICKS = 1             # 成行の約定を何ティック不利にするか
