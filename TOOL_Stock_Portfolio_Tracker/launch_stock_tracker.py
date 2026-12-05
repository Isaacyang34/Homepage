#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys
import os
import webbrowser
import http.server
import socketserver
from pathlib import Path

if sys.platform == 'win32' and sys.stdout is not None and hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass

PORT = 8899
WEB_DIR = Path(__file__).resolve().parent / "web"

class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(WEB_DIR), **kwargs)
    def log_message(self, format, *args):
        pass

def main():
    os.chdir(str(WEB_DIR))
    url = f"http://localhost:{PORT}/index.html"
    print("=" * 60)
    print(f"[啟動成功] 台股投資組合戰情室本機伺服器已就緒")
    print(f"網址: {url}")
    print("正在自動於瀏覽器開啟驗證頁面...")
    print("提示: 進入頁面後切換至「市場戰情室」，點擊任一表頭欄位即可切換遞增/遞減排序！")
    print("=" * 60)
    
    webbrowser.open(url)
    
    with socketserver.TCPServer(("", PORT), QuietHandler) as httpd:
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\n伺服器已停止。")

if __name__ == "__main__":
    main()
