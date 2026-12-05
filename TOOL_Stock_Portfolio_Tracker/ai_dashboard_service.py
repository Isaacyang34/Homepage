# -*- coding: utf-8 -*-
"""
Stock Portfolio Tracker - 台股量化戰情室核心資料與演算法引擎 (ai_dashboard_service.py)
提供 100% 真實數據與可驗證公式之：
1. 日 K 線、三大法人、融資融券抓取（FinMind API + yfinance 備援 + 本地 SQLite 快取）
2. 技術指標（MA5/MA20/MA60, KD(9,3,3), MACD(12,26,9), RSI(14), 年化波動率）
3. K 線型態自動辨識（跳空缺口、錘子線、晨星、夜星、三角收斂、多頭／空頭旗形）
4. 六維量化評分與雙股對比（基準 100 歸一化走勢、六維雷達、指標對照）
5. 技術面條件選股（KD 黃金交叉、低檔 KD 金叉、站上 MA20、多頭型態觸發等）
6. 策略回測引擎（防未來函數次日開盤成交、台股真實手續費與證交稅、逐筆交易明細）
7. 個股新聞 RSS 情緒分析（內建繁體財經正負向詞典＋可選 LLM API 深度研判）
8. CSV 原始資料與單檔離線 HTML 報告匯出
"""
import os
import sys
import re
import csv
import json
import math
import time
import html as html_lib
import sqlite3
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from typing import List, Dict, Any, Optional, Tuple

import requests

try:
    import yfinance as yf
except Exception:
    yf = None

try:
    from taiwan_stocks_data import TAIWAN_STOCKS_OFFICIAL_MAP as TAIWAN_STOCKS_DICT
except Exception:
    TAIWAN_STOCKS_DICT = {}


# =====================================================================
# 0. 工具函式與本地快取 (SQLite)
# =====================================================================

DEFAULT_SCAN_POOL = [
    "2330", "2317", "2454", "2308", "2382",
    "3231", "2356", "2376", "3017", "6669",
    "2468", "2471", "3008", "2303", "2881",
    "2882", "2891", "2603", "2609", "0050",
    "0056", "00878", "00919", "2379", "3034",
]

POSITIVE_NEWS_WORDS = [
    "漲停", "大漲", "創高", "新高", "營收創高", "年增", "成長", "獲利", "優於預期",
    "買超", "加碼", "上調", "看旺", "受惠", "訂單", "擴產", "突破", "強漲", "翻紅",
    "利多", "滿載", "爆發", "雙位數", "毛利率升", "配息", "高殖利率", "領漲", "回溫",
    "轉盈", "展望樂觀", "目標價上調", "法說報喜", "急單", "拉貨", "AI需求"
]

NEGATIVE_NEWS_WORDS = [
    "跌停", "大跌", "重挫", "破底", "新低", "衰退", "年減", "虧損", "不如預期",
    "賣超", "減碼", "下調", "看淡", "衝擊", "砍單", "修正", "跌破", "翻黑", "重跌",
    "利空", "庫存", "萎縮", "毛利率降", "貼息", "外資提款", "警示", "處置", "違約",
    "轉虧", "展望保守", "目標價下調", "匯損", "罰款", "訴訟", "跳水", "承壓"
]


def normalize_tw_code(symbol: str) -> str:
    """將 '2330.TW' / '2330.TWO' / '2330' 統一正規化為純代碼 '2330'"""
    s = str(symbol or "").strip().upper()
    s = re.sub(r"\.(TW|TWO)$", "", s)
    return s


def is_etf_code(code: str) -> bool:
    """判斷是否為台股 ETF（證交稅 0.1%，一般股票 0.3%）"""
    c = normalize_tw_code(code)
    return c.startswith(("00", "01", "02"))


def resolve_stock_name(symbol: str) -> str:
    """透過內建台股字典查詢股票中文名稱"""
    code = normalize_tw_code(symbol)
    if code in TAIWAN_STOCKS_DICT:
        val = TAIWAN_STOCKS_DICT[code]
        if isinstance(val, dict):
            return val.get("name", code)
        if isinstance(val, (list, tuple)) and val:
            return str(val[0])
        return str(val)
    return code


def _get_cache_db_path() -> str:
    if getattr(sys, "frozen", False):
        base_dir = os.path.dirname(os.path.abspath(sys.executable))
    else:
        p = os.path.dirname(os.path.abspath(__file__))
        # 若由 app_core.pkg (zipimport) 載入，os.path.dirname(__file__) 會指向 .pkg 檔案本身而非目錄
        while p and (p.lower().endswith(".pkg") or not os.path.isdir(p)):
            parent = os.path.dirname(p)
            if parent == p:
                break
            p = parent
        if os.path.basename(p).lower() == "modules":
            p = os.path.dirname(p)
        base_dir = p or os.getcwd()
    return os.path.join(base_dir, "ai_market_cache.db")


