#!/usr/bin/env python3
"""
Private Wiki Builder
自動化知識庫建立工具
掃描指定目錄，讀取 PDF, MD, TXT, DOCX, PPTX 等，並透過 Gemini 解析成 Markdown 筆記。
"""

import os
import sys
import hashlib
import sqlite3
import argparse
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

# Optional dependencies for Office formats
try:
    import docx
except ImportError:
    docx = None

try:
    import pptx
except ImportError:
    pptx = None

# Configure paths
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
env_path = os.path.join(SCRIPT_DIR, ".env")
load_dotenv(env_path)

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
if not GEMINI_API_KEY:
    print("❌ 請確認 .env 檔案中設定了 GEMINI_API_KEY")
    sys.exit(1)

from google import genai
client = genai.Client(api_key=GEMINI_API_KEY)

SKILL_CONFIG_PATH = os.path.expanduser(
    "~/Library/Mobile Documents/iCloud~md~obsidian/Documents/Second brain/系統設定/SKILL_私人維基建置設定.md"
)
DB_PATH = os.path.join(SCRIPT_DIR, "wiki_processed.db")

# --- Configuration Parsing ---

def load_skill_config() -> dict:
    config = {
        "model": "gemini-3.1-pro-preview",
        "prompt": "請總結此文",
        "source_dirs": [],
        "exclude_dirs": [".git", ".obsidian", ".Trash"],
        "whitelist": [".pdf", ".md", ".txt", ".docx", ".ppt", ".pptx", ".doc", ".rtf", ".chm"],
        "output_dir": "",
        "tags": ["AI自動整理"],
        "youtube_links": []
    }

    if not os.path.isfile(SKILL_CONFIG_PATH):
        print(f"⚠️  找不到設定檔: {SKILL_CONFIG_PATH}")
        return config

    with open(SKILL_CONFIG_PATH, "r", encoding="utf-8") as f:
        content = f.read()

    import re
    blocks = re.findall(r"```(\w*)\n(.*?)```", content, re.DOTALL)

    for lang, body in blocks:
        body = body.strip()
        lines = [line.strip() for line in body.split("\n") if line.strip()]
        if lang == "prompt":
            config["prompt"] = body
        elif lang in ("yaml", ""):
            for line in lines:
                if ":" in line and not line.startswith("#"):
                    key, val = line.split(":", 1)
                    key = key.strip()
                    val = val.strip()
                    if key == "model":
                        config["model"] = val
                    elif key == "output_dir":
                        config["output_dir"] = val
        elif lang == "source_dirs":
            config["source_dirs"] = []
            for line in lines:
                l = line.strip()
                if l.startswith("- "): l = l[2:].strip()
                l = l.strip("'\"")
                if l: config["source_dirs"].append(l)
        elif lang == "exclude_dirs":
            config["exclude_dirs"] = []
            for line in lines:
                l = line.strip()
                if l.startswith("- "): l = l[2:].strip()
                l = l.strip("'\"")
                if l: config["exclude_dirs"].append(l)
        elif lang == "whitelist":
            config["whitelist"] = [line[2:].strip().lower() for line in lines if line.startswith("- ")]
        elif lang == "tags":
            config["tags"] = [line[2:].strip() for line in lines if line.startswith("- ")]
        elif lang == "youtube_links":
            config["youtube_links"] = [line[2:].strip() for line in lines if line.startswith("- ")]
            
    return config

# --- Database Tracking ---

