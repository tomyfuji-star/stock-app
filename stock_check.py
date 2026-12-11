# VERSION 9.6 - NaN FALLBACK (fast_info) & REFRESH ROUTE
from flask import Flask, render_template_string, url_for, request
import pandas as pd
import yfinance as yf
import re
import os
import time

app = Flask(__name__, static_folder='.', static_url_path='')

# --- キャッシュ設定 ---
cache_storage = {
    "last_update": 0,
    "results": None,
    "total_profit": 0,
    "total_div": 0,
    "total_assets": 0,
    "realized_gain": 0,
    "trust_return": 0,
    "usdjpy": 160.0
}
CACHE_TIMEOUT = 300

SPREADSHEET_CSV_URL = (
    "https://docs.google.com/spreadsheets/d/"
    "1vwvK6QfG9LUL5CsR9jSbjNvE4CGjwtk03kjxNiEmR_M"
    "/export?format=csv&gid=1052470389"
)

SPREADSHEET_REALIZED_URL = (
    "https://docs.google.com/spreadsheets/d/"
    "1vwvK6QfG9LUL5CsR9jSbjNvE4CGjwtk03kjxNiEmR_M"
    "/export?format=csv&gid=679093275"
)

def to_float(val):
    try:
        val = re.sub(r"[^\d.-]", "", str(val))
        return float(val) if val else 0.0
    except:
        return 0.0

def get_stable_usdjpy(data=None):
    """yfinanceのダウンロード済みdataからUSDJPY=Xを取得する。失敗時はフォールバック"""
    try:
        if data is not None and "USDJPY=X" in data.columns.get_level_values(0) if hasattr(data.columns, "get_level_values") else "USDJPY=X" in data:
            df_fx = data["USDJPY=X"].dropna(subset=["Close"]) if hasattr(data.columns, "get_level_values") else data.dropna(subset=["Close"])
            if not df_fx.empty:
                return float(df_fx["Close"].iloc[-1])
    except Exception as e:
        print(f"為替データ解析エラー: {e}")
    # フォールバック: yfinanceで単独取得
    try:
        fx = yf.Ticker("USDJPY=X")
        hist = fx.history(period="2d")
        if not hist.empty:
            return float(hist["Close"].iloc[-1])
    except Exception as e:
        print(f"為替単独取得エラー: {e}")
    return 160.25

def get_extra_gains():
    try:
        df = pd.read_csv(SPREADSHEET_REALIZED_URL, header=None)
        realized_gain = to_float(df.iloc[1, 1])
        dividend      = to_float(df.iloc[1, 2])
        trust_return  = to_float(df.iloc[1, 4])
        return realized_gain, dividend, trust_return
    except Exception as e:
        print(f"実利シート取得エラー: {e}")
        return 0.0, 0.0, 0.0

@app.route("/")
@app.route("/refresh")
def index():
    global cache_storage
    current_time = time.time()
    
    force_update = (
        request.path == "/refresh"
        or request.args.get("update_earnings") == "1"
        or request.args.get("refresh") == "1"
    )

    if not force_update and cache_storage["results"] and (current_time - cache_storage["last_update"] < CACHE_TIMEOUT):
        realized_gain, dividend, trust_return = get_extra_gains()
        return render_template_string(HTML_TEMPLATE,
                                     results=cache_storage["results"],
                                     total_profit=cache_storage["total_profit"],
                                     total_dividend_income=cache_storage["total_div"],
                                     total_assets=cache_storage["total_assets"],
                                     realized_gain=realized_gain,
                                     dividend=dividend,
                                     trust_return=trust_return,
                                     usdjpy=round(cache_storage.get("usdjpy", 160.0), 2))

    try:
        df = pd.read_csv(SPREADSHEET_CSV_URL)
        df.columns = df.columns.str.strip()
        df['証券コード'] = df['証券コード'].astype(str).str.strip().str.upper()
        
        valid_df = df[df['証券コード'].str.match(r'^[A-Z0-9.-]+$', na=False)].copy()
        
        # 🟢 判定ロジック（デジタルグリッド 350A / 507A などの日本株新コードにも対応）
        tickers_map = {}
        is_us_stock_map = {}
        for c in valid_df['証券コード']:
            if c.isdigit() and len(c) == 4:
                is_us = False
            elif re.match(r'^\d{3,4}[A-Z]$', c):
                is_us = False
            else:
                is_us = True
                
            tickers_map[c] = c if is_us else f"{c}.T"
            is_us_stock_map[c] = is_us
            
        unique_tickers = list(set(tickers_map.values()))
        download_tickers = unique_tickers + ["USDJPY=X"]
        
        # 一括ダウンロード（為替も同時取得）
        data = yf.download(download_tickers, period="5d", group_by='ticker', progress=False, actions=False)
        
        usdjpy = get_stable_usdjpy(data)
        results = []
        
        for _, row in valid_df.iterrows():
            c = row['証券コード']
            ticker_code = tickers_map[c]
            is_us_stock = is_us_stock_map[c]
            
            price, day_change, day_change_pct = 0.0, 0.0, 0.0
            
            try:
                if len(unique_tickers) == 1:
                    raw_df = data
                else:
                    raw_df = data[ticker_code] if ticker_code in data else pd.DataFrame()

                ticker_df = raw_df.dropna(subset=['Close']) if not raw_df.empty and 'Close' in raw_df else pd.DataFrame()

                if len(ticker_df) >= 2:
                    price = float(ticker_df['Close'].iloc[-1])
                    prev = float(ticker_df['Close'].iloc[-2])
                    day_change = price - prev
                    day_change_pct = (day_change / prev) * 100
                elif len(ticker_df) == 1:
                    price = float(ticker_df['Close'].iloc[-1])

                # 直近日のCloseがNaN、またはデータ自体が空の場合は fast_info で補完
                is_latest_nan = (not raw_df.empty and 'Close' in raw_df and pd.isna(raw_df['Close'].iloc[-1]))
                if ticker_df.empty or is_latest_nan:
                    fi = yf.Ticker(ticker_code).fast_info
                    last_p = fi.get("lastPrice") or fi.get("last_price")
                    prev_c = fi.get("previousClose") or fi.get("previous_close")
                    if last_p:
                        price = float(last_p)
                        if prev_c:
                            prev = float(prev_c)
                            day_change = price - prev
                            day_change_pct = (day_change / prev) * 100 if prev else 0.0
            except Exception as e:
                print(f"データ解析エラー ({ticker_code}): {e}")

            annual_div = to_float(row.get("予想配当金", 0))
            buy_price = to_float(row.get("取得時"))
            qty = int(to_float(row.get("株数")))

            rate = usdjpy if is_us_stock else 1.0
            
            price_jpy = price * rate
            buy_price_jpy = buy_price * rate
            annual_div_jpy = annual_div * rate
            day_change_jpy = day_change * rate

            profit = int((price_jpy - buy_price_jpy) * qty) if price > 0 else 0
            market_value = int(price_jpy * qty)
            div_amt = int(annual_div_jpy * qty)

            display_earnings = str(row.get("決算発表日", "---"))
            if display_earnings == "nan" or display_earnings == "":
                display_earnings = "---"

            earnings_sort = display_earnings if "/" in display_earnings else "99/99"
            name = str(row.get("銘柄", ""))
