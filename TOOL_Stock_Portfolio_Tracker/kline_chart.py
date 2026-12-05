# -*- coding: utf-8 -*-
import tkinter as tk
from tkinter import ttk
from typing import List, Dict, Any, Optional

try:
    from ai_dashboard_service import compute_technical_indicators, detect_kline_patterns
except Exception:
    compute_technical_indicators = None
    detect_kline_patterns = None


class KLineChartCanvas(tk.Frame):
    """
    純 Tkinter Canvas 打造的高效互動式專業 K 線工作台元件
    包含:
    - K 線蠟燭圖、MA5 / MA20 / MA60 均線
    - 成交量柱狀圖 + 可切換 KD(9,3,3) 副圖
    - 自動型態標註: 跳空缺口、錘子線、晨星、夜星、三角收斂、多頭／空頭旗形
    - 十字游標互動與懸停詳情
    """

    def __init__(
        self,
        parent,
        records: List[Dict[str, Any]],
        symbol: str,
        name: str,
        show_patterns: bool = True,
        show_kd: bool = True,
        show_ma60: bool = True,
        volume_in_lots: bool = False,
        **kwargs,
    ):
        super().__init__(parent, bg="#181820", **kwargs)
        self.raw_records = list(records or [])
        self.symbol = symbol
        self.name = name
        self.volume_in_lots = volume_in_lots

        self.candle_width = 8
        self.candle_gap = 4
        self.padding_left = 15
        self.padding_right = 78
        self.padding_top = 28
        self.padding_bottom = 24
        self.vol_height_ratio = 0.18
        self.kd_height_ratio = 0.18

        # 配色方案
        self.c_bg = "#181820"
        self.c_grid = "#282835"
        self.c_text = "#9090a0"
        self.c_up = "#ff4d4f"     # 紅漲
        self.c_down = "#52c41a"   # 綠跌
        self.c_flat = "#cccccc"
        self.c_ma5 = "#fadb14"    # 黃色 MA5
        self.c_ma20 = "#b37feb"   # 紫色 MA20
        self.c_ma60 = "#38bdf8"   # 藍色 MA60
        self.c_k = "#facc15"      # K 線
        self.c_d = "#f472b6"      # D 線
        self.c_crosshair = "#597ef7"

        self.var_show_patterns = tk.BooleanVar(value=show_patterns)
        self.var_show_kd = tk.BooleanVar(value=show_kd)
        self.var_show_ma60 = tk.BooleanVar(value=show_ma60)

        # 頂部即時懸停行情資訊列 + 指標開關
        self.header_frame = tk.Frame(self, bg="#20202a", height=32)
        self.header_frame.pack(fill=tk.X, side=tk.TOP)

        self.info_lbl = tk.Label(
            self.header_frame, text="", bg="#20202a", fg="#ffffff",
            font=("Consolas", 9), anchor="w"
        )
        self.info_lbl.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=8, pady=4)

        ctrl_box = tk.Frame(self.header_frame, bg="#20202a")
        ctrl_box.pack(side=tk.RIGHT, padx=6)
        for text, var in (
            ("MA60", self.var_show_ma60),
            ("KD副圖", self.var_show_kd),
            ("型態標註", self.var_show_patterns),
        ):
            tk.Checkbutton(
                ctrl_box, text=text, variable=var, command=self.redraw,
                bg="#20202a", fg="#cbd5e1", selectcolor="#111827",
                activebackground="#20202a", activeforeground="#38bdf8",
                font=("Microsoft JhengHei UI", 8), cursor="hand2"
            ).pack(side=tk.LEFT, padx=3)

        # 畫布
        self.canvas = tk.Canvas(self, bg=self.c_bg, highlightthickness=0)
        self.canvas.pack(fill=tk.BOTH, expand=True)

        self.canvas.bind("<Configure>", self._on_resize)
        self.canvas.bind("<Motion>", self._on_mouse_move)
        self.canvas.bind("<Leave>", self._on_mouse_leave)

        self.visible_records: List[Dict[str, Any]] = []
        self.patterns_by_date: Dict[str, List[Dict[str, Any]]] = {}
        self.pattern_result: Dict[str, Any] = {"markers": [], "channels": []}
        self.bar_coords: List[Dict[str, Any]] = []

        self.calc_indicators()
        self.set_display_days(60)

    def update_data(self, records: List[Dict[str, Any]], symbol: str, name: str, days: int = 60, volume_in_lots: Optional[bool] = None):
        """動態更新標的資料並重繪"""
        self.raw_records = list(records or [])
        self.symbol = symbol
        self.name = name
        if volume_in_lots is not None:
            self.volume_in_lots = volume_in_lots
        self.calc_indicators()
        self.set_display_days(days)

    def calc_indicators(self):
        """計算 MA5 / MA20 / MA60 / KD(9,3,3) / RSI(14) 與 K 線型態"""
        if not self.raw_records:
            self.pattern_result = {"markers": [], "channels": []}
            self.patterns_by_date = {}
            return

        if compute_technical_indicators is not None:
            self.raw_records = compute_technical_indicators(self.raw_records)
        else:
            closes = [r["close"] for r in self.raw_records]
            for i, r in enumerate(self.raw_records):
                r["ma5"] = sum(closes[i - 4:i + 1]) / 5.0 if i >= 4 else None
                r["ma20"] = sum(closes[i - 19:i + 1]) / 20.0 if i >= 19 else None
                r["ma60"] = sum(closes[i - 59:i + 1]) / 60.0 if i >= 59 else None

        if detect_kline_patterns is not None:
            self.pattern_result = detect_kline_patterns(self.raw_records)
        else:
            self.pattern_result = {"markers": [], "channels": []}

        self.patterns_by_date = {}
        for m in self.pattern_result.get("markers", []):
            self.patterns_by_date.setdefault(m["date"], []).append(m)

    def set_display_days(self, days: int):
        """設定可視天數 (例如 30, 60, 120, 250)"""
        if days <= 0 or days >= len(self.raw_records):
            self.visible_records = list(self.raw_records)
        else:
            self.visible_records = list(self.raw_records[-days:])
        self.redraw()

    def _on_resize(self, event):
        self.redraw()

    def redraw(self):
        """重新繪製完整 K 線、均線、型態標註、成交量與 KD 副圖"""
        self.canvas.delete("all")
        if not self.visible_records:
            w = self.canvas.winfo_width() or 800
            h = self.canvas.winfo_height() or 460
            self.canvas.create_text(
                w // 2, h // 2,
                text="暫無歷史 K 線資料，請點擊【盤後更新】或輸入台股代號查詢",
                fill="#a0a0b0", font=("Microsoft JhengHei UI", 11)
            )
            return

        w = self.canvas.winfo_width()
        h = self.canvas.winfo_height()
        if w < 120 or h < 120:
            return

        show_kd = bool(self.var_show_kd.get())
        show_ma60 = bool(self.var_show_ma60.get())
        show_patterns = bool(self.var_show_patterns.get())

        chart_w = w - self.padding_left - self.padding_right
        total_h = h - self.padding_top - self.padding_bottom

        gap = 14
        if show_kd:
            vol_h = total_h * self.vol_height_ratio
            kd_h = total_h * self.kd_height_ratio
            k_h = max(60.0, total_h - vol_h - kd_h - gap * 2)
            k_top = self.padding_top
            k_bottom = k_top + k_h
            vol_top = k_bottom + gap
            vol_bottom = vol_top + vol_h
            kd_top = vol_bottom + gap
            kd_bottom = kd_top + kd_h
        else:
            vol_h = total_h * 0.24
            k_h = max(60.0, total_h - vol_h - gap)
            k_top = self.padding_top
            k_bottom = k_top + k_h
            vol_top = k_bottom + gap
            vol_bottom = vol_top + vol_h
            kd_top = kd_bottom = vol_bottom

        n = len(self.visible_records)
        slot_w = chart_w / n
        self.candle_width = max(2.5, slot_w * 0.68)
        self.candle_gap = slot_w * 0.32

        highs = [float(r["high"]) for r in self.visible_records]
        lows = [float(r["low"]) for r in self.visible_records]
        max_p = max(highs)
        min_p = min(lows)
        p_range = max_p - min_p if max_p != min_p else 1.0
        margin_p = p_range * 0.08
        max_p += margin_p
        min_p = max(0.0, min_p - margin_p)
        p_range = max(max_p - min_p, 1e-6)

        vols = [float(r.get("volume", 0)) for r in self.visible_records]
        max_v = max(vols) if vols and max(vols) > 0 else 1.0

        def p_to_y(price):
            return k_bottom - ((price - min_p) / p_range) * k_h

        def v_to_y(volume):
            return vol_bottom - (volume / max_v) * vol_h

        def kd_to_y(val):
            return kd_bottom - (max(0.0, min(100.0, val)) / 100.0) * (kd_bottom - kd_top)

        # 1. 水平價格網格
        grid_steps = 4
        for i in range(grid_steps + 1):
            val = min_p + (p_range / grid_steps) * i
            y = p_to_y(val)
            self.canvas.create_line(self.padding_left, y, w - self.padding_right, y, fill=self.c_grid, dash=(2, 4))
            self.canvas.create_text(w - self.padding_right + 6, y, text=f"{val:,.1f}", fill=self.c_text, anchor="w", font=("Consolas", 8))

        # 成交量網格
        self.canvas.create_line(self.padding_left, vol_top, w - self.padding_right, vol_top, fill=self.c_grid, dash=(2, 4))
        vol_disp = int(max_v) if self.volume_in_lots else int(max_v / 1000)
        self.canvas.create_text(w - self.padding_right + 6, vol_top + 4, text=f"{vol_disp:,}張", fill=self.c_text, anchor="w", font=("Consolas", 8))

        # 2. K 棒、成交量與均線
        self.bar_coords = []
        date_to_vis_idx: Dict[str, int] = {}
        ma5_pts, ma20_pts, ma60_pts = [], [], []
        k_pts, d_pts = [], []

        highest_idx = 0
        lowest_idx = 0

        for i, r in enumerate(self.visible_records):
            date_to_vis_idx[r["date"]] = i
            center_x = self.padding_left + i * slot_w + slot_w / 2.0
            o, h_p, l_p, c, v = float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"]), float(r.get("volume", 0))

            if h_p > float(self.visible_records[highest_idx]["high"]):
                highest_idx = i
            if l_p < float(self.visible_records[lowest_idx]["low"]):
                lowest_idx = i

            y_o, y_c, y_h, y_l, y_v = p_to_y(o), p_to_y(c), p_to_y(h_p), p_to_y(l_p), v_to_y(v)
            color = self.c_up if c >= o else self.c_down

            self.canvas.create_line(center_x, y_h, center_x, y_l, fill=color, width=1)
            half_w = self.candle_width / 2.0
            top_y, bot_y = min(y_o, y_c), max(y_o, y_c)
            if bot_y - top_y < 1.0:
                bot_y = top_y + 1.0
            self.canvas.create_rectangle(center_x - half_w, top_y, center_x + half_w, bot_y, fill=color, outline=color)
            self.canvas.create_rectangle(center_x - half_w, y_v, center_x + half_w, vol_bottom, fill=color, outline=color)

            if r.get("ma5") is not None:
                ma5_pts.append((center_x, p_to_y(float(r["ma5"]))))
            if r.get("ma20") is not None:
                ma20_pts.append((center_x, p_to_y(float(r["ma20"]))))
            if show_ma60 and r.get("ma60") is not None:
                ma60_pts.append((center_x, p_to_y(float(r["ma60"]))))

            if show_kd and r.get("k9") is not None and r.get("d9") is not None:
                k_pts.append((center_x, kd_to_y(float(r["k9"]))))
                d_pts.append((center_x, kd_to_y(float(r["d9"]))))

            self.bar_coords.append({"x": center_x, "record": r, "index": i, "y_c": y_c})

            date_interval = max(5, n // 8)
            if i % date_interval == 0 or i == n - 1:
                self.canvas.create_text(center_x, h - self.padding_bottom + 9, text=r["date"][5:], fill=self.c_text, font=("Consolas", 8))

        # 均線折線
        for pts, col in ((ma5_pts, self.c_ma5), (ma20_pts, self.c_ma20), (ma60_pts, self.c_ma60)):
            if len(pts) > 1:
                flat = [coord for pt in pts for coord in pt]
                self.canvas.create_line(*flat, fill=col, width=1.4)

        # 3. 幾何型態通道 (三角收斂 / 多頭旗形 / 空頭旗形)
        if show_patterns and self.pattern_result.get("channels"):
            raw_len = len(self.raw_records)
            vis_offset = raw_len - n
            for ch in self.pattern_result["channels"]:
                s_idx = ch["start_idx"] - vis_offset
                e_idx = ch["end_idx"] - vis_offset
                if e_idx < 0 or s_idx >= n:
                    continue
                s_idx = max(0, s_idx)
                e_idx = min(n - 1, e_idx)
                x1 = self.bar_coords[s_idx]["x"]
                x2 = self.bar_coords[e_idx]["x"]
                col = "#38bdf8" if ch["type"] == "TRIANGLE" else ("#f97316" if ch["direction"] == "bull" else "#a855f7")
                u1, u2 = ch["upper"]
                l1, l2 = ch["lower"]
                self.canvas.create_line(x1, p_to_y(u1), x2, p_to_y(u2), fill=col, width=1.6, dash=(5, 3))
                self.canvas.create_line(x1, p_to_y(l1), x2, p_to_y(l2), fill=col, width=1.6, dash=(5, 3))
                self.canvas.create_text(
                    (x1 + x2) / 2.0, min(p_to_y(u1), p_to_y(u2)) - 10,
                    text=f"[{ch['label']}]", fill=col, font=("Microsoft JhengHei UI", 8, "bold")
                )

        # 4. 單／多 K 型態標記 (跳空 / 錘子 / 晨星 / 夜星)
        if show_patterns:
            for r in self.visible_records:
                ms = self.patterns_by_date.get(r["date"])
                if not ms:
                    continue
                vis_i = date_to_vis_idx.get(r["date"])
                if vis_i is None:
                    continue
                bx = self.bar_coords[vis_i]["x"]
                # 避免同一根 K 棒多標籤重疊
                for offset_k, m in enumerate(ms[:2]):
                    is_bull = m["direction"] == "bull"
                    tag_col = "#fbbf24" if is_bull else "#c084fc"
                    if is_bull:
                        ty = min(k_bottom - 8, p_to_y(float(r["low"])) + 12 + offset_k * 12)
                    else:
                        ty = max(k_top + 8, p_to_y(float(r["high"])) - 12 - offset_k * 12)
                    self.canvas.create_text(
                        bx, ty, text=m["label"], fill=tag_col,
                        font=("Microsoft JhengHei UI", 7, "bold")
                    )

        # 5. 最高點 / 最低點標示
        if self.bar_coords:
            h_pt = self.bar_coords[highest_idx]
            l_pt = self.bar_coords[lowest_idx]
            self.canvas.create_text(
                h_pt["x"], max(k_top + 8, p_to_y(float(h_pt["record"]["high"])) - 10),
                text=f"▲ {float(h_pt['record']['high']):.2f}", fill="#ff7875", font=("Consolas", 8, "bold")
            )
            self.canvas.create_text(
                l_pt["x"], min(k_bottom - 8, p_to_y(float(l_pt["record"]["low"])) + 10),
                text=f"▼ {float(l_pt['record']['low']):.2f}", fill="#95de64", font=("Consolas", 8, "bold")
            )

        # 6. KD(9,3,3) 副圖
        if show_kd:
            self.canvas.create_line(self.padding_left, kd_top, w - self.padding_right, kd_top, fill=self.c_grid)
            for lvl in (20, 50, 80):
                ly = kd_to_y(lvl)
                self.canvas.create_line(self.padding_left, ly, w - self.padding_right, ly, fill=self.c_grid, dash=(2, 4))
                self.canvas.create_text(w - self.padding_right + 6, ly, text=f"KD {lvl}", fill=self.c_text, anchor="w", font=("Consolas", 7))
            if len(k_pts) > 1:
                self.canvas.create_line(*[c for pt in k_pts for c in pt], fill=self.c_k, width=1.4)
            if len(d_pts) > 1:
                self.canvas.create_line(*[c for pt in d_pts for c in pt], fill=self.c_d, width=1.4)

        if self.bar_coords:
            self._update_header_info(self.bar_coords[-1]["record"])

    def _update_header_info(self, r: Dict[str, Any]):
        """更新頂部資訊標籤（含 KD 與當日型態）"""
        c, o, h, l = float(r["close"]), float(r["open"]), float(r["high"]), float(r["low"])
        v = int(r.get("volume", 0))
        vol_str = f"{v:,}張" if self.volume_in_lots else (f"{v // 1000:,}張" if v >= 1000 else f"{v:,}股")
        chg = c - o
        chg_pct = (chg / o * 100.0) if o > 0 else 0.0
        chg_sign = "+" if chg > 0 else ""

        ma5_s = f"MA5:{r['ma5']:.1f}" if r.get("ma5") is not None else "MA5:--"
        ma20_s = f"MA20:{r['ma20']:.1f}" if r.get("ma20") is not None else "MA20:--"
        kd_s = f"K:{r['k9']:.1f} D:{r['d9']:.1f}" if (r.get("k9") is not None and r.get("d9") is not None) else "KD:--"
        pats = self.patterns_by_date.get(r["date"], [])
        pat_s = f" | 型態:{','.join(m['label'] for m in pats)}" if pats else ""

        info_text = (
            f"[{self.symbol} {self.name}] {r['date']}  "
            f"O:{o:.2f} H:{h:.2f} L:{l:.2f} C:{c:.2f} ({chg_sign}{chg_pct:.2f}%)  "
            f"量:{vol_str} | {ma5_s} {ma20_s} | {kd_s}{pat_s}"
        )
        self.info_lbl.configure(text=info_text, foreground="#ffffff")

    def _on_mouse_move(self, event):
        if not self.bar_coords:
            return
        w = self.canvas.winfo_width()
        h = self.canvas.winfo_height()
        closest_bar = min(self.bar_coords, key=lambda b: abs(b["x"] - event.x))
        bx = closest_bar["x"]

        self.canvas.delete("crosshair")
        self.canvas.create_line(bx, self.padding_top, bx, h - self.padding_bottom, fill=self.c_crosshair, dash=(3, 3), tags="crosshair")
        if self.padding_top <= event.y <= h - self.padding_bottom:
            self.canvas.create_line(self.padding_left, event.y, w - self.padding_right, event.y, fill=self.c_crosshair, dash=(3, 3), tags="crosshair")

        self._update_header_info(closest_bar["record"])

    def _on_mouse_leave(self, event):
        self.canvas.delete("crosshair")
        if self.bar_coords:
            self._update_header_info(self.bar_coords[-1]["record"])