def init_db():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS processed_files (
            file_path TEXT PRIMARY KEY,
            file_hash TEXT,
            processed_at TIMESTAMP
        )
    """)
    conn.commit()
    conn.close()

def get_file_hash(filepath: str) -> str:
    hasher = hashlib.sha256()
    try:
        with open(filepath, 'rb') as f:
            while chunk := f.read(8192):
                hasher.update(chunk)
    except Exception:
        return ""
    return hasher.hexdigest()

def is_processed(filepath: str, filehash: str) -> bool:
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT file_hash FROM processed_files WHERE file_path=?", (filepath,))
    row = cur.fetchone()
    conn.close()
    if row and row[0] == filehash:
        return True
    return False

def mark_processed(filepath: str, filehash: str):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO processed_files (file_path, file_hash, processed_at)
        VALUES (?, ?, ?)
        ON CONFLICT(file_path) DO UPDATE SET file_hash=excluded.file_hash, processed_at=excluded.processed_at
    """, (filepath, filehash, datetime.now().isoformat()))
    conn.commit()
    conn.close()

# --- Content Extraction ---

import subprocess
import tempfile

def extract_textutil(filepath: str) -> str:
    """利用 Mac 內建的 textutil 工具提取 .rtf 或舊版 .doc 文字"""
    try:
        result = subprocess.run(["textutil", "-convert", "txt", "-stdout", filepath],
                                capture_output=True, text=True, check=True)
        return result.stdout
    except subprocess.CalledProcessError as e:
        raise RuntimeError(f"textutil 執行失敗: {e.stderr}")
    except Exception as e:
        raise RuntimeError(f"無法呼叫 textutil: {e}")

def extract_chm(filepath: str) -> str:
    """利用安裝的 7z 將 chm 解壓縮，尋找所有 html 檔提取總結文字"""
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        raise ImportError("beautifulsoup4 is not installed. 執行 'pip install beautifulsoup4'")
        
    with tempfile.TemporaryDirectory() as tempdir:
        # 呼叫 7z x filename -otmp_dir
        try:
            subprocess.run(["7z", "x", filepath, f"-o{tempdir}", "-y"], capture_output=True, check=True)
        except FileNotFoundError:
            raise RuntimeError("系統找不到 7z 指令，請先透過 'brew install p7zip' 安裝")
        except subprocess.CalledProcessError as e:
            raise RuntimeError(f"7z 解壓縮 CHM 失敗: {e}")
            
        text_parts = []
        for root, _, files in os.walk(tempdir):
            for file in files:
                if file.lower().endswith((".htm", ".html")):
                    html_path = os.path.join(root, file)
                    try:
                        with open(html_path, "r", encoding="utf-8", errors="ignore") as f:
                            soup = BeautifulSoup(f.read(), "html.parser")
                            text_parts.append(soup.get_text(separator="\n", strip=True))
                    except Exception:
                        pass
        return "\n\n---\n\n".join(text_parts)

def extract_docx(filepath: str) -> str:
    if not docx:
        raise ImportError("python-docx is not installed.")
    doc = docx.Document(filepath)
    return "\n".join(paragraph.text for paragraph in doc.paragraphs)

def extract_pptx(filepath: str) -> str:
    if not pptx:
        raise ImportError("python-pptx is not installed.")
    prs = pptx.Presentation(filepath)
    text = []
    for slide_number, slide in enumerate(prs.slides, start=1):
        text.append(f"--- Slide {slide_number} ---")
        for shape in slide.shapes:
            if hasattr(shape, "text") and shape.text:
                text.append(shape.text)
    return "\n".join(text)

def get_clean_ext(filename: str) -> str:
    """清理 macOS 產生的「副本」、「copy」等後綴，取得真實的副檔名"""
    import re
    clean_name = re.sub(r'(\s*的?副本\s*(?:\(\d+\))?|\s*copy\s*(?:\(\d+\))?|\s*\(\d+\))$', '', filename.lower())
    return os.path.splitext(clean_name)[1]

# --- YouTube Extraction ---
import requests
import re
try:
    from bs4 import BeautifulSoup
except ImportError:
    BeautifulSoup = None

try:
    from youtube_transcript_api import YouTubeTranscriptApi
except ImportError:
    YouTubeTranscriptApi = None

def get_youtube_video_id(url):
    match = re.search(r"(?:v=|\/)([0-9A-Za-z_-]{11}).*", url)
    return match.group(1) if match else None

