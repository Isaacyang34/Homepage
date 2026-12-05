# -*- coding: utf-8 -*-
"""
stock_detector.py - 高效能智慧股票與 ETF 代碼/名稱辨識模組
具備：
1. 本地超高速記憶體快取 (0ms 瞬時響應)
2. 常見熱門上市櫃股票與 ETF 權威資料庫 (零網路延遲)
3. 台灣證交所 (TWSE) 與櫃買中心 (TPEX) MIS 即時官方校驗
4. 嚴格標的真實性檢驗，杜絕幽靈不存在代碼 (如 0076, 00673)
"""

import os
import sys
import json
import re
import requests
from typing import Dict, Any, Optional

TWSE_MIS_DETECT_URL = "https://mis.twse.com.tw/stock/api/getStockInfo.jsp"
YAHOO_CHART_BASE = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"

# 本地執行期高頻記憶體快取 (代碼 -> 辨識結果，0ms 瞬時回傳)
_DETECT_CACHE: Dict[str, Dict[str, Any]] = {}

# 全市場台股 (上市 TWSE / 上櫃 TPEX) 權威繁體中文名稱字典 (symbol -> {name, market, is_etf})
TAIWAN_STOCKS_DICT: Dict[str, Dict[str, Any]] = {}

# 全市場標的名稱反向字典 (中文名稱 -> 代碼，支援打字即時搜尋)
NAME_TO_SYMBOL_MAP: Dict[str, str] = {}

def is_english_corporate_name(name: str) -> bool:
    """
    精確檢測字串是否為外網 API (如 Yahoo Finance) 回傳的純英文公司名稱
    (例如 'DA-LI CONSTRUCTION CO. LTD.', 'IN-WIN DEVELOPMENT INC')
    """
    if not name:
        return False
    clean = str(name).strip()
    if not clean:
        return False
    # 只要包含任何中文字元，就視為已有中文
    if any('\u4e00' <= char <= '\u9fff' for char in clean):
        return False
    
    # 全由 ASCII 字元組成
    if clean.isascii():
        upper = clean.upper()
        corp_keywords = [
            "CO.", "LTD", "INC", "CORP", "COMPANY", "GROUP", "HOLDING",
            "ENTERPRISE", "INTERNATIONAL", "DEVELOPMENT", "INDUSTRY",
            "INDUSTRIES", "TECHNOLOGY", "ELECTRONICS", "CHEMICAL"
        ]
        if any(kw in upper for kw in corp_keywords):
            return True
        # 若為多個英文單字組成，且長度大於 4
        words = [w for w in re.split(r'[\s,\.\-]+', upper) if w]
        if len(words) >= 2 and any(len(w) > 1 for w in words):
            return True
        if len(clean) >= 6 and not clean.isdigit():
            return True
    return False

def _resolve_base_search_dirs():
    """解析字典與快取檔案可能存在的路徑清單"""
    dirs = []
    if getattr(sys, 'frozen', False):
        dirs.append(os.path.dirname(os.path.abspath(sys.executable)))
    if hasattr(sys, '_MEIPASS'):
        dirs.append(sys._MEIPASS)
    cur_dir = os.path.dirname(os.path.abspath(__file__))
    dirs.append(cur_dir)
    parent_dir = os.path.dirname(cur_dir)
    dirs.append(parent_dir)
    dirs.append(os.getcwd())
    return dirs

