# TOOL_Stock_Portfolio_Tracker 變更歷程與架構防護記錄 (CHANGELOG.md)

## [V1.2.2.0] - 2026-12-05

### 0. 【全新第 4 主分頁】量化戰情室 (Quant War Room / AI Dashboard)
- **核心功能**：
  - 新增第 4 主分頁 `[量化戰情室]`（`ai_dashboard_gui.py`、`ai_dashboard_service.py`），內建 4 大可驗證實戰子分頁：
    1. **K 線工作台與雙股對比**：升級版 K 線型態自動標註（跳空缺口、錘子線、晨星、夜星、三角收斂、旗形）、基準 100 歸一化走勢、六維雷達圖與指標對照。
    2. **條件選股**：支援 KD 黃金交叉、低檔 KD 金叉、站上 MA20、多頭型態等技術面掃描。
    3. **策略回測**：防未來函數次日開盤撮合、納入台股真實手續費與證交稅、淨值曲線與逐筆交易明細。
    4. **籌碼與新聞情緒**：整合 FinMind 三大法人／融資融券與 Google News RSS 財經情緒計分，並支援 CSV 與單檔離線 HTML 報告匯出。

### 1. 【嚴重架構防護】多電腦同檔存股不同股數直接覆蓋與金鑰鎖死修復 (Multi-Device Sync Direct Overwrite & Secret Key Lockout Fix)
- **問題現象 (Symptom)**：
  - 使用者在兩台電腦上皆持有同一檔存股（如 6177 達麗），但持股股數不同（如首台 2,000 股，次台 1,000 股）。
  - 當次台電腦發起同步上傳雲端時，系統未彈出差異比對與衝突決策對話框（`SyncConflictDialog`），而是直接強制覆蓋雲端，導致首台電腦之存股股數與雲端歷史資料遭抹除！
- **致命根本原因 (Root Cause Analysis)**：
  1. **【解密失敗靜默忽略與預設強制覆蓋】**：
     - 在 `main_gui.py` 的 `CloudSyncDialog.do_upload()` 與 `CloudCloseSyncDialog.do_verify_and_sync()` 中，初始變數預設為 `decision = "LOCAL_OVERWRITE"`。
     - 若 `fetch_and_decrypt_from_cloud()` 回傳 `ok_f = False`（例如解密失敗、金鑰不一致或網路讀取異常），程式僅以 `if ok_f and cloud_data...` 判斷是否執行差異比對。
     - 當 `ok_f` 為 `False` 時，差異比對被整段跳過，程式未中止亦未報錯，而是逕自帶著 `decision = "LOCAL_OVERWRITE"` 呼叫 `sync_to_cloud()`，造成雲端存檔遭直接覆蓋！
  2. **【次台電腦 128-bit 設備金鑰 (Secret Key) 唯讀鎖死】**：
     - 系統採用 OWASP 600,000 次 PBKDF2 雙因子金鑰衍生 (`Password + SecretKey`)。首台電腦本機隨機產生金鑰 `AAAA-BBBB-CCCC-DDDD`。
     - 次台電腦安裝執行時，本地 SQLite 無既有金鑰，系統自動生成全新的隨機金鑰 `XXXX-YYYY-ZZZZ-WWWW`。
     - 原 UI 中 `self.ent_sk.configure(state="readonly")`，使用者在次台電腦完全無法貼上或編輯首台電腦的金鑰！
     - 由於次台金鑰與雲端密文衍生金鑰不符，次台發起上傳時解密必失敗；再因上述原因 1，次台直接將雲端以次台新金鑰覆蓋，首台電腦瞬間被鎖死在外！
  3. **【比對引擎之字串空白與浮點數偏差防護】**：
     - `compare_portfolios` 原以未清理之 `p.get("symbol")` 建立索引，若存在前後空白字元將導致比對判定為「本機獨有」而非「股數差異」。
- **精確修復方案 (Exact Resolution)**：
  1. **【嚴禁靜默覆蓋與解密失敗安全熔斷機制】**：
     - 在 `CloudSyncDialog.do_upload()` 與 `CloudCloseSyncDialog.do_verify_and_sync()` 中建立強制安全閘門：凡雲端已有密文存檔，若 `fetch_and_decrypt_from_cloud()` 無法成功解密（`not ok_f`），**立即中止上傳並跳出致命錯誤彈窗**，明確指示密碼或設備金鑰不符，物理阻斷任何未核實覆蓋！
  2. **【設備金鑰可編輯與一鍵貼上格式化】**：
     - 在 `CloudSyncDialog` 新增 `[貼上] 貼上金鑰` 功能按鈕，解除 `self.ent_sk` 之 `readonly` 鎖定。
     - 貼上時自動移除空格、破折號與冒號，驗證 16 位元十六進位格式並自動格式化為 `XXXX-XXXX-XXXX-XXXX`，同步持久化至 SQLite `user_settings`，讓多台電腦無縫共用同一組設備金鑰。
  3. **【比對引擎健壯化】**：
     - 全面強制 `str(symbol).strip().upper()` 正規化，浮點數股數差異閥值收斂至 `abs(l_shares - c_shares) > 0.0001`，保證 100% 觸發 `SyncConflictDialog`。

---

