#!/usr/bin/env python3
"""
Kindle 書籍翻譯工具
==================
將 Amazon Kindle 書籍翻譯成台灣繁體中文，並輸出為 Obsidian Markdown 筆記。

流程：
1. 選擇 Kindle 書籍（從 Kindle 資料夾自動偵測，或手動選擇 EPUB）
2. 若為 KFX 格式，自動透過 Calibre 轉換成 EPUB
3. 解析 EPUB 章節
4. 使用 Gemini API 逐章翻譯成台灣繁體中文
5. 輸出為 Obsidian Markdown 筆記（書名/章節 結構）
"""

import os
import sys
import re
import glob
import json
import shutil
import sqlite3
import subprocess
import tempfile
import time
import textwrap
from pathlib import Path
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional, List, Dict

from dotenv import load_dotenv

# ── 載入 .env ──────────────────────────────────────────────────────────────────
load_dotenv(Path(__file__).parent / ".env")

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
OBSIDIAN_VAULT = os.environ.get(
    "OBSIDIAN_VAULT",
    os.path.expanduser(
        "~/Library/Mobile Documents/iCloud~md~obsidian/Documents/Second brain"
    ),
)
OBSIDIAN_FOLDER = os.environ.get("OBSIDIAN_FOLDER", "書籍翻譯")
KINDLE_CONTENT_DIR = os.environ.get(
    "KINDLE_CONTENT_DIR",
    os.path.expanduser(
        "~/Library/Containers/com.amazon.Lassen/Data/Library/eBooks"
    ),
)
CALIBRE_CONVERT = os.environ.get(
    "CALIBRE_CONVERT",
    "/Applications/calibre.app/Contents/MacOS/ebook-convert",
)

SKILL_CONFIG_PATH = os.path.join(
    OBSIDIAN_VAULT, "系統設定", "SKILL_書籍翻譯設定.md"
)


# ── SKILL 設定檔讀取 ──────────────────────────────────────────────────────────

def load_skill_config() -> Dict:
    """從 Obsidian SKILL_書籍翻譯設定.md 讀取翻譯參數"""
    config = {
        "model": "gemini-2.0-flash",
        "prompt": "",
        "obsidian_folder": OBSIDIAN_FOLDER,
        "min_chapter_length": 50,
        "tags": ["書籍翻譯"],
    }

    if not os.path.isfile(SKILL_CONFIG_PATH):
        print(f"  ⚠️  找不到 SKILL 設定檔，使用預設值")
        print(f"     路徑: {SKILL_CONFIG_PATH}")
        return config

    with open(SKILL_CONFIG_PATH, "r", encoding="utf-8") as f:
        content = f.read()

    # 解析所有 ``` 區塊
    import re as _re
    blocks = _re.findall(r"```(\w*)\n(.*?)```", content, _re.DOTALL)

    for lang, body in blocks:
        body = body.strip()
        if lang == "prompt":
            config["prompt"] = body
        elif lang == "" or lang == "yaml":
            # 解析 key: value 格式
            for line in body.split("\n"):
                line = line.strip()
                if line.startswith("- "):
                    # tags 列表項
                    tag = line[2:].strip()
                    if tag and "tags" in config:
                        if isinstance(config["tags"], list) and tag not in config["tags"]:
                            config["tags"].append(tag)
                elif ":" in line and not line.startswith("#"):
                    key, val = line.split(":", 1)
                    key = key.strip()
                    val = val.strip()
                    if key == "model":
                        config["model"] = val
                    elif key == "obsidian_folder":
                        config["obsidian_folder"] = val
                    elif key == "min_chapter_length":
                        try:
                            config["min_chapter_length"] = int(val)
                        except ValueError:
                            pass
                    elif key == "tags":
                        config["tags"] = []  # reset, will be filled by - items

    return config


# ── 資料結構 ───────────────────────────────────────────────────────────────────

