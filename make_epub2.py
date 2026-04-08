import os, glob, tempfile, subprocess, re

OBSIDIAN_DIR = os.path.expanduser("~/Library/Mobile Documents/iCloud~md~obsidian/Documents/Second brain/書籍翻譯/The Book of Elon")
CALIBRE_CONVERT = "/Applications/calibre.app/Contents/MacOS/ebook-convert"
DESKTOP_DIR = os.path.expanduser("~/Desktop")

chapter_files = []
md_files = glob.glob(os.path.join(OBSIDIAN_DIR, "*.md"))
for md_file in md_files:
    if re.match(r"^\d{2}\s*-", os.path.basename(md_file)):
        chapter_files.append(md_file)
chapter_files.sort()

combined_md = ["# 📖 The Book of Elon\n\n**作者**: Eric Jorgenson\n\n---\n"]
for ch_path in chapter_files:
    with open(ch_path, "r", encoding="utf-8") as f:
        lines = f.readlines()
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
        
        text = "".join(content_lines).strip()
        text = re.sub(r"^#\s+(.+)$", r"## \1", text, flags=re.MULTILINE)
        combined_md.append(text + "\n\n")

temp_path = os.path.join(OBSIDIAN_DIR, ".temp_epub_export.md")
with open(temp_path, "w", encoding="utf-8") as f:
    f.write("\n".join(combined_md))

epub_path = os.path.join(DESKTOP_DIR, "The Book of Elon.epub")
print("Compiling epub with TOC...")
result = subprocess.run([CALIBRE_CONVERT, temp_path, epub_path, "--title", "The Book of Elon", "--authors", "Eric Jorgenson", "--level1-toc", "//h:h2"], cwd=OBSIDIAN_DIR, capture_output=True, text=True)
if result.returncode != 0:
    print(result.stdout)
    print(result.stderr)
os.remove(temp_path)
print("done")
