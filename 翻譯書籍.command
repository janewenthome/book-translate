#!/bin/bash
# ──────────────────────────────────────────────
# 📚 Kindle 書籍翻譯工具 - 雙擊啟動
# ──────────────────────────────────────────────

# 切換到腳本所在目錄
cd "$(dirname "$0")"

echo ""
echo "📚 Kindle 書籍翻譯工具 - 啟動中..."
echo ""

# 首次使用時建立虛擬環境
if [ ! -d ".venv" ]; then
    echo "🔧 首次使用，正在建立 Python 環境..."
    python3 -m venv .venv
    source .venv/bin/activate
    pip install -r requirements.txt
    echo ""
    echo "✅ 環境建立完成！"
    echo ""
else
    source .venv/bin/activate
fi

# 執行翻譯程式
python3 translate_book.py "$@"

# 等待使用者按鍵結束
echo ""
echo "按任意鍵關閉此視窗..."
read -n 1