@dataclass
class Chapter:
    """一個章節"""
    title: str
    content: str  # 原文段落文字
    translated: str = ""  # 翻譯後的文字
    index: int = 0


@dataclass
class Book:
    """一本書"""
    title: str
    author: str
    chapters: List[Chapter] = field(default_factory=list)
    source_path: str = ""
    asin: str = ""


# ── Kindle 書庫掃描 ───────────────────────────────────────────────────────────

def scan_kindle_books() -> List[Dict]:
    """掃描 Kindle 資料夾，回傳可用書籍清單"""
    books = []
    if not os.path.isdir(KINDLE_CONTENT_DIR):
        return books

    for asin_dir in os.listdir(KINDLE_CONTENT_DIR):
        asin_path = os.path.join(KINDLE_CONTENT_DIR, asin_dir)
        if not os.path.isdir(asin_path) or asin_dir.startswith((".", "com.")):
            continue

        # 找到內部 UUID 子資料夾
        for sub in os.listdir(asin_path):
            sub_path = os.path.join(asin_path, sub)
            manifest = os.path.join(sub_path, "BookManifest.kfx")
            if os.path.isfile(manifest):
                title = _get_book_title_from_manifest(manifest, asin_dir)
                books.append({
                    "asin": asin_dir,
                    "path": sub_path,
                    "manifest": manifest,
                    "title": title,
                })
    return books


def _get_book_title_from_manifest(manifest_path: str, fallback: str) -> str:
    """從 BookManifest.kfx (SQLite) 讀取書名"""
    try:
        conn = sqlite3.connect(manifest_path)
        cur = conn.cursor()
        cur.execute("SELECT ZBOOKID FROM ZKFXBOOKBUNDLEINFO LIMIT 1")
        row = cur.fetchone()
        conn.close()
        if row:
            # ZBOOKID 格式: A:B0GFXKWVBK-0，取 ASIN
            return row[0].split(":")[-1].split("-")[0] if ":" in row[0] else row[0]
    except Exception:
        pass
    return fallback


# ── Calibre 轉換 ──────────────────────────────────────────────────────────────

def check_calibre() -> bool:
    """檢查 Calibre ebook-convert 是否可用"""
    return os.path.isfile(CALIBRE_CONVERT)


def convert_kfx_to_epub(book_dir: str, output_dir: str) -> Optional[str]:
    """
    使用 Calibre 將 KFX 書籍目錄轉換為 EPUB。
    需要預先安裝 KFX Input 和 DeDRM 外掛。
    """
    # 找到 .azw8 檔案（主要內容）
    azw8_files = glob.glob(os.path.join(book_dir, "*.azw8"))
    if not azw8_files:
        print("  ❌ 找不到 .azw8 內容檔案")
        return None

    input_file = azw8_files[0]
    output_file = os.path.join(output_dir, "converted.epub")

    print(f"  📦 正在透過 Calibre 轉換...")
    print(f"     輸入: {os.path.basename(input_file)}")

    try:
        result = subprocess.run(
            [CALIBRE_CONVERT, input_file, output_file],
            capture_output=True,
            text=True,
            timeout=300,
        )
        if result.returncode == 0 and os.path.isfile(output_file):
            print(f"  ✅ 轉換成功！")
            return output_file
        else:
            print(f"  ❌ Calibre 轉換失敗")
            if result.stderr:
                print(f"     錯誤: {result.stderr[:200]}")
            return None
    except subprocess.TimeoutExpired:
        print("  ❌ 轉換逾時（超過 5 分鐘）")
        return None
    except Exception as e:
        print(f"  ❌ 轉換錯誤: {e}")
        return None


# ── EPUB 解析與轉換 ─────────────────────────────────────────────────────────────

