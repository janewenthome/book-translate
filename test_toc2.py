import os, subprocess, re

OBSIDIAN_DIR = os.path.expanduser("~/Library/Mobile Documents/iCloud~md~obsidian/Documents/Second brain/書籍翻譯/The Book of Elon")
CALIBRE_CONVERT = "/Applications/calibre.app/Contents/MacOS/ebook-convert"
DESKTOP_DIR = os.path.expanduser("~/Desktop")

temp_path = os.path.join(OBSIDIAN_DIR, ".temp_epub_export.md")
epub_path = os.path.join(DESKTOP_DIR, "The Book of Elon_TOC.epub")

cmd = [
    CALIBRE_CONVERT, 
    temp_path, 
    epub_path, 
    "--title", "The Book of Elon", 
    "--authors", "Eric Jorgenson",
    "--level1-toc", "//h:h2"
]
result = subprocess.run(cmd, cwd=OBSIDIAN_DIR, capture_output=True, text=True)
print(result.stdout[:500])
