import sys
import os

try:
    import ebooklib
    from ebooklib import epub
    from bs4 import BeautifulSoup, NavigableString, Tag
except ImportError:
    print("Missing requirements.")
    sys.exit(1)

def html_to_md(element, list_level=0):
    if isinstance(element, NavigableString):
        text = str(element).strip('\r\n')
        # preserve spacing but collapse multiple spaces? For now just return
        return text

    if not isinstance(element, Tag):
        return ""

    if element.name in ["script", "style", "head", "meta", "link"]:
        return ""

    res = ""
    # recursively process children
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
        src = element.get("src", "")
        alt = element.get("alt", "")
        if src:
            return f"![{alt}]({src})"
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
        return inner # skip internal links
    elif element.name == "br":
        return "\n"
    elif element.name == "hr":
        return "\n---\n\n"
    else:
        # Default: just process children
        for child in element.children:
            res += html_to_md(child)
        return res

if __name__ == "__main__":
    html = """
    <html>
    <body>
        <h1>Title</h1>
        <p>This is a <b>bold</b> and <i>italic</i> test.</p>
        <img src="images/pic.png" alt="A cool picture"/>
        <blockquote>This is a quote.<br/>It is great.</blockquote>
    </body>
    </html>
    """
    soup = BeautifulSoup(html, "lxml")
    print(html_to_md(soup.body))
    print("Test finished.")