### 2. 【全市場中文名稱自動修復與離線校正】
- **問題現象 (Symptom)**：
  - 部分台股（如 6177 達麗 顯示為 `DA-LI CONSTRUCTION CO. LTD.`、6117 迎廣 顯示為 `IN-WIN DEVELOPMENT INC`）因 Yahoo Finance 原生資料庫回傳英文官方名，導致介面顯示英文而非台股中文。
- **根本原因 (Root Cause)**：
  - 缺乏在地化台股全量中英對照清單，當證交所 MIS 離線或快取回退 Yahoo 時直接採用了英文名稱。
- **修復方案 (Exact Resolution)**：
  - 內建 `taiwan_stocks_dict.json`（收錄 2,408 檔全台股上市/上櫃與 ETF 中文官方全名）。
  - 於 `stock_detector.py`、`quote_service.py`、`pnl_calculator.py`、`database.py` 全面導入 `rectify_stock_name()`。
  - 啟動與載入時自動執行 `auto_heal_all_taiwan_positions()`，全數自動治癒為官方繁體中文。

---

## [V1.2.1.0] - 2026-11-04

### 1. 【嚴重故障排除】熱更新重啟後記憶體版本未生效死循環 (Bytecode Stale Lockout Fix)
- **問題現象 (Symptom)**：
  - 使用者在點擊「立即輕量升級至 V1.2.1.0」並完成重啟後，軟體主畫面依然跳出「`發現新版 V1.2.1.0 (需重啟)`」，更新中心顯示：
    - `記憶體運行版本: V1.2.0.0 (需重啟更新介面)`
    - `磁碟已安裝版本: V1.2.1.0 (新版待生效)`
  - 重複重啟多次依然陷入死循環，新功能介面無法載入。
- **根本原因 (Root Cause)**：
  - 桌面版 `Stock_Portfolio_Tracker.exe` 執行時，依賴 `app_core.pkg` (Python 位元組核心封裝包) 載入業務邏輯。
  - 在發布流水線 (`package_release.py`) 執行 `step_3_compile_bytecode()` 時：
    1. `build_pkg.py` 設有無主控台語法安全守門員 (`test_windowed_stdio_safety.py`)，因 `tests/test_query_0050.py` 存在未防護之 `sys.stdout.reconfigure()` 而攔截報錯。
    2. 但 `build_pkg.py` 未宣告 `sys.exit(1)`，直譯器以 Exit Code 0 退出；且 `package_release.py` 在編譯前未清理磁碟上舊的 `app_core.pkg`。
    3. 流水線誤將舊版 `app_core.pkg` (內部 `updater.pyc` 為 `V1.2.0.0`) 壓入 `patch_V1.2.1.0.zip`。
    4. 使用者更新後，磁碟 `version.json` 為 `V1.2.1.0`，但啟動時載入的 `app_core.pkg` 核心模組永遠回傳 `V1.2.0.0`，造成死循環。
- **永久防禦與三重防護閘門 (Permanent 3-Layer Defense Gate)**：
  1. **【語法修復】**：修正 `tests/test_query_0050.py` 之 `sys.stdout` 雙保險防護，AST 靜態掃描 100% 綠燈。
  2. **【物理清舊與非零退出碼】**：
     - `build_pkg.py` 宣告 `sys.exit(0 if success else 1)`，失敗必定中斷流程。
     - `package_release.py` 在執行 `step_3` 前，強制物理刪除既有 `app_core.pkg`，杜絕任何幽靈舊檔混入。
  3. **【位元組版號強一致性閉鎖驗證 (Bytecode Manifest Consistency Lockout)】**：
     - 在 `package_release.py` 新增二進位位元組檢查門禁：直接解開 `app_core.pkg` 並反序列化 `updater.pyc`，透過 `marshal` 讀取 Python 位元組常數，強制斷言 `compiled_version == target_version`！
     - 若內部版號與目標版本不符，**立即拋出致命例外並熔斷停止打包**，物理保證絕無可能產出版號不一致的補丁包。

---

### 2. 【多設備雲端智慧雙向合併與衝突決策】
- **背景自動同步徹底停用**：
  - `is_auto_sync_enabled() -> False`，全面移除未經授權的背景定時上傳與靜默覆蓋。
- **會話異動追蹤與關閉前密碼核實**：
  - 僅在當次會話有增刪改持股時，於關閉前彈出專屬視窗核實雲端主密碼。
- **差異比對與四大決策入口 (`SyncConflictDialog`)**：
  - 精確表格化比對「雲端獨有」、「本機獨有」與「內容差異」。
  - 提供四大明確決策：
    1. 【智慧雙向合併 (兩端兼得)】：聯集合併兩台電腦的新增標的與買入批次重算均價，0 資料遺失。
    2. 【以本機為主 (覆蓋雲端)】：本機覆蓋雲端。
    3. 【以雲端為主 (覆蓋本機)】：雲端還原本機。
    4. 【取消】：不上傳。
- **開機零連線**：啟動 100% 純離線毫秒級秒開。
- **Rule 9 GDI+ 零 Emoji 達標**：全面清除對話框與按鈕中多位元組 Emoji 符號，防止 WinForms / Tkinter 裁切與字型崩潰。