def process_youtube_link(url: str, config: dict):
    if not YouTubeTranscriptApi:
        print("  ❌ 未安裝 youtube-transcript-api，無法處理 YouTube 網址")
        return False

    video_id = get_youtube_video_id(url)
    if not video_id:
        print(f"  ❌ 無效的 YouTube 網址: {url}")
        return False

    model = config["model"]
    prompt = config["prompt"]
    output_dir = config["output_dir"]
    
    expanded_output_dir = os.path.expanduser(output_dir)
    target_dir = os.path.join(expanded_output_dir, "YouTube")
    os.makedirs(target_dir, exist_ok=True)
    
    print(f"\n▶️ 處理 YouTube 影片: {url}")
    
    title = f"YouTube_{video_id}"
    try:
        res = requests.get(url, timeout=5)
        if res.status_code == 200 and BeautifulSoup:
            soup = BeautifulSoup(res.text, 'html.parser')
            if soup.title:
                title = soup.title.string.replace(" - YouTube", "").strip()
                title = re.sub(r'[\\/*?:"<>|]', "", title)
    except Exception:
        pass

    try:
        yt_api = YouTubeTranscriptApi()
        transcript = yt_api.list(video_id).find_transcript(['zh-TW', 'zh-HK', 'zh-CN', 'zh', 'en'])
        transcript_data = transcript.fetch()
        text_content = "\n".join([t.text for t in transcript_data])
    except Exception as e:
        print(f"  ❌ 無法取得 YouTube 字幕: {e}")
        return False

    contents_to_send = [prompt, f"影片名稱: {title}\n逐字稿:\n{text_content}"]

    print(f"  🧠 AI 分析中 ({model})...")
    try:
        response = client.models.generate_content(
            model=model,
            contents=contents_to_send,
        )
        output_text = response.text if response else ""
    except Exception as e:
        print(f"  ❌ Gemini API 錯誤: {e}")
        return False

    output_text = output_text.strip()
    if output_text.startswith("```markdown"): output_text = output_text[11:]
    if output_text.startswith("```"): output_text = output_text[3:]
    if output_text.endswith("```"): output_text = output_text[:-3]
    output_text = output_text.strip()

    tags_yaml = "\n".join(f"  - {tag}" for tag in config.get("tags", []))
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    
    final_markdown = f"""---
tags:
{tags_yaml}
source_url: "{url}"
processed_at: "{now_str}"
---

# {title}

{output_text}
"""
    
    out_filename = title.replace(" ", "_") + ".md"
    out_path = os.path.join(target_dir, out_filename)
    
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(final_markdown)
        
    print(f"  ✅ 寫入完成: {out_path}")

# --- Main Logic ---