def _load_authoritative_dictionaries():
    """從本地儲存載入全市場上市櫃中文權威對照表 (taiwan_stocks_data 內建模組、taiwan_stocks_dict.json 與 market_ranking_cache.json)"""
    global TAIWAN_STOCKS_DICT, NAME_TO_SYMBOL_MAP

    # 0. 優先載入內建編譯之台灣全市場官方中文清單模組 (零外部檔案依賴，100% 永不缺失)
    try:
        from taiwan_stocks_data import TAIWAN_STOCKS_OFFICIAL_MAP
        for sym, info in TAIWAN_STOCKS_OFFICIAL_MAP.items():
            c_sym = str(sym).strip().upper()
            c_name = str(info.get("name", "")).strip()
            if c_sym and c_name:
                TAIWAN_STOCKS_DICT[c_sym] = {
                    "name": c_name,
                    "market": info.get("market", "TW"),
                    "is_etf": bool(info.get("is_etf", False))
                }
                NAME_TO_SYMBOL_MAP[c_name] = c_sym
    except Exception as e:
        pass

    # 1. 優先尋找 taiwan_stocks_dict.json (2,400+ 檔上市櫃最全清單)
    loaded_from_dict = False
    for b_dir in _resolve_base_search_dirs():
        dict_path = os.path.join(b_dir, "taiwan_stocks_dict.json")
        if os.path.exists(dict_path):
            try:
                with open(dict_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    for sym, info in data.items():
                        c_sym = str(sym).strip().upper()
                        c_name = str(info.get("name", "")).strip()
                        if c_sym and c_name:
                            TAIWAN_STOCKS_DICT[c_sym] = {
                                "name": c_name,
                                "market": info.get("market", "TW"),
                                "is_etf": bool(info.get("is_etf", False))
                            }
                            NAME_TO_SYMBOL_MAP[c_name] = c_sym
                loaded_from_dict = True
                break
            except Exception as e:
                print(f"[StockDetector] 載入 taiwan_stocks_dict.json 失敗: {e}")

    # 2. 檢索並補充 market_ranking_cache.json (確保盤後選股排行榜完全同動)
    for b_dir in _resolve_base_search_dirs():
        cache_path = os.path.join(b_dir, "market_ranking_cache.json")
        if os.path.exists(cache_path):
            try:
                with open(cache_path, "r", encoding="utf-8") as f:
                    cache_data = json.load(f)
                    for s in cache_data.get("stocks", []):
                        sym = str(s.get("symbol", "")).strip().upper()
                        nm = str(s.get("name", "")).strip()
                        if sym and nm and sym not in TAIWAN_STOCKS_DICT:
                            TAIWAN_STOCKS_DICT[sym] = {
                                "name": nm,
                                "market": "TW",
                                "is_etf": bool(s.get("is_etf", False))
                            }
                        if nm and nm not in NAME_TO_SYMBOL_MAP:
                            NAME_TO_SYMBOL_MAP[nm] = sym
                    for e in cache_data.get("etfs", []):
                        sym = str(e.get("symbol", "")).strip().upper()
                        nm = str(e.get("name", "")).strip()
                        if sym and nm and sym not in TAIWAN_STOCKS_DICT:
                            TAIWAN_STOCKS_DICT[sym] = {
                                "name": nm,
                                "market": "TW",
                                "is_etf": True
                            }
                        if nm and nm not in NAME_TO_SYMBOL_MAP:
                            NAME_TO_SYMBOL_MAP[nm] = sym
                break
            except Exception as e:
                print(f"[StockDetector] 載入 market_ranking_cache.json 補充失敗: {e}")

    # 3. 補充主流美股中文簡稱對照
    us_common = {
        "蘋果": "AAPL",
        "微軟": "MSFT",
        "輝達": "NVDA",
        "特斯拉": "TSLA",
        "谷歌": "GOOGL",
        "亞馬遜": "AMZN",
        "波克夏": "BRK.B",
        "台積電ADR": "TSM"
    }
    for c_nm, u_sym in us_common.items():
        if c_nm not in NAME_TO_SYMBOL_MAP:
            NAME_TO_SYMBOL_MAP[c_nm] = u_sym

# 模組載入時立即初始化全市場權威中文辭典
_load_authoritative_dictionaries()

def get_taiwan_stock_info(symbol: str) -> Optional[Dict[str, Any]]:
    """依台股代碼查詢官方繁體中文名稱、市場別與是否為 ETF"""
    clean_sym = re.sub(r'\.(TW|TWO|US)$', '', str(symbol).strip(), flags=re.IGNORECASE).upper()
    return TAIWAN_STOCKS_DICT.get(clean_sym)

def get_taiwan_stock_name(symbol: str) -> Optional[str]:
    """依台股代碼取得官方繁體中文名稱 (如 '6177' -> '達麗', '6117' -> '迎廣')"""
    info = get_taiwan_stock_info(symbol)
    if info:
        return info["name"]
    return None

def is_taiwan_symbol(symbol: str) -> bool:
    """判定是否為台股代碼 (4~6碼數字+可選英文字母，或結尾.TW/.TWO，或存在於台股字典)"""
    clean_sym = re.sub(r'\.(TW|TWO|US)$', '', str(symbol).strip(), flags=re.IGNORECASE).upper()
    if clean_sym in TAIWAN_STOCKS_DICT:
        return True
    if re.match(r'^[0-9]{4,6}[A-Z]?$', clean_sym):
        return True
    return False

def rectify_stock_name(symbol: str, current_name: str, market: str = "TW") -> str:
    """
    通用正名函數：
    若標的為台股 (TW/TWO)，但傳入的名稱為空、為代碼本身、或為外網英文公司全名 (如 'DA-LI CONSTRUCTION CO. LTD.')，
    強制自動比對本機權威中文字典修正為繁體中文名稱！
    """
    clean_sym = re.sub(r'\.(TW|TWO|US)$', '', str(symbol).strip(), flags=re.IGNORECASE).upper()
    cur_clean = str(current_name or "").strip()
    
    # 若為台股標的
    if str(market).upper() in ["TW", "TWO"] or is_taiwan_symbol(clean_sym):
        # 若現有名稱是純英文公司名稱、或就是代碼本身、或為空
        if not cur_clean or cur_clean == clean_sym or is_english_corporate_name(cur_clean):
            official_cn = get_taiwan_stock_name(clean_sym)
            if official_cn:
                return official_cn
    return cur_clean or clean_sym

# 預加載熱門標的權威字典 (上市櫃常備股與主力 ETF，保留向後相容)
PRELOADED_STOCKS: Dict[str, Dict[str, Any]] = {
    # 主流 ETF (正向、反向、槓桿、債券、高股息)
    "0050": {"name": "元大台灣50", "market": "TW", "is_etf": 1},
    "0051": {"name": "元大中型100", "market": "TW", "is_etf": 1},
    "0052": {"name": "富邦科技", "market": "TW", "is_etf": 1},
    "0056": {"name": "元大高股息", "market": "TW", "is_etf": 1},
    "006208": {"name": "富邦台50", "market": "TW", "is_etf": 1},
    "00631L": {"name": "元大台灣50正2", "market": "TW", "is_etf": 1},
    "00632R": {"name": "元大台灣50反1", "market": "TW", "is_etf": 1},
    "00633L": {"name": "富邦上証正2", "market": "TW", "is_etf": 1},
    "00634R": {"name": "富邦上証反1", "market": "TW", "is_etf": 1},
    "00637L": {"name": "元大滬深300正2", "market": "TW", "is_etf": 1},
    "00638R": {"name": "元大滬深300反1", "market": "TW", "is_etf": 1},
    "00679B": {"name": "元大美債20年", "market": "TWO", "is_etf": 1},
    "00687B": {"name": "國泰20年美債", "market": "TWO", "is_etf": 1},
    "00713": {"name": "元大台灣高息低波", "market": "TW", "is_etf": 1},
    "00720B": {"name": "元大投資級公司債", "market": "TWO", "is_etf": 1},
    "00751B": {"name": "元大AAA至A公司債", "market": "TWO", "is_etf": 1},
    "00878": {"name": "國泰永續高股息", "market": "TW", "is_etf": 1},
    "00905": {"name": "FT臺灣Smart", "market": "TW", "is_etf": 1},
    "00915": {"name": "凱基優選高股息30", "market": "TW", "is_etf": 1},
    "00918": {"name": "大華優利高填息30", "market": "TW", "is_etf": 1},
    "00919": {"name": "群益台灣精選高息", "market": "TW", "is_etf": 1},
    "00929": {"name": "復華台灣科技優息", "market": "TW", "is_etf": 1},
    "00939": {"name": "統一台灣高息動能", "market": "TW", "is_etf": 1},
    "00940": {"name": "元大台灣價值高息", "market": "TW", "is_etf": 1},
    # 核心權值股與高流通股
    "2330": {"name": "台積電", "market": "TW", "is_etf": 0},
    "2317": {"name": "鴻海", "market": "TW", "is_etf": 0},
    "2454": {"name": "聯發科", "market": "TW", "is_etf": 0},
    "2382": {"name": "廣達", "market": "TW", "is_etf": 0},
    "2308": {"name": "台達電", "market": "TW", "is_etf": 0},
    "2303": {"name": "聯電", "market": "TW", "is_etf": 0},
    "2881": {"name": "富邦金", "market": "TW", "is_etf": 0},
    "2882": {"name": "國泰金", "market": "TW", "is_etf": 0},
    "2891": {"name": "中信金", "market": "TW", "is_etf": 0},
    "2886": {"name": "兆豐金", "market": "TW", "is_etf": 0},
    "2884": {"name": "玉山金", "market": "TW", "is_etf": 0},
    "2892": {"name": "第一金", "market": "TW", "is_etf": 0},
    "2880": {"name": "華南金", "market": "TW", "is_etf": 0},
    "2885": {"name": "元大金", "market": "TW", "is_etf": 0},
    "2883": {"name": "開發金", "market": "TW", "is_etf": 0},
    "2887": {"name": "台新金", "market": "TW", "is_etf": 0},
    "2890": {"name": "永豐金", "market": "TW", "is_etf": 0},
    "2812": {"name": "台中銀", "market": "TW", "is_etf": 0},
    "5880": {"name": "合庫金", "market": "TW", "is_etf": 0},
    "3008": {"name": "大立光", "market": "TW", "is_etf": 0},
    "3711": {"name": "日月光投控", "market": "TW", "is_etf": 0},
    "3231": {"name": "緯創", "market": "TW", "is_etf": 0},
    "6669": {"name": "緯穎", "market": "TW", "is_etf": 0},
    "2603": {"name": "長榮", "market": "TW", "is_etf": 0},
    "2609": {"name": "陽明", "market": "TW", "is_etf": 0},
    "2615": {"name": "萬海", "market": "TW", "is_etf": 0},
    "6177": {"name": "達麗", "market": "TW", "is_etf": 0},
    "6117": {"name": "迎廣", "market": "TW", "is_etf": 0},
    # 美股代表標的
    "AAPL": {"name": "Apple Inc.", "market": "US", "is_etf": 0},
    "MSFT": {"name": "Microsoft Corporation", "market": "US", "is_etf": 0},
    "NVDA": {"name": "NVIDIA Corporation", "market": "US", "is_etf": 0},
    "TSLA": {"name": "Tesla, Inc.", "market": "US", "is_etf": 0},
    "GOOGL": {"name": "Alphabet Inc.", "market": "US", "is_etf": 0},
    "AMZN": {"name": "Amazon.com, Inc.", "market": "US", "is_etf": 0},
    "META": {"name": "Meta Platforms, Inc.", "market": "US", "is_etf": 0},
    "BRK.B": {"name": "Berkshire Hathaway Inc.", "market": "US", "is_etf": 0},
    "SPY": {"name": "SPDR S&P 500 ETF Trust", "market": "US", "is_etf": 1},
    "QQQ": {"name": "Invesco QQQ Trust", "market": "US", "is_etf": 1},
    "VOO": {"name": "Vanguard S&P 500 ETF", "market": "US", "is_etf": 1},
    "VTI": {"name": "Vanguard Total Stock Market ETF", "market": "US", "is_etf": 1}
}

def detect_stock_metadata(input_text: str) -> Dict[str, Any]:
    """
    智慧自動辨識股票代碼、名稱、市場別與是否為 ETF
    具備本地 0ms 記憶體快取與即時連線雙重防護
    """
    raw = input_text.strip()
    if not raw:
        return {"symbol": "", "name": "", "market": "TW", "is_etf": 0, "valid": False, "display_info": ""}

    # 1. 檢查是否能直接從中文名稱對照表比對
    clean_kw = raw.replace(" ", "").replace("　", "")
    for name_key, sym_val in NAME_TO_SYMBOL_MAP.items():
        if name_key in clean_kw:
            raw = sym_val
            break

    # 2. 去除 .TW / .TWO 等常見尾碼
    cleaned = re.sub(r'\.(TW|TWO|US)$', '', raw, flags=re.IGNORECASE).strip().upper()

    # 3. 提取股票代碼 (台股 4-6 碼數字+可選英文字母，或美股 1-5 碼英文)
    sym_match = re.search(r'\b([0-9]{4,6}[A-Z]?|[A-Z]{1,5})\b', cleaned)
    if sym_match:
        symbol = sym_match.group(1).upper()
    else:
        symbol = cleaned.split()[0].upper()

    # 若代碼長度不足，直接視為未完成輸入
    if len(symbol) < 2:
        return {"symbol": symbol, "name": symbol, "market": "TW", "is_etf": 0, "valid": False, "display_info": "輸入中..."}

    # 4. 優先檢查本地記憶體快取 (0ms 秒開)
    if symbol in _DETECT_CACHE:
        return dict(_DETECT_CACHE[symbol])

    # 5. 優先檢查本地全市場權威台股字典 (0ms 瞬時命中，100% 官方繁體中文)
    tw_info = get_taiwan_stock_info(symbol)
    if tw_info:
        mkt = tw_info.get("market", "TW")
        is_etf = 1 if tw_info.get("is_etf") else 0
        name = tw_info["name"]
        mkt_text = "台股上市 (TW)" if mkt == "TW" else "台股上櫃 (TWO)"
        etf_text = " - ETF 優惠稅率 0.1%" if is_etf else ""
        res = {
            "symbol": symbol,
            "name": name,
            "market": mkt,
            "is_etf": is_etf,
            "valid": True,
            "display_info": f"{symbol} {name} ({mkt_text}{etf_text})"
        }
        _DETECT_CACHE[symbol] = res
        return dict(res)

    # 5.1 檢查預加載常備清單 (保留相容性)
    if symbol in PRELOADED_STOCKS:
        info = PRELOADED_STOCKS[symbol]
        mkt = info["market"]
        is_etf = info["is_etf"]
        name = info["name"]
        if mkt == "US":
            mkt_text = "美股 (US)"
            etf_text = " - ETF" if is_etf else ""
        else:
            mkt_text = "台股上市 (TW)" if mkt == "TW" else "台股上櫃 (TWO)"
            etf_text = " - ETF 優惠稅率 0.1%" if is_etf else ""
        res = {
            "symbol": symbol,
            "name": name,
            "market": mkt,
            "is_etf": is_etf,
            "valid": True,
            "display_info": f"{symbol} {name} ({mkt_text}{etf_text})"
        }
        _DETECT_CACHE[symbol] = res
        return dict(res)

    # 6. 判斷美股 (純英文字母)
    if symbol.isalpha():
        valid_us = False
        name_us = symbol
        try:
            headers_yf = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
            r = requests.get(YAHOO_CHART_BASE.format(symbol=symbol) + "?interval=1d&range=1d", headers=headers_yf, timeout=2.0)
            if r.status_code == 200:
                chart = r.json().get("chart", {}).get("result")
                if chart and len(chart) > 0:
                    valid_us = True
                    meta = chart[0].get("meta", {})
                    name_us = meta.get("shortName") or meta.get("longName") or symbol
        except Exception:
            pass

        if valid_us:
            res = {
                "symbol": symbol,
                "name": name_us,
                "market": "US",
                "is_etf": 0,
                "valid": True,
                "display_info": f"{symbol} {name_us} (美股 US)"
            }
        else:
            res = {
                "symbol": symbol,
                "name": symbol,
                "market": "US",
                "is_etf": 0,
                "valid": False,
                "display_info": f"⚠ 查無此美股標的代碼 [{symbol}]"
            }
        _DETECT_CACHE[symbol] = res
        return dict(res)

    # 7. 台股即時官方校驗 (向 TWSE MIS 查詢是否存在此股票或 ETF)
    is_etf = 1 if (symbol.startswith("00") or symbol.startswith("01") or symbol.startswith("02") or "B" in symbol) else 0

    url = f"{TWSE_MIS_DETECT_URL}?ex_ch=tse_{symbol}.tw|otc_{symbol}.tw&json=1&delay=0"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Referer": "https://mis.twse.com.tw/stock/fibest.jsp"
    }

    found_in_market = False
    name = ""
    market = "TW"

    try:
        resp = requests.get(url, headers=headers, timeout=2.5)
        if resp.status_code == 200:
            data = resp.json()
            msg_arr = data.get("msgArray", [])
            for item in msg_arr:
                item_c = item.get("c", "").strip().upper()
                item_n = item.get("n", "").strip()
                if item_c == symbol and item_n:
                    found_in_market = True
                    name = item_n
                    symbol = item_c
                    ex = item.get("ex", "").strip().lower()
                    market = "TWO" if ex == "otc" else "TW"
                    if "ETF" in name or "反1" in name or "正2" in name or "債" in name or "高息" in name or "息" in name:
                        is_etf = 1
                    break
    except Exception:
        pass

    # 若 TWSE MIS 未查到，進行 Yahoo Finance 備援確認 (縮減超時至 1.2s，避免輸入打字卡死)
    if not found_in_market:
        for suffix, m_type in [(".TW", "TW"), (".TWO", "TWO")]:
            try:
                yf_ticker = f"{symbol}{suffix}"
                headers_yf = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
                r = requests.get(YAHOO_CHART_BASE.format(symbol=yf_ticker) + "?interval=1d&range=1d", headers=headers_yf, timeout=1.2)
                if r.status_code == 200:
                    chart = r.json().get("chart", {}).get("result")
                    if chart and len(chart) > 0:
                        meta = chart[0].get("meta", {})
                        if meta.get("regularMarketPrice") or meta.get("chartPreviousClose"):
                            found_in_market = True
                            market = m_type
                            raw_name = meta.get("shortName") or meta.get("longName") or symbol
                            name = rectify_stock_name(symbol, raw_name, market)
                            if meta.get("instrumentType") == "ETF":
                                is_etf = 1
                            break
            except Exception:
                pass

    if found_in_market and name:
        mkt_text = "台股上市 (TW)" if market == "TW" else "台股上櫃 (TWO)"
        etf_text = " - ETF 優惠稅率 0.1%" if is_etf else ""
        res = {
            "symbol": symbol,
            "name": name,
            "market": market,
            "is_etf": is_etf,
            "valid": True,
            "display_info": f"{symbol} {name} ({mkt_text}{etf_text})"
        }
    else:
        # 查無此標的，誠實標記無效
        res = {
            "symbol": symbol,
            "name": "",
            "market": "TW",
            "is_etf": is_etf,
            "valid": False,
            "display_info": f"⚠ 查無此股票或 ETF 代碼 [{symbol}] (請核對是否輸入正確)"
        }

    # 寫入執行期記憶體快取
    _DETECT_CACHE[symbol] = res
    return dict(res)