def html_to_md(element, list_level=0):
    """將 BeautifulSoup Element 轉換為 Markdown 格式，保留排版與圖片"""
    from bs4 import NavigableString, Tag
    if isinstance(element, NavigableString):
        return str(element).strip('\r\n')

    if not isinstance(element, Tag):
        return ""

    if element.name in ["script", "style", "head", "meta", "link"]:
        return ""

    res = ""
    if element.name == "ul":
        for li in element.find_all("li", recursive=False):
            res += "  " * list_level + "- " + html_to_md(li, list_level + 1).strip() + "\n"
        return res + "\n"
    elif element.name == "ol":
        for i, li in enumerate(element.find_all("li", recursive=False)):
            res += "  " * list_level + f"{i+1}. " + html_to_md(li, list_level + 1).strip() + "\n"
        return res + "\n"
    elif element.name == "blockquote":
        inner = "".join(html_to_md(child) for child in element.children)
        res = "\n".join("> " + line for line in inner.split("\n") if line.strip()) + "\n\n"
        return res
    elif element.name == "img":
        src = os.path.basename(element.get("src", ""))
        alt = element.get("alt", "")
        if src:
            return f"![{alt}](images/{src})"
        return ""
    elif element.name in ["h1", "h2", "h3", "h4", "h5", "h6"]:
        level = int(element.name[1])
        inner = "".join(html_to_md(child) for child in element.children).strip()
        return f"\n{'#' * level} {inner}\n\n"
    elif element.name == "p":
        inner = "".join(html_to_md(child) for child in element.children).strip()
        if inner:
            return f"{inner}\n\n"
        return ""
    elif element.name in ["b", "strong"]:
        inner = "".join(html_to_md(child) for child in element.children)
        return f"**{inner}**" if inner.strip() else ""
    elif element.name in ["i", "em"]:
        inner = "".join(html_to_md(child) for child in element.children)
        return f"*{inner}*" if inner.strip() else ""
    elif element.name == "a":
        inner = "".join(html_to_md(child) for child in element.children)
        href = element.get("href", "")
        if href and not href.startswith("#"):
            return f"[{inner}]({href})"
        return inner
    elif element.name == "br":
        return "\n"
    elif element.name == "hr":
        return "\n---\n\n"
    else:
        for child in element.children:
            res += html_to_md(child)
        return res

def parse_epub(epub_path: str) -> Book:
    """解析 EPUB 檔案，提取書名、作者、章節"""
    import ebooklib
    from ebooklib import epub
    from bs4 import BeautifulSoup

    book_epub = epub.read_epub(epub_path, {"ignore_ncx": False})

    # 書名與作者
    title = book_epub.get_metadata("DC", "title")
    title = title[0][0] if title else Path(epub_path).stem
    author = book_epub.get_metadata("DC", "creator")
    author = author[0][0] if author else "Unknown"

    book = Book(title=str(title), author=str(author), source_path=epub_path)

    # 取得 spine 順序的文件
    chapters = []
    idx = 0
    for item in book_epub.get_items_of_type(ebooklib.ITEM_DOCUMENT):
        content = item.get_content().decode("utf-8", errors="replace")
        soup = BeautifulSoup(content, "lxml")

        # 將整個 HTML 轉換成帶有標籤的 Markdown
        text = html_to_md(soup.body or soup)

        # 跳過空白或太短的內容（目錄、版權頁等）
        # min_chapter_length 會在 main() 中讀取 config 後再過濾
        if len(text.strip()) < 10:
            continue

        # 嘗試從 <h1>, <h2>, <title> 取得章節標題
        ch_title = ""
        for tag_name in ["h1", "h2", "h3", "title"]:
            tag = soup.find(tag_name)
            if tag and tag.get_text(strip=True):
                ch_title = tag.get_text(strip=True)
                break

        if not ch_title:
            ch_title = f"Chapter {idx + 1}"

        chapters.append(Chapter(
            title=ch_title,
            content=text,
            index=idx,
        ))
        idx += 1

    book.chapters = chapters
    return book


# ── Gemini 翻譯 ──────────────────────────────────────────────────────────────

