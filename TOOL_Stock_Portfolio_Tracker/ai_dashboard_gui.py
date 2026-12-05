# -*- coding: utf-8 -*-
"""
Stock Portfolio Tracker - 量化戰情室主分頁介面 (ai_dashboard_gui.py)
整合至 main_gui.py 第 4 主分頁 [量化戰情室]，包含 4 個可驗證實戰子分頁：
1. [K線工作台與雙股對比] (升級版 K 線型態標註 + 基準 100 歸一化走勢 + 六維雷達圖 + 指標對照)
2. [條件選股] (KD 黃金交叉 / 低檔 KD 金叉 / 站上 MA20 / 多頭型態掃描)
3. [策略回測] (防未來函數次日開盤撮合 + 台股真實稅費 + 淨值曲線 + 逐筆明細)
4. [籌碼與新聞情緒] (FinMind 三大法人/融資券 + Google News RSS 財經情緒計分)
"""
import os
import sys
import math
import threading
import tkinter as tk
from tkinter import ttk, messagebox
from typing import Dict, List, Any, Optional, Callable


def _ask_save_file_safe(title: str, default_ext: str, initial_file: str, filetypes) -> Optional[str]:
    """安全取得儲存路徑：優先使用 tkinter.filedialog；若舊版凍結 EXE 未封裝 filedialog 則自動存至 reports/"""
    try:
        from tkinter import filedialog
        return filedialog.asksaveasfilename(
            title=title,
            defaultextension=default_ext,
            initialfile=initial_file,
            filetypes=filetypes,
        )
    except Exception:
        base_dir = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
        if os.path.basename(base_dir).lower() == "modules":
            base_dir = os.path.dirname(base_dir)
        out_dir = os.path.join(base_dir, "reports")
        os.makedirs(out_dir, exist_ok=True)
        return os.path.join(out_dir, initial_file)

from kline_chart import KLineChartCanvas
from ai_dashboard_service import (
    DEFAULT_SCAN_POOL,
    SCREENER_RULES,
    BACKTEST_STRATEGIES,
    MarketDataProvider,
    compute_technical_indicators,
    detect_kline_patterns,
    compute_six_dim_score,
    compare_two_stocks,
    screen_stocks_by_condition,
    run_strategy_backtest,
    fetch_news_sentiment,
    export_records_to_csv,
    export_offline_html_report,
    normalize_tw_code,
    resolve_stock_name,
)

try:
    from ranking_service import MarketRankingService
except Exception:
    MarketRankingService = None


