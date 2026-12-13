"""Fetch legal docs from Google Docs and render static pages.

Usage: python scripts/build.py            # fetch from Google Docs
       python scripts/build.py --local DIR # use DIR/<key>.html (testing)
"""
import datetime
import html
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

from bs4 import BeautifulSoup, NavigableString

ROOT = Path(__file__).resolve().parent.parent

DOCS = {
    "privacy-policy": {
        "id": "1dt1_OVoySHqmo_-QRTWptDVSKC1nl8boJPizq_OSwoE",
        "title": "Privacy Policy",
        "icon": "🛡️",
    },
    "terms": {
        "id": "1jR1HNy5Z5ISPHpfeILVnHDiKivI5-NcAs8-snlA6eCw",
        "title": "Terms of Use",
        "icon": "📜",
    },
}

KEEP_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6", "p", "ul", "ol", "li", "a",
             "strong", "em", "u", "br", "table", "thead", "tbody", "tr",
             "td", "th", "hr"}


def fetch(doc_id: str) -> str:
    url = f"https://docs.google.com/document/d/{doc_id}/export?format=html"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8")


def css_classes(soup):
    """Map Google class names -> {'b','i','u'} from the export's <style>."""
    css = " ".join(s.get_text() for s in soup.find_all("style"))
    fmt = {}
    for sel, body in re.findall(r"([^{}]+)\{([^}]*)\}", css):
        flags = set()
        if re.search(r"font-weight:\s*(700|bold)", body):
            flags.add("b")
        if "font-style:italic" in body.replace(" ", ""):
            flags.add("i")
        if "text-decoration:underline" in body.replace(" ", ""):
            flags.add("u")
        if not flags:
            continue
        for name in re.findall(r"\.([\w-]+)", sel):
            fmt.setdefault(name, set()).update(flags)
    return fmt


def unwrap_google_link(href: str) -> str:
    if href.startswith("https://www.google.com/url"):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(href).query).get("q")
        if q:
            return q[0]
    return href


def convert(raw: str):
    soup = BeautifulSoup(raw, "html.parser")
    fmt = css_classes(soup)
    body = soup.body or soup

    title_el = body.find(class_="title")
    doc_title = title_el.get_text(" ", strip=True) if title_el else None
    if title_el:
        title_el.decompose()
    sub = body.find(class_="subtitle")
    subtitle = sub.get_text(" ", strip=True) if sub else None
    if sub:
        sub.decompose()

    # spans -> semantic inline tags
    for span in body.find_all("span"):
        flags = set()
        for c in span.get("class", []):
            flags |= fmt.get(c, set())
        inner = span
        for tag, flag in (("strong", "b"), ("em", "i")):
            if flag in flags and not span.find_parent("a"):
                new = soup.new_tag(tag)
                for child in list(inner.contents):
                    new.append(child.extract())
                inner.append(new)
                inner = new
        span.unwrap()

    for tag in body.find_all(True):
        if tag.name not in KEEP_TAGS:
            tag.unwrap()
            continue
        href = tag.get("href") if tag.name == "a" else None
        tag.attrs = {}
        if href:
            href = unwrap_google_link(href)
            if href.startswith("#"):
                tag.unwrap()
                continue
            tag["href"] = href
            if href.startswith("http"):
                tag["target"] = "_blank"
                tag["rel"] = "noopener"

    # drop empty blocks
    for tag in body.find_all(["p", "li", "h1", "h2", "h3", "h4", "h5", "h6"]):
        if not tag.get_text(strip=True) and not tag.find("br"):
            tag.decompose()

    # anchors for headings -> table of contents
    toc = []
    used = set()
    for h in body.find_all(["h1", "h2", "h3"]):
        text = h.get_text(" ", strip=True)
        slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "section"
        base, n = slug, 2
        while slug in used:
            slug, n = f"{base}-{n}", n + 1
        used.add(slug)
        h["id"] = slug
        toc.append((h.name, slug, text))
    top = "h1" if any(t[0] == "h1" for t in toc) else "h2"
    toc = [(s, t) for name, s, t in toc if name == top]

    content = "".join(str(c) for c in body.contents
                      if not (isinstance(c, NavigableString) and not c.strip()))
    return doc_title, subtitle, content, toc


def page(key, cfg, doc_title, subtitle, content, toc, synced):
    title = doc_title or cfg["title"]
    other = [k for k in DOCS if k != key][0]
    toc_html = "".join(
        f'<li><a href="#{s}">{html.escape(t)}</a></li>' for s, t in toc)
    sub_html = f'<p class="meta">{html.escape(subtitle)}</p>' if subtitle else ""
    tpl = (ROOT / "scripts" / "template.html").read_text(encoding="utf-8")
    return (tpl
            .replace("{{TITLE}}", html.escape(title))
            .replace("{{ICON}}", cfg["icon"])
            .replace("{{SUBTITLE}}", sub_html)
            .replace("{{TOC}}", toc_html)
            .replace("{{CONTENT}}", content)
            .replace("{{SYNCED}}", synced)
            .replace("{{OTHER_URL}}", f"../{other}/")
            .replace("{{OTHER_TITLE}}", DOCS[other]["title"])
            .replace("{{SOURCE}}",
                     f"https://docs.google.com/document/d/{cfg['id']}/"))


def main():
    local = None
    if len(sys.argv) > 2 and sys.argv[1] == "--local":
        local = Path(sys.argv[2])
    synced = datetime.datetime.now(datetime.timezone.utc).strftime("%B %d, %Y")
    failed = []
    for key, cfg in DOCS.items():
        try:
            raw = ((local / f"{key}.html").read_text(encoding="utf-8")
                   if local else fetch(cfg["id"]))
            doc_title, subtitle, content, toc = convert(raw)
            if len(content) < 200:
                raise ValueError("document looks empty")
        except Exception as e:  # keep previous page on failure
            print(f"[{key}] skipped: {e}", file=sys.stderr)
            failed.append(key)
            continue
        out = ROOT / key / "index.html"
        out.parent.mkdir(parents=True, exist_ok=True)
        new = page(key, cfg, doc_title, subtitle, content, toc, synced)
        old = out.read_text(encoding="utf-8") if out.exists() else ""
        # do not commit when only the sync date changed
        strip = lambda s: re.sub(r'data-synced="[^"]*"', "", s)
        if strip(old) != strip(new):
            out.write_text(new, encoding="utf-8")
            print(f"[{key}] updated")
        else:
            print(f"[{key}] no changes")
    sys.exit(1 if len(failed) == len(DOCS) else 0)


if __name__ == "__main__":
    main()