def process_file(file_path: str, config: dict, rel_dir: str = ""):
    ext = get_clean_ext(os.path.basename(file_path))
    model = config["model"]
    prompt = config["prompt"]
    output_dir = config["output_dir"]
    
    # 確保輸出目錄（加上相對層級）存在
    expanded_output_dir = os.path.expanduser(output_dir)
    target_dir = os.path.join(expanded_output_dir, rel_dir)
    os.makedirs(target_dir, exist_ok=True)
    
    print(f"\n📂 處理檔案: {file_path}")
    
    # 解析內容或上傳檔案
    contents_to_send = [prompt]
    uploaded_file = None
    
    try:
        if ext in [".pdf"]:
            # PDF 使用 File API 上傳 (為了避開 HTTPX 對中文檔名的 HTTP Header 編碼報錯，先建立純英文的暫存副本)
            print("  📤 上傳 PDF 給 Gemini...")
            import shutil
            import uuid
            
            temp_pdf_path = f"/tmp/wiki_upload_{uuid.uuid4().hex}.pdf"
            shutil.copy(file_path, temp_pdf_path)
            
            try:
                uploaded_file = client.files.upload(
                    file=temp_pdf_path, 
                    config={'mime_type': 'application/pdf', 'display_name': os.path.basename(file_path)}
                )
            finally:
                if os.path.exists(temp_pdf_path):
                    os.remove(temp_pdf_path)
                    
            contents_to_send.append(uploaded_file)
        elif ext in [".md", ".txt"]:
            with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                text_content = f.read()
            contents_to_send.append(f"原文內容:\n{text_content}")
        elif ext in [".docx"]:
            text_content = extract_docx(file_path)
            contents_to_send.append(f"Docx內容:\n{text_content}")
        elif ext in [".doc", ".rtf"]:
            text_content = extract_textutil(file_path)
            contents_to_send.append(f"文件內容:\n{text_content}")
        elif ext in [".chm"]:
            text_content = extract_chm(file_path)[:5000000] # 限縮字數保護記憶體
            contents_to_send.append(f"CHM手冊內容:\n{text_content}")
        elif ext in [".pptx", ".ppt"]:
            # python-pptx 可能不支援 .ppt，若是 .ppt 會跑到 except
            text_content = extract_pptx(file_path)
            contents_to_send.append(f"簡報內容:\n{text_content}")
        else:
            print(f"  ⏭️  不支援的格式，跳過處理")
            return
    except Exception as e:
        print(f"  ❌ 讀取檔案失敗: {e}")
        return
        
    print(f"  🧠 AI 分析中 ({model})...")
    try:
        response = client.models.generate_content(
            model=model,
            contents=contents_to_send,
        )
        output_text = response.text if response else ""
    except Exception as e:
        print(f"  ❌ Gemini API 錯誤: {e}")
        if uploaded_file:
            client.files.delete(name=uploaded_file.name)
        return
        
    if uploaded_file:
        try:
            client.files.delete(name=uploaded_file.name)
            print("  🗑️  檔案分析完畢，已從 Gemini 雲端刪除。")
        except Exception:
            pass

    # 清理 output_text
    output_text = output_text.strip()
    if output_text.startswith("```markdown"):
        output_text = output_text[11:]
    if output_text.startswith("```"):
        output_text = output_text[3:]
    if output_text.endswith("```"):
        output_text = output_text[:-3]
    output_text = output_text.strip()

    # 加入 Frontmatter
    tags_yaml = "\n".join(f"  - {tag}" for tag in config.get("tags", []))
    filename = os.path.basename(file_path)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    
    final_markdown = f"""---
tags:
{tags_yaml}
source_file: "{filename}"
processed_at: "{now_str}"
---

# {filename}

{output_text}
"""
    
    # 產出輸出檔路徑
    base_name = os.path.splitext(filename)[0]
    out_filename = base_name.replace("/", "_").replace("\\", "_") + ".md"
    out_path = os.path.join(target_dir, out_filename)
    
    # 寫入
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(final_markdown)
        
    print(f"  ✅ 寫入完成: {out_path}")


def generate_index(output_dir: str):
    expanded_dir = os.path.expanduser(output_dir)
    if not os.path.isdir(expanded_dir):
        return
        
    index_content = ["# 📚 全知維基總目錄\n\n這份目錄由系統自動生成，展現完整的層狀知識樹結構。\n"]
    
    for root, dirs, files in os.walk(expanded_dir):
        dirs.sort()
        files.sort()
        
        # 排除隱藏資料夾
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        
        rel_path = os.path.relpath(root, expanded_dir)
        if rel_path == ".":
            depth = 0
        else:
            parts = rel_path.split(os.sep)
            depth = len(parts)
            folder_name = parts[-1]
            indent = "  " * (depth - 1)
            index_content.append(f"{indent}- 📁 **{folder_name}**")
            
        file_indent = "  " * depth
        for f in files:
            if not f.endswith(".md") or f == "000_維基總目錄.md":
                continue
                
            filepath = os.path.join(root, f)
            basename = os.path.splitext(f)[0]
            try:
                mtime = os.path.getmtime(filepath)
                dt_str = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d")
                index_content.append(f"{file_indent}- 📄 [[{basename}]] *({dt_str})*")
            except Exception:
                index_content.append(f"{file_indent}- 📄 [[{basename}]]")

    index_path = os.path.join(expanded_dir, "000_維基總目錄.md")
    try:
        with open(index_path, "w", encoding="utf-8") as f:
            f.write("\n".join(index_content))
        print(f"\n📑 已更新層狀總目錄: {index_path}")
    except Exception as e:
        print(f"寫入總目錄失敗: {e}")