def init_gemini():
    """初始化 Gemini 客戶端"""
    from google import genai
    if not GEMINI_API_KEY or GEMINI_API_KEY == "YOUR_API_KEY_HERE":
        print("\n❌ 請先在 .env 檔案中設定 GEMINI_API_KEY")
        sys.exit(1)
    return genai.Client(api_key=GEMINI_API_KEY)


DEFAULT_PROMPT = textwrap.dedent("""\
    你是一位專業的英文書籍翻譯者，專精於將英文書籍翻譯成台灣繁體中文。

    請將以下英文書籍章節（以 Markdown 格式呈現）翻譯成台灣繁體中文，並務必遵守以下嚴格規則：
    1. 使用台灣繁體中文與台灣慣用語法（非中國大陸用語）
    2. 【極度重要】完美保留原文所有的 Markdown 排版符號！例如粗體 (**粗體**)、斜體、清單、標題 (#)、以及引用區塊 (> 引用文字) 必須原封不動地套用於對應的中文翻譯上。
    3. 【極度重要】若原文中出現圖片語法，如 `![alt](images/filename.jpg)`，請完全保留這行語法，絕對不能進行任何翻譯、刪減或變更路徑！
    4. 專有名詞首次出現時，保留英文並附上中文翻譯，格式為「中文翻譯（English）」
    5. 保持原文的語氣和風格，並且不要添加任何額外的註解或說明
    6. 直接輸出翻譯後的 Markdown 結果，不要加上「以下是翻譯」之類的前綴。
""")


def translate_chapter(
    client, chapter: Chapter, book_title: str,
    config: Optional[Dict] = None, retry_count: int = 3
) -> str:
    """使用 Gemini 翻譯一個章節"""
    cfg = config or {}
    model = cfg.get("model", "gemini-2.0-flash")
    base_prompt = cfg.get("prompt", "") or DEFAULT_PROMPT

    prompt = base_prompt + f"\n\n章節標題：{chapter.title}\n\n原文內容：\n{chapter.content}"

    for attempt in range(retry_count):
        try:
            response = client.models.generate_content(
                model=model,
                contents=prompt,
            )
            if response and response.text:
                return response.text.strip()
        except Exception as e:
            wait = 2 ** (attempt + 1)
            print(f"    ⚠️  API 錯誤（重試 {attempt + 1}/{retry_count}）: {e}")
            if attempt < retry_count - 1:
                print(f"    ⏳ 等待 {wait} 秒後重試...")
                time.sleep(wait)

    return f"[翻譯失敗] 原文：\n{chapter.content[:500]}..."


# ── Obsidian 輸出 ─────────────────────────────────────────────────────────────

def sanitize_filename(name: str) -> str:
    """移除檔名中不允許的字元"""
    # 移除 / \ : * ? " < > | 等字元
    name = re.sub(r'[\\/:*?"<>|]', "", name)
    name = name.strip(". ")
    return name or "untitled"


