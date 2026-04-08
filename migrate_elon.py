import os
import re
import shutil
import tempfile
import subprocess
import glob

OBSIDIAN_DIR = os.path.expanduser(
    "~/Library/Mobile Documents/iCloud~md~obsidian/Documents/Second brain/書籍翻譯/The Book of Elon"
)
DESKTOP_DIR = os.path.expanduser("~/Desktop")
CALIBRE_CONVERT = "/Applications/calibre.app/Contents/MacOS/ebook-convert"

def migrate():
    print(f"整理目錄: {OBSIDIAN_DIR}")
    
    # 1. 將子資料夾中的 MD 檔案往上層提
    subdirs = [d for d in os.listdir(OBSIDIAN_DIR) if os.path.isdir(os.path.join(OBSIDIAN_DIR, d))]
    
    chapter_files = []
    
    for subdir in subdirs:
        subdir_path = os.path.join(OBSIDIAN_DIR, subdir)
        md_files = glob.glob(os.path.join(subdir_path, "*.md"))
        
        for md_file in md_files:
            target_path = os.path.join(OBSIDIAN_DIR, os.path.basename(md_file))
            print(f"  移動檔案: {os.path.basename(md_file)} 往上層")
            shutil.move(md_file, target_path)
            
            # 只有標題有數字開頭的才算是有效章節，記下來等一下合併成 epub
            if re.match(r"^\d{2}\s*-", os.path.basename(target_path)):
                chapter_files.append(target_path)
                
        # 刪除空的子資料夾
        if not os.listdir(subdir_path):
            print(f"  刪除空目錄: {subdir}")
            os.rmdir(subdir_path)

    # 2. 修正 index 檔案的連結
    index_files = [f for f in os.listdir(OBSIDIAN_DIR) if f.endswith(".md") and not re.match(r"^\d{2}\s*-", f)]
    for index_file in index_files:
        index_path = os.path.join(OBSIDIAN_DIR, index_file)
        with open(index_path, "r", encoding="utf-8") as f:
            content = f.read()

        # 取代舊的雙向連結: [[The Book of Elon/01 - Chapter 1/01 - Chapter 1|1. Chapter 1]]
        # 改成 [[The Book of Elon/01 - Chapter 1|1. Chapter 1]]
        new_content = re.sub(
            r"\[\[The Book of Elon/([^/]+)/\1\|(.*?)]]",
            r"[[The Book of Elon/\1|\2]]",
            content
        )

        if content != new_content:
            print(f"  更新連結: {index_file}")
            with open(index_path, "w", encoding="utf-8") as f:
                f.write(new_content)

    # 3. 排序這些章節檔案
    chapter_files.sort()

    # 4. 產生 EPUB
    print("\n📚 正在讀取所有章節內容以產生 EPUB...")
    combined_md = ["# 📖 The Book of Elon\n\n**作者**: Eric Jorgenson\n\n---\n"]
    
    for ch_path in chapter_files:
        with open(ch_path, "r", encoding="utf-8") as f:
            lines = f.readlines()
            # 濾掉 meta block (---...---)
            in_meta = False
            content_lines = []
            for i, line in enumerate(lines):
                if i == 0 and line.startswith("---"):
                    in_meta = True
                    continue
                if in_meta and line.startswith("---"):
                    in_meta = False
                    continue
                if not in_meta:
                    content_lines.append(line)
            
            # 將 <h1> 轉成 <h2> 讓目錄可以正常解析（如果有的話）
            text = "".join(content_lines).strip()
            text = re.sub(r"^#\s+(.+)$", r"## \1", text, flags=re.MULTILINE)
            combined_md.append(text + "\n\n")

    fd, temp_path = tempfile.mkstemp(suffix=".md")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("\n".join(combined_md))

    epub_path = os.path.join(DESKTOP_DIR, "The Book of Elon.epub")
    print(f"  📦 透過 Calibre 轉換為 {epub_path}...")
    
    try:
        if os.path.isfile(CALIBRE_CONVERT):
            result = subprocess.run(
                [
                    CALIBRE_CONVERT, 
                    temp_path, 
                    epub_path,
                    "--title", "The Book of Elon",
                    "--authors", "Eric Jorgenson",
                    "--chapter", "//*[@name='h2']" 
                ],
                capture_output=True,
                text=True,
                check=True
            )
            print("  ✅ 轉換成功！")
        else:
            print("  ❌ 找不到 calibre 的 ebook-convert")
    except subprocess.CalledProcessError as e:
        print(f"  ❌ 轉換失敗:\n{e.stderr}")
    finally:
        os.remove(temp_path)
        print("  🎉 轉移作業完成！")

if __name__ == "__main__":
    migrate()