def main():
    parser = argparse.ArgumentParser(description="私人維基建置工具")
    parser.add_argument("--limit", type=int, default=0, help="限制本次處理的檔案數量 (0 表示不限制)")
    parser.add_argument("--force", action="store_true", help="強制重新處理所有檔案")
    args = parser.parse_args()

    print("🔧 載入設定...")
    config = load_skill_config()
    init_db()
    
    if not config["output_dir"]:
        print("❌ SKILL 設定檔中遺漏了 output_dir 設定")
        sys.exit(1)
        
    print(f"📂 輸出目錄: {config['output_dir']}")
    print(f"🔍 掃描來源: {len(config['source_dirs'])} 個目錄")
    print(f"📄 白名單: {config['whitelist']}")
    
    processed_count = 0
    total_skipped = 0
    
    for s_dir in config["source_dirs"]:
        s_dir_exp = os.path.expanduser(s_dir)
        if not os.path.isdir(s_dir_exp):
            print(f"⚠️  目錄不存在: {s_dir_exp}")
            continue
            
        print(f"\n🚀 開始掃描目錄: {s_dir_exp}")
        for root, dirs, files in os.walk(s_dir_exp):
            # 依據 exclude_dirs 剪枝，不進入這些子目錄
            dirs[:] = [d for d in dirs if d not in config.get("exclude_dirs", []) and not d.startswith(".")]
            
            for file in files:
                if file.startswith("."):
                    continue
                    
                ext = get_clean_ext(file)
                if ext not in config["whitelist"]:
                    continue
                    
                file_path = os.path.join(root, file)
                
                # Check DB mapping
                f_hash = get_file_hash(file_path)
                if not args.force and is_processed(file_path, f_hash):
                    total_skipped += 1
                    continue
                    
                # Execute
                rel_dir = os.path.relpath(root, s_dir_exp)
                if rel_dir == ".": rel_dir = ""
                process_file(file_path, config, rel_dir)
                mark_processed(file_path, f_hash)
                
                processed_count += 1
                if args.limit > 0 and processed_count >= args.limit:
                    print(f"\n⏸️  達到 --limit {args.limit}，程式停止。")
                    print(f"總計已跳過(已處理過): {total_skipped} 個舊檔案。")
                    generate_index(config['output_dir'])
                    sys.exit(0)
                    
    # 處理 YouTube
    if "youtube_links" in config and config["youtube_links"]:
        print(f"\n🚀 開始掃描 YouTube 影片: 共 {len(config['youtube_links'])} 部")
        for y_url in config["youtube_links"]:
            f_hash = "YOUTUBE_URL"
            if not args.force and is_processed(y_url, f_hash):
                total_skipped += 1
                continue
                
            success = process_youtube_link(y_url, config)
            if success:
                mark_processed(y_url, f_hash)
            
            processed_count += 1
            if args.limit > 0 and processed_count >= args.limit:
                print(f"\n⏸️  達到 --limit {args.limit}，程式停止。")
                print(f"總計已跳過(已處理過): {total_skipped} 個舊檔案。")
                generate_index(config['output_dir'])
                sys.exit(0)

    print(f"\n🎉 執行完畢，總計處理 {processed_count} 個新檔案。")
    print(f"總計已跳過(已處理過): {total_skipped} 個舊檔案。")
    
    # 產出目錄
    generate_index(config['output_dir'])

if __name__ == "__main__":
    main()