def write_to_obsidian(book: Book, config: Optional[Dict] = None):
    """將翻譯後的書籍寫入 Obsidian vault"""
    cfg = config or {}
    folder_name = cfg.get("obsidian_folder", OBSIDIAN_FOLDER)
    tags_list = cfg.get("tags", ["書籍翻譯"])

    base_dir = os.path.join(OBSIDIAN_VAULT, folder_name)
    book_dir_name = sanitize_filename(book.title)
    book_dir = os.path.join(base_dir, book_dir_name)
    os.makedirs(book_dir, exist_ok=True)

    today = datetime.now().strftime("%Y-%m-%d")

    # 寫入每一章
    for ch in book.chapters:
        ch_file_name = sanitize_filename(f"{ch.index + 1:02d} - {ch.title}")
        ch_file = os.path.join(book_dir, f"{ch_file_name}.md")
        
        # Construct tags block dynamically
        tags_yaml = "\n".join(f"  - {tag}" for tag in tags_list)
        tags_yaml += f"\n  - {sanitize_filename(book.title)}"

        content = f"""---
tags:
{tags_yaml}
author: "{book.author}"
source: "{book.title}"
chapter: "{ch.title}"
translated_date: "{today}"
---

# {ch.title}

{ch.translated}
"""
        with open(ch_file, "w", encoding="utf-8") as f:
            f.write(content)

    # 寫入目錄頁 (index.md)
    toc_tags_yaml = "\n".join(f"  - {tag}" for tag in tags_list)
    toc_tags_yaml += "\n  - 目錄"

    toc_lines = [
        f"---",
        f"tags:",
        f"{toc_tags_yaml}",
        f'author: "{book.author}"',
        f'source: "{book.title}"',
        f'translated_date: "{today}"',
        f"---",
        f"",
        f"# 📖 {book.title}",
        f"",
        f"**作者**: {book.author}",
        f"**翻譯日期**: {today}",
        f"**原始格式**: Kindle",
        f"",
        f"---",
        f"",
        f"## 📑 目錄",
        f"",
    ]

    for ch in book.chapters:
        ch_file_name = sanitize_filename(f"{ch.index + 1:02d} - {ch.title}")
        toc_lines.append(
            f"- [[{book_dir_name}/{ch_file_name}|{ch.index + 1}. {ch.title}]]"
        )

    toc_file = os.path.join(book_dir, f"{book_dir_name}.md")
    with open(toc_file, "w", encoding="utf-8") as f:
        f.write("\n".join(toc_lines) + "\n")

    # 抽取並儲存圖片檔案
    print(f"  🖼️  正在抽取與備份原始圖片...")
    try:
        import ebooklib
        from ebooklib import epub
        epub_data = epub.read_epub(book.source_path, {"ignore_ncx": False})
        images_dir = os.path.join(book_dir, "images")
        os.makedirs(images_dir, exist_ok=True)
        img_count = 0
        for item in epub_data.get_items_of_type(ebooklib.ITEM_IMAGE):
            img_basename = os.path.basename(item.get_name())
            img_path = os.path.join(images_dir, img_basename)
            with open(img_path, "wb") as f:
                f.write(item.get_content())
            img_count += 1
        if img_count > 0:
            print(f"  ✅ 成功抽出 {img_count} 張圖片到 images/ 資料夾")
    except Exception as e:
        print(f"  ⚠️  抽取圖片時發生錯誤: {e}")

    print(f"\n📁 已輸出到: {book_dir}")
    return book_dir


# ── EPUB 輸出 ─────────────────────────────────────────────────────────────────

def export_to_epub(book: Book, book_dir: str) -> Optional[str]:
    """將翻譯後的書籍透過 Calibre 輸出為 EPUB 檔案到桌面"""
    if not check_calibre():
        print("  ⚠️ 找不到 Calibre ebook-convert 工具，略過 EPUB 輸出")
        return None

    desktop_dir = os.path.expanduser("~/Desktop")
    epub_filename = f"{sanitize_filename(book.title)}.epub"
    epub_path = os.path.join(desktop_dir, epub_filename)
    
    print(f"\n📚 正在結合內容以輸出 EPUB...")
    
    # 將所有章節文字合併成單一 Markdown 檔案
    # 使用 book_dir 中的暫存檔作為 ebook-convert 的輸入，確保相對路徑 (images/...) 能被正確解析
    combined_md = [f"# 📖 {book.title}\n\n**作者**: {book.author}\n\n---\n"]
    for ch in book.chapters:
        combined_md.append(f"## {ch.title}\n\n{ch.translated}\n\n")

    temp_path = os.path.join(book_dir, ".temp_epub_export.md")
    with open(temp_path, "w", encoding="utf-8") as f:
        f.write("\n".join(combined_md))

    print(f"  📦 正在透過 Calibre 轉換為 EPUB (可能需要一些時間)...")
    
    try:
        result = subprocess.run(
            [
                CALIBRE_CONVERT, 
                temp_path, 
                epub_path,
                "--title", book.title,
                "--authors", book.author,
                "--level1-toc", "//h:h2" # 告訴 Calibre h2 對應大綱目錄
            ],
            cwd=book_dir,
            capture_output=True,
            text=True,
            timeout=300,
        )
        if result.returncode == 0 and os.path.isfile(epub_path):
            print(f"  ✅ EPUB 轉換成功！檔案位於: {epub_path}")
            return epub_path
        else:
            print(f"  ❌ Calibre EPUB 轉換失敗")
            if result.stderr:
                print(f"     錯誤: {result.stderr[:200]}")
            return None
    except subprocess.TimeoutExpired:
        print("  ❌ EPUB 轉換逾時（超過 5 分鐘）")
        return None
    except Exception as e:
        print(f"  ❌ EPUB 轉換錯誤: {e}")
        return None
    finally:
        # 清除暫存檔
        if os.path.exists(temp_path):
            os.remove(temp_path)