class AIDashboardFrame(tk.Frame):
    """主視窗第 4 分頁：量化戰情室"""

    def __init__(
        self,
        parent,
        get_positions_callback: Callable[[], List[Dict[str, Any]]],
        on_add_position_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ):
        super().__init__(parent, bg="#181820")
        self.get_positions_callback = get_positions_callback
        self.on_add_position_callback = on_add_position_callback

        self.current_sub_tab = "workbench"
        self.finmind_token_var = tk.StringVar(value="")

        # Workbench state
        self.sym_a_var = tk.StringVar(value="2330")
        self.sym_b_var = tk.StringVar(value="2454")
        self.days_var = tk.IntVar(value=120)
        self.last_compare_data: Optional[Dict[str, Any]] = None
        self.last_news_data: Optional[Dict[str, Any]] = None
        self.last_backtest_data: Optional[Dict[str, Any]] = None
        self._has_loaded_initial = False

        self.build_ui()

    def _get_market_lookup(self) -> Dict[str, Dict[str, Any]]:
        """嘗試從現有 MarketRankingService 快取讀取基本面數值以補強六維評分"""
        lookup: Dict[str, Dict[str, Any]] = {}
        if MarketRankingService is None:
            return lookup
        try:
            cache = MarketRankingService.load_cache(allow_stale=True)
            items = (cache or {}).get("items", []) if isinstance(cache, dict) else []
            for it in items:
                code = normalize_tw_code(it.get("symbol", ""))
                if code:
                    lookup[code] = it
        except Exception:
            pass
        return lookup

    def on_tab_activated(self):
        """當使用者切換到此主分頁時，若尚未載入過則自動帶入首檔持股"""
        if not self._has_loaded_initial:
            self._has_loaded_initial = True
            try:
                pos = self.get_positions_callback() or []
                tw_codes = [normalize_tw_code(p.get("symbol", "")) for p in pos if normalize_tw_code(p.get("symbol", "")).isdigit()]
                if tw_codes:
                    self.sym_a_var.set(tw_codes[0])
                    if len(tw_codes) >= 2:
                        self.sym_b_var.set(tw_codes[1])
            except Exception:
                pass

    # =================================================================
    # 主骨架與子分頁列
    # =================================================================

    def build_ui(self):
        sub_bar = tk.Frame(self, bg="#13131a", height=38)
        sub_bar.pack(fill=tk.X, side=tk.TOP, padx=10, pady=(6, 4))

        self.sub_buttons: Dict[str, tk.Button] = {}
        tabs = [
            ("workbench", "[K線工作台與雙股對比]"),
            ("screener", "[條件選股]"),
            ("backtest", "[策略回測]"),
            ("chips_news", "[籌碼與新聞情緒]"),
        ]
        for tid, label in tabs:
            btn = tk.Button(
                sub_bar, text=label,
                font=("Microsoft JhengHei UI", 9, "bold"),
                bg="#181822", fg="#9090a0", activebackground="#2a2a3c", activeforeground="#ffffff",
                relief=tk.FLAT, padx=12, pady=4, cursor="hand2",
                command=lambda t=tid: self.switch_sub_tab(t)
            )
            btn.pack(side=tk.LEFT, padx=(0, 6))
            self.sub_buttons[tid] = btn

        # 右側可選 FinMind Token 輸入（免填也能用免費額度）
        tok_box = tk.Frame(sub_bar, bg="#13131a")
        tok_box.pack(side=tk.RIGHT)
        tk.Label(tok_box, text="FinMind Token(選填):", bg="#13131a", fg="#8b949e", font=("Microsoft JhengHei UI", 8)).pack(side=tk.LEFT, padx=(0, 4))
        tk.Entry(tok_box, textvariable=self.finmind_token_var, width=16, show="*", bg="#20202a", fg="#ffffff", insertbackground="#ffffff", relief=tk.FLAT).pack(side=tk.LEFT)

        self.content_area = tk.Frame(self, bg="#181820")
        self.content_area.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 6))

        self.views: Dict[str, tk.Frame] = {
            "workbench": tk.Frame(self.content_area, bg="#181820"),
            "screener": tk.Frame(self.content_area, bg="#181820"),
            "backtest": tk.Frame(self.content_area, bg="#181820"),
            "chips_news": tk.Frame(self.content_area, bg="#181820"),
        }
        self._build_workbench_view(self.views["workbench"])
        self._build_screener_view(self.views["screener"])
        self._build_backtest_view(self.views["backtest"])
        self._build_chips_news_view(self.views["chips_news"])

        self.switch_sub_tab("workbench")

    def switch_sub_tab(self, tab_id: str):
        self.current_sub_tab = tab_id
        for tid, frame in self.views.items():
            frame.pack_forget()
            self.sub_buttons[tid].config(bg="#181822", fg="#9090a0")
        self.views[tab_id].pack(fill=tk.BOTH, expand=True)
        self.sub_buttons[tab_id].config(bg="#232332", fg="#38bdf8")

    # =================================================================
    # 子分頁 1：K 線工作台與雙股對比
    # =================================================================

    def _build_workbench_view(self, parent: tk.Frame):
        ctrl = tk.Frame(parent, bg="#20202a", pady=6, padx=8)
        ctrl.pack(fill=tk.X, pady=(0, 6))

        tk.Label(ctrl, text="主股代號:", bg="#20202a", fg="#cbd5e1", font=("Microsoft JhengHei UI", 9)).pack(side=tk.LEFT)
        tk.Entry(ctrl, textvariable=self.sym_a_var, width=8, bg="#121420", fg="#ffffff", insertbackground="#ffffff", relief=tk.FLAT, font=("Consolas", 10)).pack(side=tk.LEFT, padx=(4, 10))

        tk.Label(ctrl, text="對比股代號:", bg="#20202a", fg="#cbd5e1", font=("Microsoft JhengHei UI", 9)).pack(side=tk.LEFT)
        tk.Entry(ctrl, textvariable=self.sym_b_var, width=8, bg="#121420", fg="#ffffff", insertbackground="#ffffff", relief=tk.FLAT, font=("Consolas", 10)).pack(side=tk.LEFT, padx=(4, 10))

        tk.Label(ctrl, text="區間:", bg="#20202a", fg="#cbd5e1", font=("Microsoft JhengHei UI", 9)).pack(side=tk.LEFT)
        for d in (60, 120, 250):
            tk.Radiobutton(
                ctrl, text=f"{d}日", variable=self.days_var, value=d,
                bg="#20202a", fg="#e2e8f0", selectcolor="#111827",
                activebackground="#20202a", activeforeground="#38bdf8",
                font=("Microsoft JhengHei UI", 8)
            ).pack(side=tk.LEFT, padx=2)

        self.btn_wb_run = tk.Button(
            ctrl, text="[分析與雙股比對]", command=self.run_workbench_async,
            bg="#2563eb", fg="#ffffff", relief=tk.FLAT, padx=10, pady=2,
            font=("Microsoft JhengHei UI", 9, "bold"), cursor="hand2"
        )
        self.btn_wb_run.pack(side=tk.LEFT, padx=(10, 4))

        tk.Button(
            ctrl, text="[匯出 CSV]", command=self.on_export_csv,
            bg="#334155", fg="#e2e8f0", relief=tk.FLAT, padx=8, pady=2,
            font=("Microsoft JhengHei UI", 8), cursor="hand2"
        ).pack(side=tk.LEFT, padx=3)

        tk.Button(
            ctrl, text="[匯出離線 HTML]", command=self.on_export_html,
            bg="#334155", fg="#e2e8f0", relief=tk.FLAT, padx=8, pady=2,
            font=("Microsoft JhengHei UI", 8), cursor="hand2"
        ).pack(side=tk.LEFT, padx=3)

        self.wb_status_lbl = tk.Label(ctrl, text="請輸入台股代號後點擊【分析與雙股比對】", bg="#20202a", fg="#94a3b8", font=("Microsoft JhengHei UI", 8))
        self.wb_status_lbl.pack(side=tk.RIGHT, padx=6)

        # 上下分隔區：上半部 K 線工作台、下半部 雙股對比三欄看板
        paned = tk.PanedWindow(parent, orient=tk.VERTICAL, bg="#181820", sashwidth=5, sashrelief=tk.FLAT)
        paned.pack(fill=tk.BOTH, expand=True)

        kline_holder = tk.Frame(paned, bg="#181820")
        self.kline_widget = KLineChartCanvas(kline_holder, records=[], symbol="--", name="", volume_in_lots=True)
        self.kline_widget.pack(fill=tk.BOTH, expand=True)
        paned.add(kline_holder, minsize=240, height=340)

        cmp_holder = tk.Frame(paned, bg="#181820")
        cmp_holder.columnconfigure(0, weight=4)
        cmp_holder.columnconfigure(1, weight=3)
        cmp_holder.columnconfigure(2, weight=3)
        cmp_holder.rowconfigure(0, weight=1)

        # 左：基準 100 歸一化走勢 Canvas
        norm_box = tk.Frame(cmp_holder, bg="#1e1e2a", padx=4, pady=4)
        norm_box.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        tk.Label(norm_box, text="雙股相對強弱走勢 (基準=100)", bg="#1e1e2a", fg="#93c5fd", font=("Microsoft JhengHei UI", 9, "bold")).pack(anchor="w")
        self.norm_canvas = tk.Canvas(norm_box, bg="#161622", highlightthickness=0)
        self.norm_canvas.pack(fill=tk.BOTH, expand=True)
        self.norm_canvas.bind("<Configure>", lambda e: self._draw_norm_chart())

        # 中：六維雷達圖 Canvas
        radar_box = tk.Frame(cmp_holder, bg="#1e1e2a", padx=4, pady=4)
        radar_box.grid(row=0, column=1, sticky="nsew", padx=4)
        tk.Label(radar_box, text="六維量化評分雷達圖", bg="#1e1e2a", fg="#93c5fd", font=("Microsoft JhengHei UI", 9, "bold")).pack(anchor="w")
        self.radar_canvas = tk.Canvas(radar_box, bg="#161622", highlightthickness=0)
        self.radar_canvas.pack(fill=tk.BOTH, expand=True)
        self.radar_canvas.bind("<Configure>", lambda e: self._draw_radar_chart())

        # 右：雙股指標對照表
        tbl_box = tk.Frame(cmp_holder, bg="#1e1e2a", padx=4, pady=4)
        tbl_box.grid(row=0, column=2, sticky="nsew", padx=(4, 0))
        tk.Label(tbl_box, text="關鍵指標與評級對照表", bg="#1e1e2a", fg="#93c5fd", font=("Microsoft JhengHei UI", 9, "bold")).pack(anchor="w")
        self.cmp_tree = ttk.Treeview(tbl_box, columns=("metric", "val_a", "val_b"), show="headings", height=8)
        self.cmp_tree.heading("metric", text="項目")
        self.cmp_tree.heading("val_a", text="主股")
        self.cmp_tree.heading("val_b", text="對比股")
        self.cmp_tree.column("metric", width=90, anchor="w")
        self.cmp_tree.column("val_a", width=95, anchor="e")
        self.cmp_tree.column("val_b", width=95, anchor="e")
        self.cmp_tree.pack(fill=tk.BOTH, expand=True)

        paned.add(cmp_holder, minsize=180)

    def run_workbench_async(self):
        sym_a = normalize_tw_code(self.sym_a_var.get())
        sym_b = normalize_tw_code(self.sym_b_var.get())
        if not sym_a:
            messagebox.showwarning("輸入提示", "請輸入主股台股代號（例如 2330）")
            return
        if not sym_b:
            sym_b = "0050"
            self.sym_b_var.set(sym_b)

        days = int(self.days_var.get() or 120)
        token = self.finmind_token_var.get().strip()
        self.btn_wb_run.config(state=tk.DISABLED, text="抓取中...")
        self.wb_status_lbl.config(text=f"正在拉取 {sym_a} 與 {sym_b} 真實行情與籌碼...", fg="#facc15")

        def worker():
            try:
                lookup = self._get_market_lookup()
                res = compare_two_stocks(sym_a, sym_b, days=days, finmind_token=token, market_lookup=lookup)
                self.after(0, lambda: self._on_workbench_done(res, days))
            except Exception as exc:
                self.after(0, lambda e=exc: self._on_workbench_error(str(e)))

        threading.Thread(target=worker, daemon=True).start()

    def _on_workbench_error(self, err_msg: str):
        self.btn_wb_run.config(state=tk.NORMAL, text="[分析與雙股比對]")
        self.wb_status_lbl.config(text=f"載入失敗: {err_msg}", fg="#ff4d4f")

    def _on_workbench_done(self, res: Dict[str, Any], days: int):
        self.btn_wb_run.config(state=tk.NORMAL, text="[分析與雙股比對]")
        self.last_compare_data = res
        a = res["a"]
        b = res["b"]
        recs_a = res.get("records_a", [])

        self.kline_widget.update_data(recs_a, a["symbol"], a["name"], days=days, volume_in_lots=True)
        pats = self.kline_widget.pattern_result
        pat_cnt = len(pats.get("markers", [])) + len(pats.get("channels", []))
        self.wb_status_lbl.config(
            text=f"資料來源: {a.get('source','-')} | 共 {len(recs_a)} 交易日 | 偵測型態 {pat_cnt} 筆",
            fg="#52c41a"
        )

        # 更新對照表
        self.cmp_tree.heading("val_a", text=f"{a['symbol']} {a['name']}")
        self.cmp_tree.heading("val_b", text=f"{b['symbol']} {b['name']}")
        for item in self.cmp_tree.get_children():
            self.cmp_tree.delete(item)

        sa, sb = a["score"], b["score"]
        rows = [
            ("收盤價", f"{a.get('close', 0):.2f}", f"{b.get('close', 0):.2f}"),
            ("今日漲跌%", f"{a.get('chg_pct', 0):+.2f}%", f"{b.get('chg_pct', 0):+.2f}%"),
            ("成交量(張)", f"{a.get('volume', 0):,}", f"{b.get('volume', 0):,}"),
            ("K9 / D9", f"{a.get('k9','-')} / {a.get('d9','-')}", f"{b.get('k9','-')} / {b.get('d9','-')}"),
            ("RSI(14)", f"{a.get('rsi14','-')}", f"{b.get('rsi14','-')}"),
            ("20日年化波動", f"{a.get('vol_20d_ann','-')}%", f"{b.get('vol_20d_ann','-')}%"),
            ("綜合評分", f"{sa.get('total', 0)}", f"{sb.get('total', 0)}"),
            ("總評等級", f"{sa.get('grade', '-')}", f"{sb.get('grade', '-')}"),
            ("多空燈號", f"{sa.get('light', '-')}", f"{sb.get('light', '-')}"),
        ]
        for r in rows:
            self.cmp_tree.insert("", tk.END, values=r)

        self._draw_norm_chart()
        self._draw_radar_chart()

    def _draw_norm_chart(self):
        c = self.norm_canvas
        c.delete("all")
        if not self.last_compare_data or not self.last_compare_data.get("norm_series"):
            return
        w, h = c.winfo_width(), c.winfo_height()
        if w < 100 or h < 80:
            return
        series = self.last_compare_data["norm_series"]
        a_info, b_info = self.last_compare_data["a"], self.last_compare_data["b"]
        pad_l, pad_r, pad_t, pad_b = 14, 48, 22, 20
        vals = [p["a"] for p in series] + [p["b"] for p in series] + [100.0]
        vmin, vmax = min(vals), max(vals)
        vr = max(vmax - vmin, 1.0)
        vmin -= vr * 0.06
        vmax += vr * 0.06
        vr = vmax - vmin

        def x_of(i):
            return pad_l + (i / max(len(series) - 1, 1)) * (w - pad_l - pad_r)

        def y_of(v):
            return h - pad_b - ((v - vmin) / vr) * (h - pad_t - pad_b)

        # 基準 100 線
        y100 = y_of(100.0)
        c.create_line(pad_l, y100, w - pad_r, y100, fill="#334155", dash=(3, 3))
        c.create_text(w - pad_r + 4, y100, text="100", fill="#94a3b8", anchor="w", font=("Consolas", 8))

        pts_a = [coord for i, p in enumerate(series) for coord in (x_of(i), y_of(p["a"]))]
        pts_b = [coord for i, p in enumerate(series) for coord in (x_of(i), y_of(p["b"]))]
        if len(pts_a) >= 4:
            c.create_line(*pts_a, fill="#60a5fa", width=1.8)
        if len(pts_b) >= 4:
            c.create_line(*pts_b, fill="#fb923c", width=1.8)

        # 圖例與末端值
        c.create_text(pad_l + 4, 10, text=f"― {a_info['symbol']} {a_info['name']} ({series[-1]['a']:.1f})", fill="#60a5fa", anchor="w", font=("Microsoft JhengHei UI", 8, "bold"))
        c.create_text(pad_l + 150, 10, text=f"― {b_info['symbol']} {b_info['name']} ({series[-1]['b']:.1f})", fill="#fb923c", anchor="w", font=("Microsoft JhengHei UI", 8, "bold"))

    def _draw_radar_chart(self):
        c = self.radar_canvas
        c.delete("all")
        if not self.last_compare_data:
            return
        w, h = c.winfo_width(), c.winfo_height()
        if w < 100 or h < 100:
            return
        dims_a = self.last_compare_data["a"]["score"].get("dims", {})
        dims_b = self.last_compare_data["b"]["score"].get("dims", {})
        keys = ["趨勢", "動能", "法人", "籌碼", "基本面", "波動"]
        cx, cy = w / 2.0, h / 2.0 + 4
        radius = min(w, h) * 0.34

        # 同心六角網格
        for ring in (0.33, 0.66, 1.0):
            pts = []
            for idx in range(6):
                ang = -math.pi / 2 + idx * (2 * math.pi / 6)
                pts.extend([cx + math.cos(ang) * radius * ring, cy + math.sin(ang) * radius * ring])
            c.create_polygon(*pts, outline="#2d324a", fill="", width=1)

        # 軸線與標籤
        for idx, k in enumerate(keys):
            ang = -math.pi / 2 + idx * (2 * math.pi / 6)
            x2 = cx + math.cos(ang) * radius
            y2 = cy + math.sin(ang) * radius
            c.create_line(cx, cy, x2, y2, fill="#2d324a")
            lx = cx + math.cos(ang) * (radius + 18)
            ly = cy + math.sin(ang) * (radius + 14)
            c.create_text(lx, ly, text=k, fill="#cbd5e1", font=("Microsoft JhengHei UI", 8))

        def _poly(dims_dict, outline_col, stipple_col):
            pts = []
            for idx, k in enumerate(keys):
                val = max(0.0, min(100.0, float(dims_dict.get(k, 50.0)))) / 100.0
                ang = -math.pi / 2 + idx * (2 * math.pi / 6)
                pts.extend([cx + math.cos(ang) * radius * val, cy + math.sin(ang) * radius * val])
            c.create_polygon(*pts, outline=outline_col, fill=stipple_col, stipple="gray25", width=2)

        _poly(dims_a, "#60a5fa", "#3b82f6")
        _poly(dims_b, "#fb923c", "#f97316")

    def on_export_csv(self):
        if not self.last_compare_data or not self.last_compare_data.get("records_a"):
            messagebox.showinfo("提示", "請先執行分析取得歷史資料後再匯出 CSV。")
            return
        sym = self.last_compare_data["a"]["symbol"]
        path = _ask_save_file_safe(
            title="匯出歷史 K 線與指標 CSV",
            default_ext=".csv",
            initial_file=f"{sym}_kline_indicators.csv",
            filetypes=[("CSV Files", "*.csv")]
        )
        if path:
            export_records_to_csv(self.last_compare_data["records_a"], path)
            messagebox.showinfo("匯出完成", f"已匯出原始數據與指標至：\n{path}")

    def on_export_html(self):
        if not self.last_compare_data or not self.last_compare_data.get("records_a"):
            messagebox.showinfo("提示", "請先執行分析後再匯出離線 HTML 報告。")
            return
        a = self.last_compare_data["a"]
        path = _ask_save_file_safe(
            title="匯出離線 HTML 分析報告",
            default_ext=".html",
            initial_file=f"{a['symbol']}_ai_report.html",
            filetypes=[("HTML Files", "*.html")]
        )
        if path:
            export_offline_html_report(
                symbol=a["symbol"],
                name=a["name"],
                ind_records=self.last_compare_data["records_a"],
                patterns=self.kline_widget.pattern_result,
                score_obj=a["score"],
                news_obj=self.last_news_data,
                filepath=path,
            )
            messagebox.showinfo("匯出完成", f"已產出離線 HTML 報告（可用瀏覽器開啟或列印成 PDF）：\n{path}")

    # =================================================================
    # 子分頁 2：條件選股
    # =================================================================

    def _build_screener_view(self, parent: tk.Frame):
        ctrl = tk.Frame(parent, bg="#20202a", pady=6, padx=8)
        ctrl.pack(fill=tk.X, pady=(0, 6))

        tk.Label(ctrl, text="掃描標的池:", bg="#20202a", fg="#cbd5e1", font=("Microsoft JhengHei UI", 9)).pack(side=tk.LEFT)
        self.scr_pool_var = tk.StringVar(value="熱門台股 25 檔")
        ttk.Combobox(
            ctrl, textvariable=self.scr_pool_var, width=15, state="readonly",
            values=["熱門台股 25 檔", "目前持股清單", "自訂股號(逗號分隔)"]
        ).pack(side=tk.LEFT, padx=(4, 8))

        self.scr_custom_var = tk.StringVar(value="2330,2454,2468,2471,2317")
        tk.Entry(ctrl, textvariable=self.scr_custom_var, width=22, bg="#121420", fg="#ffffff", insertbackground="#ffffff", relief=tk.FLAT, font=("Consolas", 9)).pack(side=tk.LEFT, padx=(0, 10))

        tk.Label(ctrl, text="選股條件:", bg="#20202a", fg="#cbd5e1", font=("Microsoft JhengHei UI", 9)).pack(side=tk.LEFT)
        self.scr_rule_label_map = {v: k for k, v in SCREENER_RULES.items()}
        self.scr_rule_var = tk.StringVar(value=SCREENER_RULES["kd_golden_cross"])
        ttk.Combobox(
            ctrl, textvariable=self.scr_rule_var, width=28, state="readonly",
            values=list(SCREENER_RULES.values())
        ).pack(side=tk.LEFT, padx=(4, 8))

        self.btn_scr_run = tk.Button(
            ctrl, text="[開始掃描]", command=self.run_screener_async,
            bg="#2563eb", fg="#ffffff", relief=tk.FLAT, padx=10, pady=2,
            font=("Microsoft JhengHei UI", 9, "bold"), cursor="hand2"
        )
        self.btn_scr_run.pack(side=tk.LEFT, padx=4)

        self.scr_status_lbl = tk.Label(ctrl, text="雙擊結果列可直接載入 K 線工作台", bg="#20202a", fg="#94a3b8", font=("Microsoft JhengHei UI", 8))
        self.scr_status_lbl.pack(side=tk.RIGHT, padx=6)

        cols = ("symbol", "name", "date", "close", "chg_pct", "volume", "k9", "d9", "rsi14", "ma20", "patterns", "reason")
        headers = ("代號", "名稱", "日期", "收盤價", "漲跌%", "量(張)", "K9", "D9", "RSI14", "MA20", "近期型態", "觸發原因")
        widths = (65, 85, 85, 70, 68, 72, 55, 55, 58, 70, 110, 180)
        self.scr_tree = ttk.Treeview(parent, columns=cols, show="headings")
        for c, h, w in zip(cols, headers, widths):
            self.scr_tree.heading(c, text=h)
            self.scr_tree.column(c, width=w, anchor="center" if c in ("symbol", "date") else ("w" if c in ("name", "patterns", "reason") else "e"))
        self.scr_tree.pack(fill=tk.BOTH, expand=True)
        self.scr_tree.bind("<Double-1>", self._on_screener_double_click)

    def run_screener_async(self):
        pool_mode = self.scr_pool_var.get()
        if pool_mode == "目前持股清單":
            pos = self.get_positions_callback() or []
            symbols = [normalize_tw_code(p.get("symbol", "")) for p in pos if normalize_tw_code(p.get("symbol", ""))]
            if not symbols:
                messagebox.showinfo("提示", "目前尚無持股，已改用熱門台股 25 檔掃描。")
                symbols = list(DEFAULT_SCAN_POOL)
        elif pool_mode == "自訂股號(逗號分隔)":
            symbols = [normalize_tw_code(x) for x in self.scr_custom_var.get().replace(" ", ",").split(",") if x.strip()]
        else:
            symbols = list(DEFAULT_SCAN_POOL)

        rule_id = self.scr_rule_label_map.get(self.scr_rule_var.get(), "kd_golden_cross")
        token = self.finmind_token_var.get().strip()
        self.btn_scr_run.config(state=tk.DISABLED, text="掃描中...")

        def progress(idx, total, code):
            self.after(0, lambda i=idx, t=total, c=code: self.scr_status_lbl.config(text=f"掃描中 ({i}/{t}): {c}...", fg="#facc15"))

        def worker():
            try:
                rows = screen_stocks_by_condition(symbols, rule_id=rule_id, finmind_token=token, progress_callback=progress)
                self.after(0, lambda: self._on_screener_done(rows, len(symbols)))
            except Exception as exc:
                self.after(0, lambda e=exc: self._on_screener_error(str(e)))

        threading.Thread(target=worker, daemon=True).start()

    def _on_screener_error(self, msg: str):
        self.btn_scr_run.config(state=tk.NORMAL, text="[開始掃描]")
        self.scr_status_lbl.config(text=f"掃描錯誤: {msg}", fg="#ff4d4f")

    def _on_screener_done(self, rows: List[Dict[str, Any]], scanned_count: int):
        self.btn_scr_run.config(state=tk.NORMAL, text="[開始掃描]")
        for item in self.scr_tree.get_children():
            self.scr_tree.delete(item)
        for r in rows:
            self.scr_tree.insert("", tk.END, values=(
                r["symbol"], r["name"], r["date"], f"{r['close']:.2f}", f"{r['chg_pct']:+.2f}%",
                f"{r['volume']:,}", r["k9"], r["d9"], r["rsi14"], r["ma20"], r["patterns"], r["reason"]
            ))
        self.scr_status_lbl.config(text=f"掃描完成：共檢查 {scanned_count} 檔，符合條件 {len(rows)} 檔", fg="#52c41a")

    def _on_screener_double_click(self, event):
        sel = self.scr_tree.selection()
        if not sel:
            return
        vals = self.scr_tree.item(sel[0], "values")
        if vals:
            self.sym_a_var.set(str(vals[0]))
            self.switch_sub_tab("workbench")
            self.run_workbench_async()

    # =================================================================
    # 子分頁 3：策略回測
    # =================================================================

    def _build_backtest_view(self, parent: tk.Frame):
        ctrl = tk.Frame(parent, bg="#20202a", pady=6, padx=8)
        ctrl.pack(fill=tk.X, pady=(0, 6))

        self.bt_sym_var = tk.StringVar(value="2330")
        self.bt_strat_label_map = {v: k for k, v in BACKTEST_STRATEGIES.items()}
        self.bt_strat_var = tk.StringVar(value=BACKTEST_STRATEGIES["kd_cross"])
        self.bt_cap_var = tk.StringVar(value="1000000")
        self.bt_disc_var = tk.StringVar(value="0.6")
        self.bt_sl_var = tk.StringVar(value="8")
        self.bt_tp_var = tk.StringVar(value="20")

        tk.Label(ctrl, text="股號:", bg="#20202a", fg="#cbd5e1", font=("Microsoft JhengHei UI", 9)).pack(side=tk.LEFT)
        tk.Entry(ctrl, textvariable=self.bt_sym_var, width=7, bg="#121420", fg="#ffffff", insertbackground="#ffffff", relief=tk.FLAT, font=("Consolas", 9)).pack(side=tk.LEFT, padx=(3, 8))

        tk.Label(ctrl, text="策略:", bg="#20202a", fg="#cbd5e1", font=("Microsoft JhengHei UI", 9)).pack(side=tk.LEFT)
        ttk.Combobox(ctrl, textvariable=self.bt_strat_var, width=28, state="readonly", values=list(BACKTEST_STRATEGIES.values())).pack(side=tk.LEFT, padx=(3, 8))

        for lbl, var, w in (("資金:", self.bt_cap_var, 9), ("折數:", self.bt_disc_var, 4), ("停損%:", self.bt_sl_var, 4), ("停利%:", self.bt_tp_var, 4)):
            tk.Label(ctrl, text=lbl, bg="#20202a", fg="#cbd5e1", font=("Microsoft JhengHei UI", 8)).pack(side=tk.LEFT)
            tk.Entry(ctrl, textvariable=var, width=w, bg="#121420", fg="#ffffff", insertbackground="#ffffff", relief=tk.FLAT, font=("Consolas", 9)).pack(side=tk.LEFT, padx=(2, 6))

        self.btn_bt_run = tk.Button(
            ctrl, text="[執行回測]", command=self.run_backtest_async,
            bg="#2563eb", fg="#ffffff", relief=tk.FLAT, padx=10, pady=2,
            font=("Microsoft JhengHei UI", 9, "bold"), cursor="hand2"
        )
        self.btn_bt_run.pack(side=tk.LEFT, padx=4)

        tk.Button(
            ctrl, text="[匯出明細 CSV]", command=self.on_export_bt_csv,
            bg="#334155", fg="#e2e8f0", relief=tk.FLAT, padx=8, pady=2,
            font=("Microsoft JhengHei UI", 8), cursor="hand2"
        ).pack(side=tk.LEFT, padx=3)

        # KPI 橫列
        self.bt_kpi_lbl = tk.Label(
            parent, text="回測規則：訊號收盤觸發、次日開盤撮合（防未來函數），自動計入手續費（低消20元）與台股證交稅（一般股0.3% / ETF 0.1%）。",
            bg="#1e1e2a", fg="#93c5fd", font=("Microsoft JhengHei UI", 9), anchor="w", padx=10, pady=6
        )
        self.bt_kpi_lbl.pack(fill=tk.X, pady=(0, 6))

        split = tk.PanedWindow(parent, orient=tk.HORIZONTAL, bg="#181820", sashwidth=5)
        split.pack(fill=tk.BOTH, expand=True)

        # 左：淨值曲線 Canvas
        eq_box = tk.Frame(split, bg="#1e1e2a", padx=4, pady=4)
        tk.Label(eq_box, text="回測淨值曲線 (藍=策略淨值 / 灰虛線=買進持有)", bg="#1e1e2a", fg="#93c5fd", font=("Microsoft JhengHei UI", 9, "bold")).pack(anchor="w")
        self.bt_canvas = tk.Canvas(eq_box, bg="#161622", highlightthickness=0)
        self.bt_canvas.pack(fill=tk.BOTH, expand=True)
        self.bt_canvas.bind("<Configure>", lambda e: self._draw_equity_chart())
        split.add(eq_box, minsize=320, width=480)

        # 右：逐筆交易明細 Treeview
        tr_box = tk.Frame(split, bg="#1e1e2a", padx=4, pady=4)
        tk.Label(tr_box, text="逐筆交易對帳明細", bg="#1e1e2a", fg="#93c5fd", font=("Microsoft JhengHei UI", 9, "bold")).pack(anchor="w")
        cols = ("entry_date", "exit_date", "shares", "entry_price", "exit_price", "fee_tax", "pnl", "pnl_pct", "reason")
        headers = ("買進日", "賣出日", "股數", "買價", "賣價", "稅費", "淨損益", "報酬%", "原因")
        widths = (78, 78, 55, 58, 58, 58, 74, 58, 100)
        self.bt_tree = ttk.Treeview(tr_box, columns=cols, show="headings")
        for c, h, w in zip(cols, headers, widths):
            self.bt_tree.heading(c, text=h)
            self.bt_tree.column(c, width=w, anchor="center" if "date" in c else ("w" if c == "reason" else "e"))
        self.bt_tree.pack(fill=tk.BOTH, expand=True)
        split.add(tr_box, minsize=360)

    def run_backtest_async(self):
        sym = normalize_tw_code(self.bt_sym_var.get())
        if not sym:
            messagebox.showwarning("提示", "請輸入台股代號")
            return
        try:
            cap = float(self.bt_cap_var.get())
            disc = float(self.bt_disc_var.get())
            sl = float(self.bt_sl_var.get())
            tp = float(self.bt_tp_var.get())
        except ValueError:
            messagebox.showwarning("提示", "資金、折數、停損與停利請輸入有效數字")
            return
        strat_id = self.bt_strat_label_map.get(self.bt_strat_var.get(), "kd_cross")
        token = self.finmind_token_var.get().strip()
        self.btn_bt_run.config(state=tk.DISABLED, text="回測中...")

        def worker():
            try:
                data = MarketDataProvider.fetch_daily_ohlcv(sym, days=360, finmind_token=token)
                res = run_strategy_backtest(
                    data["records"], symbol=sym, strategy_id=strat_id,
                    initial_capital=cap, fee_discount=disc, stop_loss_pct=sl, take_profit_pct=tp
                )
                self.after(0, lambda: self._on_backtest_done(res, data["name"]))
            except Exception as exc:
                self.after(0, lambda e=exc: self._on_backtest_error(str(e)))

        threading.Thread(target=worker, daemon=True).start()

    def _on_backtest_error(self, msg: str):
        self.btn_bt_run.config(state=tk.NORMAL, text="[執行回測]")
        self.bt_kpi_lbl.config(text=f"回測失敗: {msg}", fg="#ff4d4f")

    def _on_backtest_done(self, res: Dict[str, Any], name: str):
        self.btn_bt_run.config(state=tk.NORMAL, text="[執行回測]")
        if "error" in res:
            self.bt_kpi_lbl.config(text=res["error"], fg="#ff4d4f")
            return
        self.last_backtest_data = res
        self.bt_kpi_lbl.config(
            text=(
                f"[{res['symbol']} {name}] 總報酬: {res['total_return_pct']:+.2f}% (買進持有 {res['bh_return_pct']:+.2f}%) | "
                f"期末淨值: {res['final_equity']:,.0f} | 最大回撤: -{res['max_drawdown_pct']:.2f}% | "
                f"交易 {res['trade_count']} 筆 | 勝率 {res['win_rate_pct']:.1f}% | 盈虧比 {res['profit_factor']:.2f} | "
                f"累計稅費 {res['total_fees_taxes']:,.0f} 元 (證交稅 {res['tax_rate_pct']}%)"
            ),
            fg="#52c41a" if res["total_return_pct"] >= 0 else "#ff7875"
        )
        for item in self.bt_tree.get_children():
            self.bt_tree.delete(item)
        for t in res["trades"]:
            self.bt_tree.insert("", tk.END, values=(
                t["entry_date"], t["exit_date"], t["shares"], f"{t['entry_price']:.2f}", f"{t['exit_price']:.2f}",
                f"{t['fee_tax']:,.0f}", f"{t['pnl']:+,.0f}", f"{t['pnl_pct']:+.2f}%", t["reason"]
            ))
        self._draw_equity_chart()

    def _draw_equity_chart(self):
        c = self.bt_canvas
        c.delete("all")
        if not self.last_backtest_data or not self.last_backtest_data.get("equity_curve"):
            return
        w, h = c.winfo_width(), c.winfo_height()
        if w < 100 or h < 80:
            return
        eq_list = self.last_backtest_data["equity_curve"]
        pad_l, pad_r, pad_t, pad_b = 14, 65, 18, 22
        vals = [p["equity"] for p in eq_list] + [p["bh_equity"] for p in eq_list]
        vmin, vmax = min(vals), max(vals)
        vr = max(vmax - vmin, 1.0)
        vmin -= vr * 0.05
        vmax += vr * 0.05
        vr = vmax - vmin

        def x_of(i):
            return pad_l + (i / max(len(eq_list) - 1, 1)) * (w - pad_l - pad_r)

        def y_of(v):
            return h - pad_b - ((v - vmin) / vr) * (h - pad_t - pad_b)

        for step in range(4):
            val = vmin + vr * (step / 3.0)
            y = y_of(val)
            c.create_line(pad_l, y, w - pad_r, y, fill="#282835", dash=(2, 4))
            c.create_text(w - pad_r + 5, y, text=f"{val/10000:.1f}萬", fill="#94a3b8", anchor="w", font=("Consolas", 8))

        pts_bh = [coord for i, p in enumerate(eq_list) for coord in (x_of(i), y_of(p["bh_equity"]))]
        pts_eq = [coord for i, p in enumerate(eq_list) for coord in (x_of(i), y_of(p["equity"]))]
        if len(pts_bh) >= 4:
            c.create_line(*pts_bh, fill="#64748b", width=1.4, dash=(4, 3))
        if len(pts_eq) >= 4:
            c.create_line(*pts_eq, fill="#38bdf8", width=2.0)

    def on_export_bt_csv(self):
        if not self.last_backtest_data or not self.last_backtest_data.get("trades"):
            messagebox.showinfo("提示", "目前無回測交易明細可匯出。")
            return
        import csv
        sym = self.last_backtest_data["symbol"]
        path = _ask_save_file_safe(
            title="匯出回測逐筆交易明細 CSV",
            default_ext=".csv",
            initial_file=f"{sym}_backtest_trades.csv",
            filetypes=[("CSV Files", "*.csv")]
        )
        if path:
            cols = ["entry_date", "exit_date", "shares", "entry_price", "exit_price", "fee_tax", "pnl", "pnl_pct", "reason"]
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.DictWriter(f, fieldnames=cols)
                w.writeheader()
                for t in self.last_backtest_data["trades"]:
                    w.writerow(t)
            messagebox.showinfo("匯出完成", f"已匯出逐筆交易明細至：\n{path}")

    # =================================================================
    # 子分頁 4：籌碼與新聞情緒
    # =================================================================

    def _build_chips_news_view(self, parent: tk.Frame):
        ctrl = tk.Frame(parent, bg="#20202a", pady=6, padx=8)
        ctrl.pack(fill=tk.X, pady=(0, 6))

        self.cn_sym_var = tk.StringVar(value="2330")
        tk.Label(ctrl, text="查詢股號:", bg="#20202a", fg="#cbd5e1", font=("Microsoft JhengHei UI", 9)).pack(side=tk.LEFT)
        tk.Entry(ctrl, textvariable=self.cn_sym_var, width=8, bg="#121420", fg="#ffffff", insertbackground="#ffffff", relief=tk.FLAT, font=("Consolas", 10)).pack(side=tk.LEFT, padx=(4, 8))

        self.btn_cn_run = tk.Button(
            ctrl, text="[抓取法人籌碼與新聞情緒]", command=self.run_chips_news_async,
            bg="#2563eb", fg="#ffffff", relief=tk.FLAT, padx=10, pady=2,
            font=("Microsoft JhengHei UI", 9, "bold"), cursor="hand2"
        )
        self.btn_cn_run.pack(side=tk.LEFT, padx=4)

        self.cn_status_lbl = tk.Label(ctrl, text="整合 FinMind 三大法人/融資券 ＋ Google News RSS 即時財經情緒", bg="#20202a", fg="#94a3b8", font=("Microsoft JhengHei UI", 8))
        self.cn_status_lbl.pack(side=tk.RIGHT, padx=6)

        split = tk.PanedWindow(parent, orient=tk.HORIZONTAL, bg="#181820", sashwidth=5)
        split.pack(fill=tk.BOTH, expand=True)

        # 左：法人與融資券籌碼表
        chips_box = tk.Frame(split, bg="#1e1e2a", padx=4, pady=4)
        self.chips_hdr_lbl = tk.Label(chips_box, text="三大法人買賣超(張) 與 融資券變化", bg="#1e1e2a", fg="#93c5fd", font=("Microsoft JhengHei UI", 9, "bold"))
        self.chips_hdr_lbl.pack(anchor="w", pady=(0, 4))

        c_cols = ("date", "foreign", "trust", "dealer", "total", "m_chg", "s_chg")
        c_hdrs = ("日期", "外資", "投信", "自營商", "法人合計", "融資增減", "融券增減")
        c_wids = (82, 68, 62, 62, 72, 68, 68)
        self.chips_tree = ttk.Treeview(chips_box, columns=c_cols, show="headings")
        for c, h, w in zip(c_cols, c_hdrs, c_wids):
            self.chips_tree.heading(c, text=h)
            self.chips_tree.column(c, width=w, anchor="center" if c == "date" else "e")
        self.chips_tree.pack(fill=tk.BOTH, expand=True)
        split.add(chips_box, minsize=360, width=500)

        # 右：新聞情緒分析
        news_box = tk.Frame(split, bg="#1e1e2a", padx=4, pady=4)
        self.news_summary_lbl = tk.Label(news_box, text="新聞情緒總覽：尚未查詢", bg="#1e1e2a", fg="#93c5fd", font=("Microsoft JhengHei UI", 9, "bold"))
        self.news_summary_lbl.pack(anchor="w", pady=(0, 4))

        n_cols = ("label", "score", "hits", "title", "publisher")
        n_hdrs = ("情緒", "分數", "命中關鍵字", "新聞標題", "來源")
        n_wids = (52, 48, 110, 280, 90)
        self.news_tree = ttk.Treeview(news_box, columns=n_cols, show="headings")
        for c, h, w in zip(n_cols, n_hdrs, n_wids):
            self.news_tree.heading(c, text=h)
            self.news_tree.column(c, width=w, anchor="center" if c in ("label", "score") else "w")
        self.news_tree.pack(fill=tk.BOTH, expand=True)
        split.add(news_box, minsize=360)

    def run_chips_news_async(self):
        sym = normalize_tw_code(self.cn_sym_var.get())
        if not sym:
            messagebox.showwarning("提示", "請輸入台股代號")
            return
        token = self.finmind_token_var.get().strip()
        self.btn_cn_run.config(state=tk.DISABLED, text="抓取中...")
        self.cn_status_lbl.config(text=f"正在拉取 {sym} 籌碼與最新財經新聞...", fg="#facc15")

        def worker():
            try:
                chips = MarketDataProvider.fetch_chips_data(sym, days=60, finmind_token=token)
                news = fetch_news_sentiment(sym, limit=15)
                self.after(0, lambda: self._on_chips_news_done(sym, chips, news))
            except Exception as exc:
                self.after(0, lambda e=exc: self._on_chips_news_error(str(e)))

        threading.Thread(target=worker, daemon=True).start()

    def _on_chips_news_error(self, msg: str):
        self.btn_cn_run.config(state=tk.NORMAL, text="[抓取法人籌碼與新聞情緒]")
        self.cn_status_lbl.config(text=f"抓取失敗: {msg}", fg="#ff4d4f")

    def _on_chips_news_done(self, sym: str, chips: Dict[str, Any], news: Dict[str, Any]):
        self.btn_cn_run.config(state=tk.NORMAL, text="[抓取法人籌碼與新聞情緒]")
        self.last_news_data = news
        name = resolve_stock_name(sym)

        # 填籌碼表
        for item in self.chips_tree.get_children():
            self.chips_tree.delete(item)
        inst_map = {r["date"]: r for r in chips.get("institutional", [])}
        marg_map = {r["date"]: r for r in chips.get("margin", [])}
        all_dates = sorted(set(inst_map.keys()) | set(marg_map.keys()), reverse=True)[:35]
        for dt in all_dates:
            ir = inst_map.get(dt, {})
            mr = marg_map.get(dt, {})
            self.chips_tree.insert("", tk.END, values=(
                dt,
                f"{ir['foreign']:+.0f}" if "foreign" in ir else "--",
                f"{ir['trust']:+.0f}" if "trust" in ir else "--",
                f"{ir['dealer']:+.0f}" if "dealer" in ir else "--",
                f"{ir['total']:+.0f}" if "total" in ir else "--",
                f"{mr['margin_change']:+d}" if "margin_change" in mr else "--",
                f"{mr['short_change']:+d}" if "short_change" in mr else "--",
            ))
        self.chips_hdr_lbl.config(text=f"[{sym} {name}] 籌碼明細 ({chips.get('source','-')}, {len(all_dates)} 筆)")

        # 填新聞表
        for item in self.news_tree.get_children():
            self.news_tree.delete(item)
        for it in news.get("items", []):
            self.news_tree.insert("", tk.END, values=(
                it["label"], f"{it['score']:+d}", ",".join(it["hits"]) if it["hits"] else "-",
                it["title"], it["publisher"]
            ))
        self.news_summary_lbl.config(
            text=f"[{sym} {name}] 新聞情緒：{news['overall_label']} (均分 {news['avg_score']:+.1f} | 偏多 {news['pos_count']} / 中立 {news['neu_count']} / 偏空 {news['neg_count']})",
            fg="#52c41a" if news["avg_score"] >= 10 else ("#ff7875" if news["avg_score"] <= -10 else "#93c5fd")
        )
        self.cn_status_lbl.config(text=f"完成：{sym} {name}（新聞來源：{news['source']}）", fg="#52c41a")
