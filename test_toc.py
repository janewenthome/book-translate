import os, glob, tempfile, subprocess, re

OBSIDIAN_DIR = os.path.expanduser("~/Library/Mobile Documents/iCloud~md~obsidian/Documents/Second brain/書籍翻譯/The Book of Elon")
CALIBRE_CONVERT = "/Applications/calibre.app/Contents/MacOS/ebook-convert"
DESKTOP_DIR = os.path.expanduser("~/Desktop")

temp_path = os.path.join(OBSIDIAN_DIR, ".temp_epub_export.md")
epub_path = os.path.join(DESKTOP_DIR, "The Book of Elon.epub")

# Try without any chapter flags, calibre usually automatically handles ## as headers for TOC
subprocess.run([
    CALIBRE_CONVERT, 
    temp_path, 
    epub_path, 
    "--title", "The Book of Elon", 
    "--authors", "Eric Jorgenson"
], cwd=OBSIDIAN_DIR)