# ── GUI 檔案選擇 ──────────────────────────────────────────────────────────────

def select_epub_file() -> Optional[str]:
    """使用 tkinter 彈出檔案選擇視窗"""
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)

        file_path = filedialog.askopenfilename(
            title="選擇 EPUB 檔案",
            filetypes=[
                ("EPUB 檔案", "*.epub"),
                ("所有檔案", "*.*"),
            ],
        )
        root.destroy()
        return file_path if file_path else None
    except Exception:
        return None


# ── 主程式 ────────────────────────────────────────────────────────────────────

def print_banner():
    print("""
╔══════════════════════════════════════════════╗
║         📚 Kindle 書籍翻譯工具               ║
║    翻譯成台灣繁體中文 → 輸出至 Obsidian       ║
╚══════════════════════════════════════════════╝
    """)


def choose_source() -> Optional[str]:
    """讓使用者選擇書籍來源，回傳 EPUB 路徑"""

    print("請選擇書籍來源：")
    print()

    options = []

    # 選項 1: 從 Kindle 資料夾自動偵測
    kindle_books = scan_kindle_books()
    if kindle_books and check_calibre():
        print("📱 從 Kindle 書庫中偵測到的書籍：")
        for i, b in enumerate(kindle_books):
            options.append(("kindle", b))
            print(f"  [{i + 1}] {b['title']} (ASIN: {b['asin']})")
        print()

    # 選項 2: 手動選擇 EPUB
    manual_idx = len(options) + 1
    print(f"  [{manual_idx}] 📂 手動選擇 EPUB 檔案")
    print()

    while True:
        try:
            choice = input("請輸入選項編號: ").strip()
            if not choice:
                continue
            choice_num = int(choice)

            if 1 <= choice_num <= len(options):
                # Kindle 書籍 → 需要 Calibre 轉換
                _, book_info = options[choice_num - 1]
                print(f"\n📖 選擇: {book_info['title']}")
                print("  ⚠️  KFX 格式書籍需要透過 Calibre 轉換")
                print("  ⚠️  請確認已安裝 KFX Input 和 DeDRM 外掛")
                print()

                confirm = input("  繼續嗎？(y/n): ").strip().lower()
                if confirm != "y":
                    continue

                tmp_dir = tempfile.mkdtemp(prefix="kindle_translate_")
                epub_path = convert_kfx_to_epub(book_info["path"], tmp_dir)
                return epub_path

            elif choice_num == manual_idx:
                print("\n📂 請在彈出的視窗中選擇 EPUB 檔案...")
                epub_path = select_epub_file()
                if epub_path:
                    print(f"  ✅ 已選擇: {os.path.basename(epub_path)}")
                    return epub_path
                else:
                    print("  ❌ 未選擇檔案")
                    continue
            else:
                print("  ❌ 無效選項，請重新輸入")

        except ValueError:
            print("  ❌ 請輸入數字")
        except KeyboardInterrupt:
            print("\n\n👋 已取消")
            return None


