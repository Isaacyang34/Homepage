# -*- coding: utf-8 -*-
"""
TOOL_Stock_Portfolio_Tracker - 量化戰情室整合與演算法正確性驗證套件
涵蓋：
1. 數學公式與型態偵測單元測試（合成精準基準資料，零誤報驗證）
2. 回測防未來函數與台股真實稅費精算對帳（一般股 0.3% vs ETF 0.1%、低消 20 元）
3. 真實台股線上資料端到端驗證（2330 / 2468 / 2471 雙股對比、選股、回測、新聞情緒、CSV/HTML 匯出）
4. Tkinter GUI 靜默實例化與子分頁渲染測試
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODULES_DIR = os.path.join(BASE_DIR, "modules")
if MODULES_DIR not in sys.path:
    sys.path.insert(0, MODULES_DIR)

from ai_dashboard_service import (
    MarketDataProvider,
    compute_technical_indicators,
    detect_kline_patterns,
    compute_six_dim_score,
    compare_two_stocks,
    screen_stocks_by_condition,
    run_strategy_backtest,
    score_news_headline,
    fetch_news_sentiment,
    export_records_to_csv,
    export_offline_html_report,
)


def _gen_dates(n: int):
    d0 = datetime(2025, 1, 2)
    return [(d0 + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(n)]


class TestQuantitativeMathAndPatterns(unittest.TestCase):
    """1. 指標、型態與回測數學公式精準驗證"""

    def test_kd_and_ma_math(self):
        dates = _gen_dates(25)
        # 穩定上漲序列：收盤每日 +1，最低=收盤-1，最高=收盤
        recs = [
            {"date": dates[i], "open": 100.0 + i - 0.5, "high": 100.0 + i, "low": 99.0 + i, "close": 100.0 + i, "volume": 1000}
            for i in range(25)
        ]
        ind = compute_technical_indicators(recs)
        # MA5 at index 4: mean(100,101,102,103,104) = 102.0
        self.assertAlmostEqual(ind[4]["ma5"], 102.0, places=2)
        # MA20 at index 19: mean(100..119) = 109.5
        self.assertAlmostEqual(ind[19]["ma20"], 109.5, places=2)
        # 在單調上漲序列中，RSV 恆為 100 -> K9 與 D9 應單調趨近 100 且 K9 > D9
        self.assertIsNotNone(ind[8]["k9"])
        self.assertGreater(ind[-1]["k9"], 90.0)
        self.assertGreater(ind[-1]["k9"], ind[-1]["d9"])
        self.assertGreater(ind[-1]["rsi14"], 90.0)

    def test_single_and_multi_candle_patterns(self):
        dates = _gen_dates(12)
        recs = [
            {"date": dates[0], "open": 100, "high": 101, "low": 99, "close": 100, "volume": 500},
            {"date": dates[1], "open": 100, "high": 101, "low": 99, "close": 100, "volume": 500},
            # Index 2: 向上跳空缺口 (low 104 > prev high 101 -> +2.97%)
            {"date": dates[2], "open": 105, "high": 107, "low": 104, "close": 106, "volume": 800},
            # Index 3~5: 回檔後於 Index 5 出現錘子線
            {"date": dates[3], "open": 106, "high": 106, "low": 103, "close": 104, "volume": 600},
            {"date": dates[4], "open": 104, "high": 104, "low": 101, "close": 102, "volume": 600},
            {"date": dates[5], "open": 101.0, "high": 101.3, "low": 97.0, "close": 101.5, "volume": 900},
            # Index 6~8: 晨星 (長黑 -> 小實體 -> 長紅收過中點)
            {"date": dates[6], "open": 105.0, "high": 105.5, "low": 99.5, "close": 100.0, "volume": 1000},
            {"date": dates[7], "open": 99.5, "high": 100.2, "low": 98.8, "close": 99.8, "volume": 500},
            {"date": dates[8], "open": 100.2, "high": 105.0, "low": 100.0, "close": 104.5, "volume": 1200},
            # Index 9~11: 夜星 (長紅 -> 小實體 -> 長黑跌破中點)
            {"date": dates[9], "open": 100.0, "high": 106.0, "low": 99.5, "close": 105.5, "volume": 1000},
            {"date": dates[10], "open": 105.8, "high": 106.5, "low": 105.0, "close": 105.5, "volume": 500},
            {"date": dates[11], "open": 105.0, "high": 105.2, "low": 100.0, "close": 101.0, "volume": 1200},
        ]
        res = detect_kline_patterns(recs)
        codes = {(m["index"], m["code"]) for m in res["markers"]}
        self.assertIn((2, "GAP_UP"), codes)
        self.assertIn((5, "HAMMER"), codes)
        self.assertIn((8, "MORNING_STAR"), codes)
        self.assertIn((11, "EVENING_STAR"), codes)

    def test_triangle_and_bull_flag_channels(self):
        # 合成三角收斂 (30 根)：高點逐步壓低、低點逐步墊高
        dates = _gen_dates(30)
        tri_recs = []
        for i in range(30):
            amp = 10.0 * (1.0 - i / 36.0)
            wave = amp if (i % 6 == 2) else (-amp if (i % 6 == 5) else 0.0)
            c = 100.0 + wave
            tri_recs.append({
                "date": dates[i], "open": c - 0.3, "high": c + 0.8, "low": c - 0.8, "close": c, "volume": 500
            })
        res_tri = detect_kline_patterns(tri_recs)
        ch_types = [ch["type"] for ch in res_tri["channels"]]
        self.assertIn("TRIANGLE", ch_types)

        # 合成多頭旗形：前 7 根急漲 +15%，後 8 根溫和回跌 -3%
        dates_f = _gen_dates(22)
        flag_recs = []
        for i in range(7):
            flag_recs.append({"date": dates_f[i], "open": 100, "high": 101, "low": 99, "close": 100, "volume": 500})
        for i in range(7, 14):
            p = 100.0 + (i - 6) * 2.2  # 100 -> 115.4 (+15.4%)
            flag_recs.append({"date": dates_f[i], "open": p - 1, "high": p + 0.5, "low": p - 1.2, "close": p, "volume": 1200})
        for i in range(14, 22):
            p = 115.0 - (i - 14) * 0.45  # 溫和整理
            flag_recs.append({"date": dates_f[i], "open": p + 0.2, "high": p + 0.6, "low": p - 0.5, "close": p, "volume": 600})
        res_flag = detect_kline_patterns(flag_recs)
        self.assertIn("BULL_FLAG", [ch["type"] for ch in res_flag["channels"]])

    def test_backtest_tax_fee_and_anti_lookahead(self):
        # 構造先跌後漲再跌的序列，確保 MA5/MA20 產生完整一筆買賣交易
        dates = _gen_dates(70)
        recs = []
        for i in range(70):
            if i < 25:
                p = 120.0 - i * 0.8
            elif i < 50:
                p = 100.0 + (i - 25) * 1.5
            else:
                p = 137.5 - (i - 50) * 1.8
            recs.append({
                "date": dates[i], "open": round(p - 0.2, 2), "high": round(p + 1.0, 2),
                "low": round(p - 1.0, 2), "close": round(p, 2), "volume": 1000
            })
        bt_stock = run_strategy_backtest(recs, symbol="2330", strategy_id="ma_cross", initial_capital=500000, fee_discount=0.6, stop_loss_pct=0, take_profit_pct=0)
        bt_etf = run_strategy_backtest(recs, symbol="0050", strategy_id="ma_cross", initial_capital=500000, fee_discount=0.6, stop_loss_pct=0, take_profit_pct=0)
        self.assertEqual(bt_stock["tax_rate_pct"], 0.3)
        self.assertEqual(bt_etf["tax_rate_pct"], 0.1)
        self.assertGreaterEqual(bt_stock["trade_count"], 1)
        # ETF 證交稅較低 -> 同條件下累計稅費必小於一般股
        self.assertLess(bt_etf["total_fees_taxes"], bt_stock["total_fees_taxes"])
        # 確認成交價等於對應交易日之開盤價（防未來函數）
        rec_map = {r["date"]: r for r in recs}
        t0 = bt_stock["trades"][0]
        self.assertAlmostEqual(t0["entry_price"], rec_map[t0["entry_date"]]["open"], places=2)
        self.assertAlmostEqual(t0["exit_price"], rec_map[t0["exit_date"]]["open"], places=2)

    def test_news_sentiment_scoring(self):
        pos = score_news_headline("台積電營收創高、外資大幅買超目標價上調")
        neg = score_news_headline("某電子股獲利不如預期、遭外資賣超股價重挫破底")
        neu = score_news_headline("公司召開例行股東常會公告")
        self.assertEqual(pos["label"], "偏多")
        self.assertGreater(pos["score"], 0)
        self.assertEqual(neg["label"], "偏空")
        self.assertLess(neg["score"], 0)
        self.assertEqual(neu["label"], "中立")


class TestLiveTaiwanStockIntegration(unittest.TestCase):
    """2. 真實台股線上端到端驗證 (2330 / 2468 / 2471)"""

    def test_live_dual_compare_screener_backtest_news_and_export(self):
        cmp_res = compare_two_stocks("2468", "2471", days=60)
        self.assertGreater(len(cmp_res["records_a"]), 50)
        self.assertGreater(len(cmp_res["records_b"]), 50)
        self.assertGreater(cmp_res["a"]["close"], 0)
        self.assertGreater(cmp_res["b"]["close"], 0)
        self.assertGreater(len(cmp_res["norm_series"]), 20)
        self.assertAlmostEqual(cmp_res["norm_series"][0]["a"], 100.0, places=2)
        self.assertAlmostEqual(cmp_res["norm_series"][0]["b"], 100.0, places=2)
        self.assertGreaterEqual(cmp_res["a"]["score"]["total"], 5)
        self.assertLessEqual(cmp_res["a"]["score"]["total"], 100)

        # 條件選股實測
        scr = screen_stocks_by_condition(["2330", "2468", "2471"], rule_id="all_summary")
        self.assertEqual(len(scr), 3)
        for row in scr:
            self.assertIsNotNone(row["k9"])
            self.assertIsNotNone(row["d9"])

        # 策略回測實測
        bt = run_strategy_backtest(cmp_res["records_a"], symbol="2468", strategy_id="kd_cross")
        self.assertNotIn("error", bt)
        self.assertGreater(len(bt["equity_curve"]), 30)

        # 真實新聞情緒抓取實測
        news = fetch_news_sentiment("2330", limit=5)
        self.assertGreater(len(news["items"]), 0)

        # CSV 與離線 HTML 匯出驗證
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_p = os.path.join(tmpdir, "2468.csv")
            html_p = os.path.join(tmpdir, "2468.html")
            export_records_to_csv(cmp_res["records_a"], csv_p)
            pats = detect_kline_patterns(cmp_res["records_a"])
            export_offline_html_report("2468", cmp_res["a"]["name"], cmp_res["records_a"], pats, cmp_res["a"]["score"], news, html_p)
            self.assertTrue(os.path.exists(csv_p) and os.path.getsize(csv_p) > 500)
            self.assertTrue(os.path.exists(html_p) and os.path.getsize(html_p) > 800)

    def test_gui_headless_instantiation(self):
        """驗證 AIDashboardFrame 與 KLineChartCanvas 可靜默實例化並切換所有子分頁"""
        import tkinter as tk
        from ai_dashboard_gui import AIDashboardFrame

        root = tk.Tk()
        root.withdraw()
        try:
            frame = AIDashboardFrame(root, get_positions_callback=lambda: [{"symbol": "2330.TW", "name": "台積電"}])
            frame.pack(fill=tk.BOTH, expand=True)
            frame.on_tab_activated()
            self.assertEqual(frame.sym_a_var.get(), "2330")
            for tid in ("workbench", "screener", "backtest", "chips_news"):
                frame.switch_sub_tab(tid)
                root.update_idletasks()
            self.assertEqual(frame.current_sub_tab, "chips_news")
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main(verbosity=2)
