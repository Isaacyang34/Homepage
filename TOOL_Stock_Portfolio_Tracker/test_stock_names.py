# -*- coding: utf-8 -*-
"""
test_stock_names.py - 台股全市場 2,400+ 檔標的繁體中文名稱與自動正名修復 (Auto-Healing) 驗證測試
"""
import unittest
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import stock_detector
from stock_detector import (
    detect_stock_metadata,
    rectify_stock_name,
    get_taiwan_stock_name,
    is_english_corporate_name,
    TAIWAN_STOCKS_DICT,
    NAME_TO_SYMBOL_MAP
)
import database

class TestStockNamesAndAutoHealing(unittest.TestCase):

    def test_taiwan_stocks_dict_coverage(self):
        """驗證本地台股全市場辭典覆蓋上市 (TWSE) 與上櫃 (TPEx) 關鍵標的"""
        self.assertGreaterEqual(len(TAIWAN_STOCKS_DICT), 2400)
        self.assertEqual(get_taiwan_stock_name("6177"), "達麗")
        self.assertEqual(get_taiwan_stock_name("6117"), "迎廣")
        self.assertEqual(get_taiwan_stock_name("2330"), "台積電")
        self.assertEqual(get_taiwan_stock_name("0050"), "元大台灣50")
        self.assertEqual(get_taiwan_stock_name("8069"), "元太")
        self.assertEqual(get_taiwan_stock_name("6488"), "環球晶")
        self.assertEqual(get_taiwan_stock_name("5483"), "中美晶")
        self.assertEqual(get_taiwan_stock_name("3293"), "鈊象")

    def test_bidirectional_chinese_name_resolution(self):
        """驗證由中文名稱雙向反查股票代碼"""
        self.assertEqual(NAME_TO_SYMBOL_MAP.get("達麗"), "6177")
        self.assertEqual(NAME_TO_SYMBOL_MAP.get("迎廣"), "6117")
        self.assertEqual(NAME_TO_SYMBOL_MAP.get("台積電"), "2330")
        self.assertEqual(NAME_TO_SYMBOL_MAP.get("元太"), "8069")

        # 透過 detect_stock_metadata 輸入中文
        meta_dali = detect_stock_metadata("達麗")
        self.assertTrue(meta_dali["valid"])
        self.assertEqual(meta_dali["symbol"], "6177")
        self.assertEqual(meta_dali["name"], "達麗")

        meta_inwin = detect_stock_metadata("迎廣")
        self.assertTrue(meta_inwin["valid"])
        self.assertEqual(meta_inwin["symbol"], "6117")
        self.assertEqual(meta_inwin["name"], "迎廣")

    def test_rectify_stock_name(self):
        """驗證從外網 API 抓到之英文全稱或無效名稱自動正名為繁體中文"""
        # 1. 達麗英文公司名
        self.assertEqual(rectify_stock_name("6177", "DA-LI CONSTRUCTION CO. LTD.", "TW"), "達麗")
        # 2. 迎廣英文公司名
        self.assertEqual(rectify_stock_name("6117", "IN-WIN DEVELOPMENT INC", "TW"), "迎廣")
        # 3. 股票代碼當作名稱
        self.assertEqual(rectify_stock_name("2330", "2330", "TW"), "台積電")
        # 4. 空字串
        self.assertEqual(rectify_stock_name("0050", "", "TW"), "元大台灣50")
        # 5. 上櫃標的
        self.assertEqual(rectify_stock_name("8069", "E INK HOLDINGS INC", "TWO"), "元太")
        # 6. 美股應保留英文原名
        self.assertEqual(rectify_stock_name("AAPL", "Apple Inc.", "US"), "Apple Inc.")

    def test_is_english_corporate_name(self):
        """驗證英文外網公司名稱檢測演算法"""
        self.assertTrue(is_english_corporate_name("DA-LI CONSTRUCTION CO. LTD."))
        self.assertTrue(is_english_corporate_name("IN-WIN DEVELOPMENT INC"))
        self.assertTrue(is_english_corporate_name("TAIWAN SEMICONDUCTOR MANUFACTURING CO"))
        self.assertFalse(is_english_corporate_name("達麗"))
        self.assertFalse(is_english_corporate_name("迎廣"))
        self.assertFalse(is_english_corporate_name("元大台灣50"))
        self.assertFalse(is_english_corporate_name(""))

    def test_add_position_auto_rectification(self):
        """驗證新增持股時即使傳入英文名稱亦會即時自動正名為繁體中文"""
        ok, _, test_uid = database.create_user("test_add_rect", "測試新增正名", "")
        self.assertTrue(ok)
        try:
            database.add_position("6177", "DA-LI CONSTRUCTION CO. LTD.", "TW", 1000, 43.2, user_id=test_uid)
            pos = database.get_position_by_symbol("6177", user_id=test_uid)
            self.assertIsNotNone(pos)
            self.assertEqual(pos["name"], "達麗")
        finally:
            database.delete_user(test_uid)

    def test_database_auto_healing(self):
        """驗證資料庫自動巡檢修復功能 (Auto-Healing) 成功將歷史殘留之英文持股更正回繁體中文"""
        # 建立測試沙盒使用者
        ok, _, test_uid = database.create_user("test_heal_user", "測試歷史修復", "")
        self.assertTrue(ok)
        try:
            # 繞過 add_position 的防護，直接使用底層加密寫入歷史舊資料 (含英文全稱)
            enc_sym1 = database.encrypt_field_siv("6177", test_uid)
            enc_name1 = database.encrypt_field_siv("DA-LI CONSTRUCTION CO. LTD.", test_uid)
            enc_shares1 = database.encrypt_field_gcm(1000, test_uid)
            enc_cost1 = database.encrypt_field_gcm(43.2, test_uid)
            enc_note1 = database.encrypt_field_gcm("", test_uid)

            enc_sym2 = database.encrypt_field_siv("6117", test_uid)
            enc_name2 = database.encrypt_field_siv("IN-WIN DEVELOPMENT INC", test_uid)
            enc_shares2 = database.encrypt_field_gcm(2000, test_uid)
            enc_cost2 = database.encrypt_field_gcm(61.7, test_uid)
            enc_note2 = database.encrypt_field_gcm("", test_uid)

            with database.get_connection() as conn:
                c = conn.cursor()
                c.execute("""
                    INSERT INTO portfolio (user_id, symbol, name, market, shares, cost_price, fee_discount, is_etf, note, trade_type, margin_rate)
                    VALUES (?, ?, ?, 'TW', ?, ?, 0.6, 0, ?, 'CASH', 0.6)
                """, (test_uid, enc_sym1, enc_name1, enc_shares1, enc_cost1, enc_note1))
                c.execute("""
                    INSERT INTO portfolio (user_id, symbol, name, market, shares, cost_price, fee_discount, is_etf, note, trade_type, margin_rate)
                    VALUES (?, ?, ?, 'TW', ?, ?, 0.6, 0, ?, 'CASH', 0.6)
                """, (test_uid, enc_sym2, enc_name2, enc_shares2, enc_cost2, enc_note2))
                conn.commit()

            # 驗證此時讀出來確為英文
            init_pos = database.get_all_positions(user_id=test_uid)
            init_names = {p["symbol"]: p["name"] for p in init_pos}
            self.assertEqual(init_names.get("6177"), "DA-LI CONSTRUCTION CO. LTD.")
            self.assertEqual(init_names.get("6117"), "IN-WIN DEVELOPMENT INC")

            # 執行全量自動巡檢正名修復
            healed_list = database.auto_heal_all_taiwan_positions(user_id=test_uid)
            self.assertEqual(len(healed_list), 2)

            # 驗證資料庫中的名稱已成功 100% 正名為官方繁體中文
            healed_pos = database.get_all_positions(user_id=test_uid)
            pos_map = {p["symbol"]: p["name"] for p in healed_pos}
            self.assertEqual(pos_map.get("6177"), "達麗")
            self.assertEqual(pos_map.get("6117"), "迎廣")
        finally:
            database.delete_user(test_uid)

if __name__ == "__main__":
    unittest.main()