class MarketCacheDB:
    """獨立 SQLite 快取層（不干擾 portfolio.db 加密帳本）"""

    def __init__(self, db_path: Optional[str] = None):
        self.db_path = db_path or _get_cache_db_path()
        try:
            self._init_schema()
        except Exception:
            import tempfile
            self.db_path = os.path.join(tempfile.gettempdir(), "spt_ai_market_cache.db")
            try:
                self._init_schema()
            except Exception:
                pass

    def _init_schema(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS kv_cache (
                    cache_key TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    source TEXT,
                    updated_at REAL NOT NULL
                )
            """)
            conn.commit()

    def get(self, key: str, ttl_seconds: int = 3600 * 6) -> Optional[Dict[str, Any]]:
        try:
            with sqlite3.connect(self.db_path) as conn:
                row = conn.execute(
                    "SELECT payload, source, updated_at FROM kv_cache WHERE cache_key = ?",
                    (key,)
                ).fetchone()
            if not row:
                return None
            payload_str, source, updated_at = row
            if (time.time() - float(updated_at)) > ttl_seconds:
                return None
            return {
                "data": json.loads(payload_str),
                "source": source or "cache",
                "updated_at": updated_at,
                "from_cache": True
            }
        except Exception:
            return None

    def set(self, key: str, data: Any, source: str = "live"):
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.execute(
                    """
                    INSERT INTO kv_cache (cache_key, payload, source, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(cache_key) DO UPDATE SET
                        payload = excluded.payload,
                        source = excluded.source,
                        updated_at = excluded.updated_at
                    """,
                    (key, json.dumps(data, ensure_ascii=False), source, time.time())
                )
                conn.commit()
        except Exception:
            pass


_CACHE_DB = MarketCacheDB()


# =====================================================================
# 1. 真實資料抓取層 (FinMind + yfinance 備援)
# =====================================================================

class MarketDataProvider:
    """台股日 K、三大法人、融資融券真實資料供應器"""

    FINMIND_URL = "https://api.finmindtrade.com/api/v4/data"
    HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

    @classmethod
    def _fetch_finmind(cls, dataset: str, code: str, start_date: str, token: str = "") -> Optional[List[Dict[str, Any]]]:
        params = {
            "dataset": dataset,
            "data_id": code,
            "start_date": start_date,
        }
        if token:
            params["token"] = token.strip()
        try:
            resp = requests.get(cls.FINMIND_URL, params=params, headers=cls.HEADERS, timeout=12)
            if resp.status_code != 200:
                return None
            js = resp.json()
            if js.get("status") == 200 and isinstance(js.get("data"), list) and len(js["data"]) > 0:
                return js["data"]
        except Exception:
            return None
        return None

    @classmethod
    def fetch_daily_ohlcv(cls, symbol: str, days: int = 380, finmind_token: str = "", force_refresh: bool = False) -> Dict[str, Any]:
        """
        取得台股真實日 K 線（優先 FinMind，備援 yfinance）。
        回傳格式: {"symbol": code, "name": name, "source": str, "records": [{"date","open","high","low","close","volume"}, ...]}
        """
        code = normalize_tw_code(symbol)
        name = resolve_stock_name(code)
        cache_key = f"ohlcv:{code}:{days}"
        if not force_refresh:
            cached = _CACHE_DB.get(cache_key, ttl_seconds=3600 * 4)
            if cached and isinstance(cached.get("data"), list) and len(cached["data"]) > 0:
                return {
                    "symbol": code,
                    "name": name,
                    "source": f"{cached['source']} (快取)",
                    "records": cached["data"],
                }

        start_date = (datetime.now() - timedelta(days=int(days * 1.6))).strftime("%Y-%m-%d")
        records: List[Dict[str, Any]] = []
        source_used = "無資料"

        # 1) 優先 FinMind TaiwanStockPrice
        fm_rows = cls._fetch_finmind("TaiwanStockPrice", code, start_date, token=finmind_token)
        if fm_rows:
            for r in fm_rows:
                try:
                    c_val = float(r.get("close", 0))
                    o_val = float(r.get("open", c_val))
                    h_val = float(r.get("max", max(o_val, c_val)))
                    l_val = float(r.get("min", min(o_val, c_val)))
                    vol_shares = float(r.get("Trading_Volume", 0))
                    if c_val <= 0:
                        continue
                    records.append({
                        "date": str(r.get("date", ""))[:10],
                        "open": round(o_val, 2),
                        "high": round(h_val, 2),
                        "low": round(l_val, 2),
                        "close": round(c_val, 2),
                        "volume": int(round(vol_shares / 1000.0)),  # 統一轉為「張」
                    })
                except Exception:
                    continue
            if records:
                source_used = "FinMind"

        # 2) 純 requests 備援：Yahoo Finance v8 Chart API（免 yfinance，100% 相容凍結 EXE）
        if not records:
            for suffix in (".TW", ".TWO"):
                try:
                    y_url = f"https://query1.finance.yahoo.com/v8/finance/chart/{code}{suffix}?range=2y&interval=1d"
                    yr = requests.get(y_url, headers=cls.HEADERS, timeout=12)
                    if yr.status_code != 200:
                        continue
                    yj = yr.json()
                    res_list = (yj.get("chart") or {}).get("result") or []
                    if not res_list:
                        continue
                    r0 = res_list[0]
                    ts_list = r0.get("timestamp") or []
                    quote = ((r0.get("indicators") or {}).get("quote") or [{}])[0]
                    opens = quote.get("open") or []
                    highs = quote.get("high") or []
                    lows = quote.get("low") or []
                    closes = quote.get("close") or []
                    vols = quote.get("volume") or []
                    for i, ts in enumerate(ts_list):
                        c_val = closes[i] if i < len(closes) else None
                        if c_val is None or c_val <= 0:
                            continue
                        o_val = opens[i] if (i < len(opens) and opens[i] is not None) else c_val
                        h_val = highs[i] if (i < len(highs) and highs[i] is not None) else max(o_val, c_val)
                        l_val = lows[i] if (i < len(lows) and lows[i] is not None) else min(o_val, c_val)
                        v_val = vols[i] if (i < len(vols) and vols[i] is not None) else 0
                        records.append({
                            "date": datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d"),
                            "open": round(float(o_val), 2),
                            "high": round(float(h_val), 2),
                            "low": round(float(l_val), 2),
                            "close": round(float(c_val), 2),
                            "volume": int(round(float(v_val) / 1000.0)),
                        })
                    if records:
                        source_used = f"Yahoo HTTP ({suffix})"
                        break
                except Exception:
                    continue

        # 3) 備援 yfinance (.TW -> .TWO)
        if not records and yf is not None:
            for suffix in (".TW", ".TWO"):
                try:
                    ticker = yf.Ticker(f"{code}{suffix}")
                    hist = ticker.history(start=start_date, auto_adjust=False)
                    if hist is not None and not hist.empty:
                        for idx, row in hist.iterrows():
                            c_val = float(row["Close"])
                            if math.isnan(c_val) or c_val <= 0:
                                continue
                            o_val = float(row["Open"]) if not math.isnan(float(row["Open"])) else c_val
                            h_val = float(row["High"]) if not math.isnan(float(row["High"])) else max(o_val, c_val)
                            l_val = float(row["Low"]) if not math.isnan(float(row["Low"])) else min(o_val, c_val)
                            vol_val = float(row["Volume"]) if not math.isnan(float(row["Volume"])) else 0.0
                            records.append({
                                "date": idx.strftime("%Y-%m-%d"),
                                "open": round(o_val, 2),
                                "high": round(h_val, 2),
                                "low": round(l_val, 2),
                                "close": round(c_val, 2),
                                "volume": int(round(vol_val / 1000.0)),
                            })
                        if records:
                            source_used = f"yfinance ({suffix})"
                            break
                except Exception:
                    continue

        # 依日期排序與去重
        dedup = {}
        for r in records:
            dedup[r["date"]] = r
        records = [dedup[d] for d in sorted(dedup.keys())]

        if records:
            _CACHE_DB.set(cache_key, records, source=source_used)

        return {
            "symbol": code,
            "name": name,
            "source": source_used,
            "records": records,
        }

    @classmethod
    def fetch_chips_data(cls, symbol: str, days: int = 120, finmind_token: str = "", force_refresh: bool = False) -> Dict[str, Any]:
        """取得真實三大法人買賣超與融資融券資料（FinMind）"""
        code = normalize_tw_code(symbol)
        cache_key = f"chips:{code}:{days}"
        if not force_refresh:
            cached = _CACHE_DB.get(cache_key, ttl_seconds=3600 * 4)
            if cached and isinstance(cached.get("data"), dict):
                d = dict(cached["data"])
                d["source"] = f"{cached['source']} (快取)"
                return d

        start_date = (datetime.now() - timedelta(days=int(days * 1.6))).strftime("%Y-%m-%d")

        # 1. 三大法人
        inst_raw = cls._fetch_finmind("TaiwanStockInstitutionalInvestorsBuySell", code, start_date, token=finmind_token) or []
        inst_by_date: Dict[str, Dict[str, float]] = {}
        for r in inst_raw:
            dt = str(r.get("date", ""))[:10]
            nm = str(r.get("name", ""))
            net_lots = (float(r.get("buy", 0)) - float(r.get("sell", 0))) / 1000.0
            if dt not in inst_by_date:
                inst_by_date[dt] = {"date": dt, "foreign": 0.0, "trust": 0.0, "dealer": 0.0, "total": 0.0}
            if "Foreign" in nm:
                inst_by_date[dt]["foreign"] += net_lots
            elif "Investment_Trust" in nm:
                inst_by_date[dt]["trust"] += net_lots
            elif "Dealer" in nm:
                inst_by_date[dt]["dealer"] += net_lots
            inst_by_date[dt]["total"] = round(
                inst_by_date[dt]["foreign"] + inst_by_date[dt]["trust"] + inst_by_date[dt]["dealer"], 1
            )

        inst_list = []
        for dt in sorted(inst_by_date.keys()):
            row = inst_by_date[dt]
            row["foreign"] = round(row["foreign"], 1)
            row["trust"] = round(row["trust"], 1)
            row["dealer"] = round(row["dealer"], 1)
            inst_list.append(row)

        # 2. 融資融券
        margin_raw = cls._fetch_finmind("TaiwanStockMarginPurchaseShortSale", code, start_date, token=finmind_token) or []
        margin_list = []
        for r in margin_raw:
            try:
                m_today = float(r.get("MarginPurchaseTodayBalance", 0))
                m_prev = float(r.get("MarginPurchaseYesterdayBalance", m_today))
                s_today = float(r.get("ShortSaleTodayBalance", 0))
                s_prev = float(r.get("ShortSaleYesterdayBalance", s_today))
                margin_list.append({
                    "date": str(r.get("date", ""))[:10],
                    "margin_balance": int(round(m_today)),
                    "margin_change": int(round(m_today - m_prev)),
                    "short_balance": int(round(s_today)),
                    "short_change": int(round(s_today - s_prev)),
                })
            except Exception:
                continue
        margin_list.sort(key=lambda x: x["date"])

        source = "FinMind" if (inst_list or margin_list) else "無資料 (可能受 API 限流或非上市櫃標的)"
        result = {
            "symbol": code,
            "source": source,
            "institutional": inst_list,
            "margin": margin_list,
        }
        if inst_list or margin_list:
            _CACHE_DB.set(cache_key, result, source="FinMind")
        return result


# =====================================================================
# 2. 技術指標與 K 線型態自動偵測引擎 (100% 數學公式可驗算)
# =====================================================================

def compute_technical_indicators(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    對日 K 序列計算完整技術指標（不修改原 list，回傳新副本）：
    - ma5, ma20, ma60
    - k9, d9 (標準 9,3,3 隨機指標)
    - rsi14 (Wilder RSI 14)
    - macd_dif, macd_dea, macd_hist (12,26,9)
    - vol_20d_ann (20日年化波動率 %)
    """
    if not records:
        return []
    out = [dict(r) for r in records]
    n = len(out)
    closes = [float(r["close"]) for r in out]
    highs = [float(r["high"]) for r in out]
    lows = [float(r["low"]) for r in out]

    # Moving averages
    for i in range(n):
        out[i]["ma5"] = round(sum(closes[i - 4:i + 1]) / 5.0, 2) if i >= 4 else None
        out[i]["ma20"] = round(sum(closes[i - 19:i + 1]) / 20.0, 2) if i >= 19 else None
        out[i]["ma60"] = round(sum(closes[i - 59:i + 1]) / 60.0, 2) if i >= 59 else None

    # KD (9, 3, 3)
    k_val, d_val = 50.0, 50.0
    for i in range(n):
        if i < 8:
            out[i]["k9"] = None
            out[i]["d9"] = None
            continue
        hh = max(highs[i - 8:i + 1])
        ll = min(lows[i - 8:i + 1])
        rsv = 50.0 if hh == ll else ((closes[i] - ll) / (hh - ll)) * 100.0
        k_val = (2.0 / 3.0) * k_val + (1.0 / 3.0) * rsv
        d_val = (2.0 / 3.0) * d_val + (1.0 / 3.0) * k_val
        out[i]["k9"] = round(k_val, 2)
        out[i]["d9"] = round(d_val, 2)

    # RSI (14)
    gains = [0.0] * n
    losses = [0.0] * n
    for i in range(1, n):
        diff = closes[i] - closes[i - 1]
        gains[i] = max(diff, 0.0)
        losses[i] = max(-diff, 0.0)
    avg_gain = None
    avg_loss = None
    for i in range(n):
        if i < 14:
            out[i]["rsi14"] = None
        elif i == 14:
            avg_gain = sum(gains[1:15]) / 14.0
            avg_loss = sum(losses[1:15]) / 14.0
            rs = 999.0 if avg_loss == 0 else avg_gain / avg_loss
            out[i]["rsi14"] = round(100.0 - (100.0 / (1.0 + rs)), 2)
        else:
            avg_gain = (avg_gain * 13.0 + gains[i]) / 14.0
            avg_loss = (avg_loss * 13.0 + losses[i]) / 14.0
            rs = 999.0 if avg_loss == 0 else avg_gain / avg_loss
            out[i]["rsi14"] = round(100.0 - (100.0 / (1.0 + rs)), 2)

    # MACD (12, 26, 9)
    ema12 = closes[0]
    ema26 = closes[0]
    dea = 0.0
    k12 = 2.0 / 13.0
    k26 = 2.0 / 27.0
    k9 = 2.0 / 10.0
    for i in range(n):
        ema12 = closes[i] * k12 + ema12 * (1.0 - k12)
        ema26 = closes[i] * k26 + ema26 * (1.0 - k26)
        dif = ema12 - ema26
        dea = dif * k9 + dea * (1.0 - k9)
        hist = dif - dea
        out[i]["macd_dif"] = round(dif, 3)
        out[i]["macd_dea"] = round(dea, 3)
        out[i]["macd_hist"] = round(hist, 3)

    # 20-day annualized volatility (%)
    daily_rets = [0.0] * n
    for i in range(1, n):
        if closes[i - 1] > 0:
            daily_rets[i] = (closes[i] - closes[i - 1]) / closes[i - 1]
    for i in range(n):
        if i < 20:
            out[i]["vol_20d_ann"] = None
        else:
            window = daily_rets[i - 19:i + 1]
            mean_r = sum(window) / 20.0
            var_r = sum((x - mean_r) ** 2 for x in window) / 19.0
            out[i]["vol_20d_ann"] = round(math.sqrt(max(var_r, 0.0)) * math.sqrt(252.0) * 100.0, 2)

    return out


def _linreg_slope_intercept(xs: List[float], ys: List[float]) -> Tuple[float, float]:
    n = len(xs)
    if n < 2:
        return 0.0, (ys[0] if ys else 0.0)
    mx = sum(xs) / n
    my = sum(ys) / n
    denom = sum((x - mx) ** 2 for x in xs)
    if denom == 0:
        return 0.0, my
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / denom
    intercept = my - slope * mx
    return slope, intercept


def detect_kline_patterns(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    偵測 6 大 K 線與幾何型態（全條件數學公式化，可單元測試）：
    1. 跳空缺口（向上跳空 / 向下跳空）
    2. 錘子線（長下影線支撐反轉訊號）
    3. 晨星（三根 K 棒底部反轉）
    4. 夜星（三根 K 棒頭部反轉）
    5. 三角收斂（區間局部高點遞減、局部低點遞增且振幅收斂）
    6. 多頭／空頭旗形（急漲/急跌旗桿＋反向溫和收斂旗面）

    回傳:
      {
        "markers": [{"index", "date", "code", "label", "direction", "price", "detail"}, ...],
        "channels": [{"type", "label", "direction", "start_idx", "end_idx", "upper": (y1,y2), "lower": (y1,y2), "detail"}, ...]
      }
    """
    markers: List[Dict[str, Any]] = []
    channels: List[Dict[str, Any]] = []
    n = len(records)
    if n < 3:
        return {"markers": markers, "channels": channels}

    for i in range(n):
        r = records[i]
        o, h, l, c = float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"])
        dt = r["date"]
        body = abs(c - o)
        full_range = max(h - l, 1e-6)
        upper_shadow = h - max(o, c)
        lower_shadow = min(o, c) - l

        # 1) 跳空缺口 (Gap Up / Gap Down, 缺口幅度 >= 0.8%)
        if i >= 1:
            prev = records[i - 1]
            ph, pl = float(prev["high"]), float(prev["low"])
            if l > ph and ((l - ph) / max(ph, 1e-6)) >= 0.008:
                gap_pct = (l - ph) / ph * 100.0
                markers.append({
                    "index": i, "date": dt, "code": "GAP_UP", "label": "跳空↑",
                    "direction": "bull", "price": l,
                    "detail": f"向上跳空缺口 +{gap_pct:.2f}% ({ph:.2f}→{l:.2f})"
                })
            elif h < pl and ((pl - h) / max(pl, 1e-6)) >= 0.008:
                gap_pct = (pl - h) / pl * 100.0
                markers.append({
                    "index": i, "date": dt, "code": "GAP_DOWN", "label": "跳空↓",
                    "direction": "bear", "price": h,
                    "detail": f"向下跳空缺口 -{gap_pct:.2f}% ({pl:.2f}→{h:.2f})"
                })

        # 2) 錘子線 (Hammer): 下影線 >= 2*實體, 上影線 <= 0.35*實體(或佔全幅<=15%), 且前3日為回檔
        eff_body = max(body, full_range * 0.05)
        if (
            lower_shadow >= 2.0 * eff_body
            and upper_shadow <= max(0.35 * eff_body, full_range * 0.15)
            and full_range / max(c, 1e-6) >= 0.015
        ):
            if i >= 3 and float(records[i - 3]["close"]) >= c * 1.005:
                markers.append({
                    "index": i, "date": dt, "code": "HAMMER", "label": "錘子",
                    "direction": "bull", "price": l,
                    "detail": f"錘子線 (下影線 {lower_shadow:.2f}, 實體 {body:.2f})"
                })

        # 3) 晨星 (Morning Star) & 4) 夜星 (Evening Star)
        if i >= 2:
            r0, r1, r2 = records[i - 2], records[i - 1], records[i]
            o0, c0 = float(r0["open"]), float(r0["close"])
            o1, c1 = float(r1["open"]), float(r1["close"])
            o2, c2 = float(r2["open"]), float(r2["close"])
            b0 = abs(c0 - o0)
            b1 = abs(c1 - o1)
            b2 = abs(c2 - o2)
            mid0 = (o0 + c0) / 2.0

            # 晨星: 第1根中長黑(>2%) + 第2根小實體(<第1根40%) + 第3根紅K收過第1根中點
            if (
                c0 < o0 and (b0 / max(o0, 1e-6)) >= 0.02
                and b1 <= b0 * 0.45 and max(o1, c1) <= max(o0, c0)
                and c2 > o2 and c2 >= mid0 and b2 >= b0 * 0.45
            ):
                markers.append({
                    "index": i, "date": dt, "code": "MORNING_STAR", "label": "晨星",
                    "direction": "bull", "price": l,
                    "detail": f"晨星反轉 ({r0['date']}~{dt})"
                })

            # 夜星: 第1根中長紅(>2%) + 第2根小實體(<第1根45%) + 第3根黑K跌破第1根中點
            if (
                c0 > o0 and (b0 / max(o0, 1e-6)) >= 0.02
                and b1 <= b0 * 0.45 and min(o1, c1) >= min(o0, c0)
                and c2 < o2 and c2 <= mid0 and b2 >= b0 * 0.45
            ):
                markers.append({
                    "index": i, "date": dt, "code": "EVENING_STAR", "label": "夜星",
                    "direction": "bear", "price": h,
                    "detail": f"夜星反轉 ({r0['date']}~{dt})"
                })

    # 5) 三角收斂 (Symmetrical Triangle): 檢查最近 35 根 K 棒內的局部極值
    win = min(35, n)
    if win >= 18:
        start_idx = n - win
        sub = records[start_idx:]
        piv_h_x, piv_h_y = [], []
        piv_l_x, piv_l_y = [], []
        for j in range(2, len(sub) - 2):
            hj = float(sub[j]["high"])
            lj = float(sub[j]["low"])
            if hj >= max(float(sub[j - 2]["high"]), float(sub[j - 1]["high"]), float(sub[j + 1]["high"]), float(sub[j + 2]["high"])):
                piv_h_x.append(float(j))
                piv_h_y.append(hj)
            if lj <= min(float(sub[j - 2]["low"]), float(sub[j - 1]["low"]), float(sub[j + 1]["low"]), float(sub[j + 2]["low"])):
                piv_l_x.append(float(j))
                piv_l_y.append(lj)

        if len(piv_h_x) >= 2 and len(piv_l_x) >= 2:
            sh, ih = _linreg_slope_intercept(piv_h_x, piv_h_y)
            sl, il = _linreg_slope_intercept(piv_l_x, piv_l_y)
            y_hi_start = ih
            y_hi_end = sh * (len(sub) - 1) + ih
            y_lo_start = il
            y_lo_end = sl * (len(sub) - 1) + il
            spread_start = y_hi_start - y_lo_start
            spread_end = y_hi_end - y_lo_end
            if sh < 0 and sl > 0 and spread_start > 0 and 0 < spread_end <= spread_start * 0.65:
                channels.append({
                    "type": "TRIANGLE",
                    "label": "三角收斂",
                    "direction": "neutral",
                    "start_idx": start_idx,
                    "end_idx": n - 1,
                    "upper": (round(y_hi_start, 2), round(y_hi_end, 2)),
                    "lower": (round(y_lo_start, 2), round(y_lo_end, 2)),
                    "detail": f"三角收斂 ({records[start_idx]['date']}~{records[-1]['date']}, 振幅收斂至 {spread_end/spread_start*100:.0f}%)"
                })

    # 6) 多頭／空頭旗形 (Bull/Bear Flag): 近 25 根內前段急漲/急跌(旗桿>=8%)＋後段 5~14 根溫和反向通道
    if n >= 20:
        for flag_len in (8, 12):
            pole_len = 7
            if n < flag_len + pole_len:
                continue
            pole_start = n - flag_len - pole_len
            pole_end = n - flag_len
            p0 = float(records[pole_start]["close"])
            p1 = float(records[pole_end]["close"])
            if p0 <= 0:
                continue
            pole_ret = (p1 - p0) / p0
            flag_sub = records[pole_end:]
            xs = [float(k) for k in range(len(flag_sub))]
            ys_hi = [float(r["high"]) for r in flag_sub]
            ys_lo = [float(r["low"]) for r in flag_sub]
            ys_cl = [float(r["close"]) for r in flag_sub]
            slope_c, _ = _linreg_slope_intercept(xs, ys_cl)
            slope_h, int_h = _linreg_slope_intercept(xs, ys_hi)
            slope_l, int_l = _linreg_slope_intercept(xs, ys_lo)
            flag_ret = (ys_cl[-1] - ys_cl[0]) / max(ys_cl[0], 1e-6)

            # 多頭旗形: 旗桿急漲 >= +8%, 旗面溫和微跌 (-8% ~ -0.5%) 且未跌破旗桿一半
            if pole_ret >= 0.08 and -0.08 <= flag_ret <= -0.005 and slope_c < 0 and min(ys_lo) > (p0 + p1) / 2.0:
                channels.append({
                    "type": "BULL_FLAG",
                    "label": "多頭旗形",
                    "direction": "bull",
                    "start_idx": pole_end,
                    "end_idx": n - 1,
                    "upper": (round(int_h, 2), round(slope_h * (len(flag_sub) - 1) + int_h, 2)),
                    "lower": (round(int_l, 2), round(slope_l * (len(flag_sub) - 1) + int_l, 2)),
                    "detail": f"多頭旗形 (旗桿 +{pole_ret*100:.1f}%, 旗面整理 {flag_ret*100:.1f}%)"
                })
                break

            # 空頭旗形: 旗桿急跌 <= -8%, 旗面溫和反彈 (+0.5% ~ +8%) 且未突破旗桿一半
            if pole_ret <= -0.08 and 0.005 <= flag_ret <= 0.08 and slope_c > 0 and max(ys_hi) < (p0 + p1) / 2.0:
                channels.append({
                    "type": "BEAR_FLAG",
                    "label": "空頭旗形",
                    "direction": "bear",
                    "start_idx": pole_end,
                    "end_idx": n - 1,
                    "upper": (round(int_h, 2), round(slope_h * (len(flag_sub) - 1) + int_h, 2)),
                    "lower": (round(int_l, 2), round(slope_l * (len(flag_sub) - 1) + int_l, 2)),
                    "detail": f"空頭旗形 (旗桿 {pole_ret*100:.1f}%, 旗面反彈 +{flag_ret*100:.1f}%)"
                })
                break

    return {"markers": markers, "channels": channels}


# =====================================================================
# 3. 六維量化評分與雙股對比引擎
# =====================================================================

def compute_six_dim_score(
    ind_records: List[Dict[str, Any]],
    chips_data: Optional[Dict[str, Any]] = None,
    fundamental_row: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    透明可驗證的六維評分系統 (每維 0~100 分):
    1. 趨勢 (Trend): 收盤相對 MA5/MA20/MA60 排列
    2. 動能 (Momentum): KD(9,3,3) 與 RSI(14) 強弱
    3. 法人 (Institutional): 近 10 日三大法人買超天數與淨買超
    4. 籌碼 (Chips): 融資穩定度與量價配合
    5. 基本面 (Fundamental): PE / 殖利率 / 營收 YoY（若無快取資料則誠實標註中性 50）
    6. 波動 (Volatility): 20 日年化波動率（適中偏穩得分較高）
    """
    if not ind_records:
        return {"total": 0, "grade": "N/A", "light": "灰燈", "dims": {}, "notes": []}

    last = ind_records[-1]
    prev = ind_records[-2] if len(ind_records) >= 2 else last
    c = float(last["close"])
    ma5, ma20, ma60 = last.get("ma5"), last.get("ma20"), last.get("ma60")
    k9, d9, rsi14 = last.get("k9"), last.get("d9"), last.get("rsi14")
    vol_ann = last.get("vol_20d_ann")

    # 1) 趨勢 (0-100)
    trend = 50.0
    if ma5 is not None:
        trend += 12.0 if c >= ma5 else -10.0
    if ma20 is not None:
        trend += 16.0 if c >= ma20 else -14.0
    if ma60 is not None:
        trend += 14.0 if c >= ma60 else -12.0
    if ma5 and ma20 and ma60 and ma5 > ma20 > ma60:
        trend += 8.0
    trend = max(5.0, min(100.0, trend))

    # 2) 動能 (0-100)
    momentum = 50.0
    if k9 is not None and d9 is not None:
        momentum += 15.0 if k9 > d9 else -10.0
        if 40 <= k9 <= 80:
            momentum += 12.0
        elif k9 > 85:
            momentum -= 5.0
    if rsi14 is not None:
        if 50 <= rsi14 <= 75:
            momentum += 15.0
        elif rsi14 < 35:
            momentum -= 12.0
    if len(ind_records) >= 20:
        ret20 = (c - float(ind_records[-20]["close"])) / max(float(ind_records[-20]["close"]), 1e-6) * 100.0
        momentum += max(-15.0, min(15.0, ret20 * 0.8))
    momentum = max(5.0, min(100.0, momentum))

    # 3) 法人 (0-100)
    inst_score = 50.0
    inst_note = "無法人資料(中性)"
    inst_rows = (chips_data or {}).get("institutional", [])
    if inst_rows:
        recent10 = inst_rows[-10:]
        buy_days = sum(1 for r in recent10 if float(r.get("total", 0)) > 0)
        net_sum = sum(float(r.get("total", 0)) for r in recent10)
        inst_score = 25.0 + (buy_days / len(recent10)) * 55.0 + (15.0 if net_sum > 0 else -10.0)
        inst_score = max(5.0, min(100.0, inst_score))
        inst_note = f"近{len(recent10)}日買超{buy_days}天, 淨額{net_sum:+.0f}張"

    # 4) 籌碼 (0-100)
    chips_score = 55.0
    margin_rows = (chips_data or {}).get("margin", [])
    if margin_rows:
        recent5_m = sum(int(r.get("margin_change", 0)) for r in margin_rows[-5:])
        # 價漲資減加分，價跌資增扣分
        price_up = c >= float(prev["close"])
        if price_up and recent5_m <= 0:
            chips_score += 20.0
        elif (not price_up) and recent5_m > 0:
            chips_score -= 18.0
        elif price_up:
            chips_score += 8.0
    chips_score = max(5.0, min(100.0, chips_score))

    # 5) 基本面 (0-100)
    fund_score = 50.0
    fund_note = "未載入基本面快取(中性)"
    if fundamental_row:
        pe = fundamental_row.get("pe")
        dy = fundamental_row.get("dividend_yield")
        yoy = fundamental_row.get("revenue_yoy")
        parts = []
        if isinstance(pe, (int, float)) and pe > 0:
            if pe <= 15:
                fund_score += 18.0
            elif pe <= 25:
                fund_score += 8.0
            elif pe > 45:
                fund_score -= 12.0
            parts.append(f"PE {pe:.1f}")
        if isinstance(dy, (int, float)) and dy > 0:
            fund_score += min(18.0, dy * 3.0)
            parts.append(f"殖利率 {dy:.1f}%")
        if isinstance(yoy, (int, float)):
            fund_score += max(-15.0, min(18.0, yoy * 0.5))
            parts.append(f"YoY {yoy:+.1f}%")
        if parts:
            fund_note = ", ".join(parts)
    fund_score = max(5.0, min(100.0, fund_score))

    # 6) 波動穩定度 (0-100)
    vol_score = 60.0
    if vol_ann is not None:
        # 20%~35% 適中，>65% 波動偏大扣分
        if vol_ann <= 25:
            vol_score = 82.0
        elif vol_ann <= 40:
            vol_score = 68.0
        elif vol_ann <= 60:
            vol_score = 50.0
        else:
            vol_score = max(15.0, 50.0 - (vol_ann - 60.0) * 0.7)

    dims = {
        "趨勢": round(trend, 1),
        "動能": round(momentum, 1),
        "法人": round(inst_score, 1),
        "籌碼": round(chips_score, 1),
        "基本面": round(fund_score, 1),
        "波動": round(vol_score, 1),
    }
    total = round(
        dims["趨勢"] * 0.22 + dims["動能"] * 0.20 + dims["法人"] * 0.18
        + dims["籌碼"] * 0.14 + dims["基本面"] * 0.14 + dims["波動"] * 0.12
    )
    if total >= 78:
        grade, light = "A 級", "綠燈"
    elif total >= 62:
        grade, light = "B 級", "綠燈"
    elif total >= 46:
        grade, light = "C 級", "黃燈"
    else:
        grade, light = "D 級", "紅燈"

    return {
        "total": total,
        "grade": grade,
        "light": light,
        "dims": dims,
        "notes": [inst_note, fund_note],
    }


def compare_two_stocks(
    sym_a: str,
    sym_b: str,
    days: int = 120,
    finmind_token: str = "",
    market_lookup: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """雙股對比：對齊共同交易日，計算基準 100 歸一化走勢、六維雷達與指標對照"""
    data_a = MarketDataProvider.fetch_daily_ohlcv(sym_a, days=max(days + 80, 260), finmind_token=finmind_token)
    data_b = MarketDataProvider.fetch_daily_ohlcv(sym_b, days=max(days + 80, 260), finmind_token=finmind_token)
    ind_a = compute_technical_indicators(data_a["records"])
    ind_b = compute_technical_indicators(data_b["records"])
    chips_a = MarketDataProvider.fetch_chips_data(sym_a, days=90, finmind_token=finmind_token)
    chips_b = MarketDataProvider.fetch_chips_data(sym_b, days=90, finmind_token=finmind_token)

    code_a = data_a["symbol"]
    code_b = data_b["symbol"]
    fund_a = (market_lookup or {}).get(code_a)
    fund_b = (market_lookup or {}).get(code_b)

    score_a = compute_six_dim_score(ind_a, chips_a, fund_a)
    score_b = compute_six_dim_score(ind_b, chips_b, fund_b)

    # 基準 100 歸一化走勢（取近 days 個共同交易日）
    map_a = {r["date"]: r for r in ind_a}
    map_b = {r["date"]: r for r in ind_b}
    common_dates = sorted(set(map_a.keys()) & set(map_b.keys()))[-days:]
    norm_series = []
    if common_dates:
        base_a = float(map_a[common_dates[0]]["close"]) or 1.0
        base_b = float(map_b[common_dates[0]]["close"]) or 1.0
        for dt in common_dates:
            norm_series.append({
                "date": dt,
                "a": round(float(map_a[dt]["close"]) / base_a * 100.0, 2),
                "b": round(float(map_b[dt]["close"]) / base_b * 100.0, 2),
            })

    def _summary(ind_list, score_obj, data_obj):
        if not ind_list:
            return {"symbol": data_obj["symbol"], "name": data_obj["name"], "close": 0, "chg_pct": 0, "score": score_obj}
        last = ind_list[-1]
        prev = ind_list[-2] if len(ind_list) >= 2 else last
        chg = float(last["close"]) - float(prev["close"])
        chg_pct = (chg / float(prev["close"]) * 100.0) if float(prev["close"]) > 0 else 0.0
        return {
            "symbol": data_obj["symbol"],
            "name": data_obj["name"],
            "source": data_obj["source"],
            "date": last["date"],
            "close": last["close"],
            "chg": round(chg, 2),
            "chg_pct": round(chg_pct, 2),
            "volume": last["volume"],
            "k9": last.get("k9"),
            "d9": last.get("d9"),
            "rsi14": last.get("rsi14"),
            "vol_20d_ann": last.get("vol_20d_ann"),
            "score": score_obj,
        }

    return {
        "a": _summary(ind_a, score_a, data_a),
        "b": _summary(ind_b, score_b, data_b),
        "records_a": ind_a,
        "records_b": ind_b,
        "norm_series": norm_series,
    }


# =====================================================================
# 4. 技術面條件選股引擎 (KD 黃金交叉 / 站上均線 / 多頭型態)
# =====================================================================

SCREENER_RULES = {
    "kd_golden_cross": "KD 黃金交叉 (K 向上突破 D)",
    "kd_low_golden_cross": "低檔 KD 黃金交叉 (K < 45 且金叉)",
    "break_ma20": "突破 20 日均線 (站上月線)",
    "bull_pattern_5d": "近 5 日觸發多頭 K 線型態",
    "kd_death_cross": "KD 死亡交叉 (空頭警示)",
    "all_summary": "全部掃描總覽 (不篩除)",
}


def screen_stocks_by_condition(
    symbols: List[str],
    rule_id: str = "kd_golden_cross",
    finmind_token: str = "",
    progress_callback=None,
) -> List[Dict[str, Any]]:
    """對指定股票池逐檔計算真實技術指標並篩選符合條件標的"""
    results: List[Dict[str, Any]] = []
    uniq_codes = []
    seen = set()
    for s in symbols:
        c = normalize_tw_code(s)
        if c and c not in seen:
            seen.add(c)
            uniq_codes.append(c)

    total = len(uniq_codes)
    for idx, code in enumerate(uniq_codes, 1):
        if progress_callback:
            try:
                progress_callback(idx, total, code)
            except Exception:
                pass
        data = MarketDataProvider.fetch_daily_ohlcv(code, days=140, finmind_token=finmind_token)
        recs = data.get("records", [])
        if len(recs) < 25:
            continue
        ind = compute_technical_indicators(recs)
        pats = detect_kline_patterns(ind)
        last = ind[-1]
        prev = ind[-2]

        c_now = float(last["close"])
        c_prev = float(prev["close"])
        chg_pct = (c_now - c_prev) / max(c_prev, 1e-6) * 100.0
        k_now, d_now = last.get("k9"), last.get("d9")
        k_prev, d_prev = prev.get("k9"), prev.get("d9")
        ma20_now, ma20_prev = last.get("ma20"), prev.get("ma20")

        recent_bull_pats = [
            m["label"] for m in pats["markers"]
            if m["direction"] == "bull" and m["index"] >= len(ind) - 5
        ] + [
            ch["label"] for ch in pats["channels"]
            if ch["direction"] in ("bull", "neutral")
        ]

        matched = False
        reason_parts = []
        if k_now is not None and d_now is not None and k_prev is not None and d_prev is not None:
            is_gc = (k_prev <= d_prev) and (k_now > d_now)
            is_dc = (k_prev >= d_prev) and (k_now < d_now)
            if rule_id == "kd_golden_cross" and is_gc:
                matched = True
                reason_parts.append(f"KD金叉 ({k_prev:.1f}/{d_prev:.1f}→{k_now:.1f}/{d_now:.1f})")
            elif rule_id == "kd_low_golden_cross" and is_gc and k_now < 45.0:
                matched = True
                reason_parts.append(f"低檔KD金叉 (K={k_now:.1f})")
            elif rule_id == "kd_death_cross" and is_dc:
                matched = True
                reason_parts.append(f"KD死叉 ({k_now:.1f}/{d_now:.1f})")

        if rule_id == "break_ma20" and ma20_now and ma20_prev:
            if c_prev < ma20_prev and c_now >= ma20_now:
                matched = True
                reason_parts.append(f"站上MA20 ({ma20_now:.2f})")

        if rule_id == "bull_pattern_5d" and recent_bull_pats:
            matched = True
            reason_parts.append("型態:" + ",".join(dict.fromkeys(recent_bull_pats)))

        if rule_id == "all_summary":
            matched = True
            if k_now is not None and d_now is not None:
                reason_parts.append("KD多" if k_now > d_now else "KD空")
            if recent_bull_pats:
                reason_parts.append(",".join(dict.fromkeys(recent_bull_pats)))

        if matched:
            results.append({
                "symbol": code,
                "name": data["name"],
                "date": last["date"],
                "close": c_now,
                "chg_pct": round(chg_pct, 2),
                "volume": last["volume"],
                "k9": k_now,
                "d9": d_now,
                "rsi14": last.get("rsi14"),
                "ma20": ma20_now,
                "patterns": ", ".join(dict.fromkeys(recent_bull_pats)) if recent_bull_pats else "-",
                "reason": " | ".join(reason_parts) if reason_parts else "-",
            })

    results.sort(key=lambda x: x["chg_pct"], reverse=True)
    return results


# =====================================================================
# 5. 策略回測引擎 (防未來函數 + 台股真實手續費與證交稅)
# =====================================================================

BACKTEST_STRATEGIES = {
    "kd_cross": "KD 黃金交叉買進 / 死亡交叉賣出",
    "ma_cross": "MA5 上穿 MA20 買進 / 跌破賣出",
    "rsi_rebound": "RSI(14) < 30 買進 / > 70 賣出",
    "pattern_breakout": "多頭 K 線型態買進 ＋ 停損停利出場",
}


def run_strategy_backtest(
    records: List[Dict[str, Any]],
    symbol: str,
    strategy_id: str = "kd_cross",
    initial_capital: float = 1_000_000.0,
    fee_discount: float = 0.6,
    stop_loss_pct: float = 8.0,
    take_profit_pct: float = 20.0,
) -> Dict[str, Any]:
    """
    嚴格防未來函數之台股逐日策略回測引擎：
    - 第 t 日收盤判定訊號 -> 第 t+1 日「開盤價」撮合成交（杜絕未來函數）
    - 買進手續費 = max(20, 金額 * 0.001425 * fee_discount)
    - 賣出手續費 = max(20, 金額 * 0.001425 * fee_discount)
    - 賣出證交稅 = 金額 * (0.001 if ETF else 0.003)
    - 單位：整張 (1000 股) 為基準；若資金不足一張則自動改零股模擬並於備註標示
    """
    ind = compute_technical_indicators(records)
    if len(ind) < 25:
        return {"error": "歷史 K 線資料不足 25 日，無法執行回測"}

    pats = detect_kline_patterns(ind)
    bull_marker_idxs = {m["index"] for m in pats["markers"] if m["direction"] == "bull"}

    tax_rate = 0.001 if is_etf_code(symbol) else 0.003
    base_fee_rate = 0.001425 * float(fee_discount)

    cash = float(initial_capital)
    shares = 0
    entry_price = 0.0
    entry_date = ""
    entry_cost_total = 0.0
    total_fees_taxes = 0.0
    pending_action = None  # "BUY" | "SELL" | None
    pending_reason = ""

    trades: List[Dict[str, Any]] = []
    equity_curve: List[Dict[str, Any]] = []

    first_close = float(ind[20]["close"])

    for i in range(20, len(ind)):
        r = ind[i]
        prev = ind[i - 1]
        dt = r["date"]
        o_p = float(r["open"])
        c_p = float(r["close"])

        # 1) 執行前一日收盤產生的掛單（次日開盤成交 -> 防未來函數）
        if pending_action == "BUY" and shares == 0 and o_p > 0:
            # 預留手續費空間
            max_lots = int((cash * 0.995) // (o_p * 1000.0))
            buy_shares = max_lots * 1000 if max_lots >= 1 else int((cash * 0.995) // o_p)
            if buy_shares > 0:
                gross = buy_shares * o_p
                fee = max(20.0, round(gross * base_fee_rate, 2))
                if gross + fee <= cash:
                    cash -= (gross + fee)
                    shares = buy_shares
                    entry_price = o_p
                    entry_date = dt
                    entry_cost_total = gross + fee
                    total_fees_taxes += fee
        elif pending_action == "SELL" and shares > 0 and o_p > 0:
            gross = shares * o_p
            fee = max(20.0, round(gross * base_fee_rate, 2))
            tax = round(gross * tax_rate, 2)
            net_proceeds = gross - fee - tax
            pnl = net_proceeds - entry_cost_total
            pnl_pct = (pnl / entry_cost_total * 100.0) if entry_cost_total > 0 else 0.0
            cash += net_proceeds
            total_fees_taxes += (fee + tax)
            trades.append({
                "entry_date": entry_date,
                "exit_date": dt,
                "shares": shares,
                "entry_price": round(entry_price, 2),
                "exit_price": round(o_p, 2),
                "fee_tax": round(fee + tax + (entry_cost_total - shares * entry_price), 2),
                "pnl": round(pnl, 2),
                "pnl_pct": round(pnl_pct, 2),
                "reason": pending_reason,
            })
            shares = 0
            entry_price = 0.0
            entry_cost_total = 0.0

        pending_action = None
        pending_reason = ""

        # 2) 記錄當日收盤淨值
        equity = cash + shares * c_p
        bh_equity = initial_capital * (c_p / first_close) if first_close > 0 else initial_capital
        equity_curve.append({
            "date": dt,
            "equity": round(equity, 2),
            "bh_equity": round(bh_equity, 2),
        })

        # 3) 於當日收盤產生明日開盤訊號
        if i == len(ind) - 1:
            continue

        if shares > 0 and entry_price > 0:
            unrealized_pct = (c_p - entry_price) / entry_price * 100.0
            if stop_loss_pct > 0 and unrealized_pct <= -abs(stop_loss_pct):
                pending_action = "SELL"
                pending_reason = f"觸及停損 ({unrealized_pct:.1f}%)"
                continue
            if take_profit_pct > 0 and unrealized_pct >= abs(take_profit_pct):
                pending_action = "SELL"
                pending_reason = f"觸及停利 (+{unrealized_pct:.1f}%)"
                continue

        k_now, d_now = r.get("k9"), r.get("d9")
        k_prev, d_prev = prev.get("k9"), prev.get("d9")
        ma5_now, ma20_now = r.get("ma5"), r.get("ma20")
        ma5_prev, ma20_prev = prev.get("ma5"), prev.get("ma20")
        rsi_now = r.get("rsi14")

        if strategy_id == "kd_cross" and None not in (k_now, d_now, k_prev, d_prev):
            if shares == 0 and k_prev <= d_prev and k_now > d_now:
                pending_action, pending_reason = "BUY", "KD金叉"
            elif shares > 0 and k_prev >= d_prev and k_now < d_now:
                pending_action, pending_reason = "SELL", "KD死叉"
        elif strategy_id == "ma_cross" and None not in (ma5_now, ma20_now, ma5_prev, ma20_prev):
            if shares == 0 and ma5_prev <= ma20_prev and ma5_now > ma20_now:
                pending_action, pending_reason = "BUY", "MA5上穿MA20"
            elif shares > 0 and ma5_prev >= ma20_prev and ma5_now < ma20_now:
                pending_action, pending_reason = "SELL", "MA5跌破MA20"
        elif strategy_id == "rsi_rebound" and rsi_now is not None:
            if shares == 0 and rsi_now < 30.0:
                pending_action, pending_reason = "BUY", f"RSI超賣({rsi_now:.1f})"
            elif shares > 0 and rsi_now > 70.0:
                pending_action, pending_reason = "SELL", f"RSI超買({rsi_now:.1f})"
        elif strategy_id == "pattern_breakout":
            if shares == 0 and i in bull_marker_idxs:
                pending_action, pending_reason = "BUY", "多頭K線型態"

    # 績效指標計算
    final_equity = equity_curve[-1]["equity"] if equity_curve else initial_capital
    bh_final = equity_curve[-1]["bh_equity"] if equity_curve else initial_capital
    total_ret_pct = (final_equity - initial_capital) / initial_capital * 100.0
    bh_ret_pct = (bh_final - initial_capital) / initial_capital * 100.0

    # Max Drawdown
    peak = initial_capital
    max_dd = 0.0
    for pt in equity_curve:
        eq = pt["equity"]
        if eq > peak:
            peak = eq
        dd = (peak - eq) / peak * 100.0 if peak > 0 else 0.0
        if dd > max_dd:
            max_dd = dd

    # Win rate & Profit factor
    wins = [t for t in trades if t["pnl"] > 0]
    losses = [t for t in trades if t["pnl"] <= 0]
    win_rate = (len(wins) / len(trades) * 100.0) if trades else 0.0
    gross_profit = sum(t["pnl"] for t in wins)
    gross_loss = abs(sum(t["pnl"] for t in losses))
    profit_factor = round(gross_profit / gross_loss, 2) if gross_loss > 0 else (99.0 if gross_profit > 0 else 0.0)

    return {
        "symbol": normalize_tw_code(symbol),
        "strategy_id": strategy_id,
        "strategy_name": BACKTEST_STRATEGIES.get(strategy_id, strategy_id),
        "initial_capital": initial_capital,
        "final_equity": round(final_equity, 2),
        "total_return_pct": round(total_ret_pct, 2),
        "bh_return_pct": round(bh_ret_pct, 2),
        "max_drawdown_pct": round(max_dd, 2),
        "trade_count": len(trades),
        "win_rate_pct": round(win_rate, 2),
        "profit_factor": profit_factor,
        "total_fees_taxes": round(total_fees_taxes, 2),
        "tax_rate_pct": round(tax_rate * 100.0, 2),
        "holding_open_position": shares > 0,
        "trades": trades,
        "equity_curve": equity_curve,
    }


# =====================================================================
# 6. 個股新聞抓取與情緒分析引擎 (Google News RSS + 財經詞典 + 可選 LLM)
# =====================================================================

def score_news_headline(title: str) -> Dict[str, Any]:
    """以透明可驗證之財經詞典計算單則標題情緒分數 (-100 ~ +100)"""
    pos_hits = [w for w in POSITIVE_NEWS_WORDS if w in title]
    neg_hits = [w for w in NEGATIVE_NEWS_WORDS if w in title]
    raw = (len(pos_hits) - len(neg_hits)) * 25
    score = max(-100, min(100, raw))
    if score > 0:
        label = "偏多"
    elif score < 0:
        label = "偏空"
    else:
        label = "中立"
    return {
        "score": score,
        "label": label,
        "pos_hits": pos_hits,
        "neg_hits": neg_hits,
    }


def fetch_news_sentiment(symbol: str, limit: int = 12) -> Dict[str, Any]:
    """抓取 Google News RSS 真實台股新聞並執行情緒評分"""
    code = normalize_tw_code(symbol)
    name = resolve_stock_name(code)
    query = f"{code} {name} 台股" if name != code else f"{code} 台股"
    url = f"https://news.google.com/rss/search?q={urllib.parse.quote(query)}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant"

    items: List[Dict[str, Any]] = []
    source_status = "Google News RSS"
    try:
        resp = requests.get(url, headers=MarketDataProvider.HEADERS, timeout=12)
        if resp.status_code == 200:
            root = ET.fromstring(resp.content)
            for item in root.findall(".//item")[:limit]:
                title = (item.findtext("title") or "").strip()
                pub_date = (item.findtext("pubDate") or "").strip()
                link = (item.findtext("link") or "").strip()
                src_el = item.find("source")
                publisher = (src_el.text or "").strip() if src_el is not None else ""
                sent = score_news_headline(title)
                items.append({
                    "title": title,
                    "publisher": publisher,
                    "pub_date": pub_date,
                    "link": link,
                    "score": sent["score"],
                    "label": sent["label"],
                    "hits": sent["pos_hits"] + sent["neg_hits"],
                })
        else:
            source_status = f"HTTP {resp.status_code}"
    except Exception as e:
        source_status = f"抓取失敗: {e}"

    if items:
        avg_score = round(sum(x["score"] for x in items) / len(items), 1)
        pos_cnt = sum(1 for x in items if x["label"] == "偏多")
        neg_cnt = sum(1 for x in items if x["label"] == "偏空")
        neu_cnt = len(items) - pos_cnt - neg_cnt
    else:
        avg_score, pos_cnt, neg_cnt, neu_cnt = 0.0, 0, 0, 0

    overall = "偏多" if avg_score >= 10 else ("偏空" if avg_score <= -10 else "中性")
    return {
        "symbol": code,
        "name": name,
        "source": source_status,
        "overall_label": overall,
        "avg_score": avg_score,
        "pos_count": pos_cnt,
        "neg_count": neg_cnt,
        "neu_count": neu_cnt,
        "items": items,
    }


# =====================================================================
# 7. CSV 與單檔離線 HTML 報告匯出
# =====================================================================

def export_records_to_csv(ind_records: List[Dict[str, Any]], filepath: str) -> str:
    """匯出完整日 K 與計算後指標至 CSV 供人工覆核"""
    cols = ["date", "open", "high", "low", "close", "volume", "ma5", "ma20", "ma60", "k9", "d9", "rsi14", "macd_dif", "macd_dea", "vol_20d_ann"]
    with open(filepath, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        writer.writeheader()
        for r in ind_records:
            writer.writerow(r)
    return filepath


def export_offline_html_report(
    symbol: str,
    name: str,
    ind_records: List[Dict[str, Any]],
    patterns: Dict[str, Any],
    score_obj: Dict[str, Any],
    news_obj: Optional[Dict[str, Any]],
    filepath: str,
) -> str:
    """產出單檔離線分析報告 HTML（可瀏覽器開啟並列印成 PDF）"""
    last = ind_records[-1] if ind_records else {}
    dims = score_obj.get("dims", {})
    dim_rows = "".join(
        f"<tr><td>{html_lib.escape(str(k))}</td><td><b>{v}</b> / 100</td></tr>"
        for k, v in dims.items()
    )
    pat_rows = "".join(
        f"<tr><td>{html_lib.escape(str(m['date']))}</td><td>{html_lib.escape(str(m['label']))}</td><td>{html_lib.escape(str(m['detail']))}</td></tr>"
        for m in (patterns.get("markers", [])[-15:])
    )
    ch_rows = "".join(
        f"<tr><td>幾何型態</td><td>{html_lib.escape(str(ch['label']))}</td><td>{html_lib.escape(str(ch['detail']))}</td></tr>"
        for ch in patterns.get("channels", [])
    )
    news_rows = ""
    if news_obj and news_obj.get("items"):
        news_rows = "".join(
            f"<tr><td>{html_lib.escape(it['label'])} ({it['score']:+d})</td><td>{html_lib.escape(it['title'])}</td><td>{html_lib.escape(it['publisher'])}</td></tr>"
            for it in news_obj["items"][:10]
        )

    doc = f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8" />
<title>{html_lib.escape(symbol)} {html_lib.escape(name)} - 台股量化戰情離線報告</title>
<style>
  body {{ font-family: 'Microsoft JhengHei', sans-serif; background:#121420; color:#e5e7eb; padding:24px; max-width:980px; margin:auto; }}
  h1,h2 {{ color:#38bdf8; }}
  .card {{ background:#1b1e2e; border:1px solid #2d324a; border-radius:10px; padding:16px; margin-bottom:16px; }}
  table {{ width:100%; border-collapse:collapse; margin-top:8px; }}
  th,td {{ border:1px solid #2d324a; padding:8px 10px; text-align:left; font-size:14px; }}
  th {{ background:#23273d; color:#93c5fd; }}
  .kpi {{ display:flex; gap:14px; flex-wrap:wrap; }}
  .kpi div {{ background:#23273d; padding:10px 14px; border-radius:8px; min-width:130px; }}
  @media print {{ body {{ background:#fff; color:#111; }} .card {{ border:1px solid #ccc; background:#fff; }} th {{ background:#eee; color:#111; }} }}
</style>
</head>
<body>
  <h1>{html_lib.escape(symbol)} {html_lib.escape(name)} — 台股量化戰情離線報告</h1>
  <p>產出時間：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} ｜ 歷史筆數：{len(ind_records)} 交易日</p>
  <div class="card">
    <h2>1. 最新行情與綜合評分</h2>
    <div class="kpi">
      <div>最新日期<br><b>{html_lib.escape(str(last.get('date','-')))}</b></div>
      <div>收盤價<br><b>{last.get('close','-')}</b></div>
      <div>成交量(張)<br><b>{last.get('volume','-')}</b></div>
      <div>K9 / D9<br><b>{last.get('k9','-')} / {last.get('d9','-')}</b></div>
      <div>綜合評分<br><b>{score_obj.get('total','-')} ({score_obj.get('grade','-')} · {score_obj.get('light','-')})</b></div>
    </div>
  </div>
  <div class="card">
    <h2>2. 六維量化評分明細</h2>
    <table><tr><th>維度</th><th>分數</th></tr>{dim_rows}</table>
  </div>
  <div class="card">
    <h2>3. 近期 K 線型態偵測紀錄</h2>
    <table><tr><th>日期/類型</th><th>型態</th><th>說明</th></tr>{ch_rows}{pat_rows or '<tr><td colspan="3">近期無觸發型態</td></tr>'}</table>
  </div>
  <div class="card">
    <h2>4. 新聞情緒分析 ({html_lib.escape((news_obj or {}).get('overall_label','未載入'))})</h2>
    <table><tr><th>情緒</th><th>新聞標題</th><th>來源</th></tr>{news_rows or '<tr><td colspan="3">無新聞資料</td></tr>'}</table>
  </div>
</body>
</html>"""
    with open(filepath, "w", encoding="utf-8") as f:
        f.write(doc)
    return filepath