def main():
    print_banner()

    # 1. 選擇書籍
    epub_path = None

    # 支援命令列參數
    if len(sys.argv) > 1:
        arg = sys.argv[1]
        if arg == "--file" and len(sys.argv) > 2:
            epub_path = sys.argv[2]
        elif os.path.isfile(arg):
            epub_path = arg
        else:
            print(f"❌ 找不到檔案: {arg}")
            sys.exit(1)

    if not epub_path:
        epub_path = choose_source()

    if not epub_path:
        print("❌ 未選擇書籍，程式結束")
        sys.exit(1)

    if not os.path.isfile(epub_path):
        print(f"❌ 檔案不存在: {epub_path}")
        sys.exit(1)

    # 讀取設定檔
    print(f"\n⚙️  讀取 Obsidian 設定檔...")
    config = load_skill_config()

    print(f"\n📖 正在解析: {os.path.basename(epub_path)}")
    try:
        book = parse_epub(epub_path)
    except Exception as e:
        print(f"❌ 解析 EPUB 失敗: {e}")
        sys.exit(1)

    # Filter chapters length logic
    min_len = config.get("min_chapter_length", 50)
    valid_chapters = []
    for ch in book.chapters:
        if len(ch.content.strip()) >= min_len:
            valid_chapters.append(ch)
    book.chapters = valid_chapters

    print(f"  書名: {book.title}")
    print(f"  作者: {book.author}")
    print(f"  章節數: {len(book.chapters)}")

    if not book.chapters:
        print("❌ 此書籍沒有可翻譯的章節")
        sys.exit(1)

    # 確認開始翻譯
    print(f"\n{'─' * 50}")
    print(f"  即將翻譯 {len(book.chapters)} 個章節")
    folder_name = config.get("obsidian_folder", OBSIDIAN_FOLDER)
    print(f"  輸出: Obsidian/{folder_name}/{sanitize_filename(book.title)}/")
    print(f"{'─' * 50}")
    confirm = input("\n開始翻譯嗎？(y/n): ").strip().lower()
    if confirm != "y":
        print("👋 已取消")
        sys.exit(0)

    # 3. 翻譯
    print(f"\n🌐 初始化 Gemini API...")
    client = init_gemini()

    try:
        from tqdm import tqdm
        progress = tqdm(book.chapters, desc="翻譯進度", unit="章")
    except ImportError:
        progress = book.chapters

    for ch in progress:
        if hasattr(progress, "set_description"):
            progress.set_description(f"翻譯: {ch.title[:20]}...")

        print(f"\n  📝 翻譯第 {ch.index + 1} 章: {ch.title}")

        ch.translated = translate_chapter(client, ch, book.title, config=config)

        # 顯示翻譯預覽
        preview = ch.translated[:100].replace("\n", " ")
        print(f"    ✅ 完成 ({len(ch.translated)} 字)")
        print(f"    預覽: {preview}...")

        # 避免 API rate limit
        time.sleep(1)

    # 4. 輸出到 Obsidian
    print(f"\n📝 正在寫入 Obsidian...")
    output_dir = write_to_obsidian(book, config)

    # 5. 輸出 EPUB 到桌面
    epub_path = export_to_epub(book, output_dir)

    # 6. 完成
    folder_name = config.get("obsidian_folder", OBSIDIAN_FOLDER)
    print(f"""
╔══════════════════════════════════════════════╗
║              ✅ 翻譯完成！                    ║
╠══════════════════════════════════════════════╣
║  書名: {book.title[:36]:36s}  ║
║  章節: {len(book.chapters)} 章{' ' * 35}║
║  輸出: Obsidian/{folder_name}/{" " * max(0, 23 - len(folder_name))}║
╚══════════════════════════════════════════════╝
    """)

    # 嘗試用 open 指令開啟 Obsidian vault
    try:
        index_file = os.path.join(
            output_dir, f"{sanitize_filename(book.title)}.md"
        )
        if os.path.isfile(index_file):
            subprocess.run(["open", index_file], check=False)
    except Exception:
        pass


if __name__ == "__main__":
    main()
