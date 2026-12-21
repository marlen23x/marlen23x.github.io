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
        "header": "Политика конфиденциальности",
        "anchor": "privacy",
    },
    "terms": {
        "id": "1jR1HNy5Z5ISPHpfeILVnHDiKivI5-NcAs8-snlA6eCw",
        "title": "Terms of Use",
        "header": "Условия использования",
        "anchor": "terms",
    },
    "privacy-policy-ru": {
        "id": "1W0KtBOifZryQD-Ot1QqzSMZJbh_Apz9_O_JbPBtnfuU",
        "title": "Политика конфиденциальности",
        "anchor": "privacy-ru",
    },
    "terms-ru": {
        "id": "1w5Y2Iqf409FjywoTcDNJIOhPGnDKNJxVMy9Pkz3Rx74",
        "title": "Пользовательское соглашение",
        "anchor": "terms-ru",
    },
    "delete-data": {
        "id": "1AJtgghTRmKXnnJfk0CAvR9BVAyIo7l4xqfBHuqmro6I",
        "title": "Delete Your Data",
        "anchor": "delete-data",
    },
    "delete-data-ru": {
        "id": "1KutMijzGpIJi_rg_YhtKs9trJT7zTzSDZPgCRLiyd9c",
        "title": "Удаление данных",
        "anchor": "delete-data-ru",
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


def convert(raw: str, prefix: str):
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

    # plain e-mail addresses -> mailto links (Google Docs drops mailto links on paste; keep every page alike)
    email_re = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
    for text in list(body.find_all(string=email_re)):
        if text.find_parent("a"):
            continue
        parts, last = [], 0
        for m in email_re.finditer(text):
            parts.append(NavigableString(text[last:m.start()]))
            a = soup.new_tag("a", href="mailto:" + m.group(0))
            a.string = m.group(0)
            parts.append(a)
            last = m.end()
        parts.append(NavigableString(text[last:]))
        for piece in parts:
            text.insert_before(piece)
        text.extract()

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
        h["id"] = f"{prefix}-{slug}"
        toc.append((h.name, slug, text))
    top = "h1" if any(t[0] == "h1" for t in toc) else "h2"
    toc = [(s, t) for name, s, t in toc if name == top]

    content = "".join(str(c) for c in body.contents
                      if not (isinstance(c, NavigableString) and not c.strip()))
    return doc_title, subtitle, content, toc


# App Store (iOS) documents: their own texts, separate from the Google Play ones above. Same anchors, so the page
# works like the main one; published at /appstore/ (Privacy Policy and Terms of Use only, no Delete-data tab).
IOS_DOCS = {
    "ios-privacy-policy": {"id": "1D6q1B2n1LSOo-QygvN94pwU7HBUnaazEauk2giT0z_o", "anchor": "privacy"},
    "ios-terms": {"id": "1J-mcNOp07JOIzq0THO0ZRx99Z9wkd-Z44VrNk_7LebA", "anchor": "terms"},
    "ios-privacy-policy-ru": {"id": "171_Tum525kgawKjaZ8BNvhjGglAxUSSmFr5HpUhc4BA", "anchor": "privacy-ru"},
    "ios-terms-ru": {"id": "1TnSKqfLQOd2frzcoHQ31P90C0kameZBHOLtBOrZAwYQ", "anchor": "terms-ru"},
}


def appstore_template(tpl):
    """The App Store page: the main template without the Delete-data tab, one folder down, no live Google Play text."""
    tpl = tpl.replace('href="assets/', 'href="../assets/').replace('src="assets/', 'src="../assets/')
    tpl = re.sub(r'\s*<a class="tab" href="#delete-data"[^\n]*</a>', "", tpl)
    tpl = re.sub(r'\s*<section class="doc" id="doc-delete-data(-ru)?"[^>]*>\s*\{\{DELETE-DATA(-RU)?\}\}\s*</section>', "", tpl)
    tpl = tpl.replace("<title>Helicopter Horizon — Privacy Policy &amp; Terms of Use</title>",
                      "<title>Helicopter Horizon (App Store) — Privacy Policy &amp; Terms of Use</title>")
    # The live-text service serves the Google Play documents only: the App Store page shows its own synced text.
    tpl = re.sub(r'var API = "[^"]*";', 'var API = "";', tpl)
    for left in ("{{DELETE-DATA}}", "{{DELETE-DATA-RU}}", 'href="#delete-data"'):
        if left in tpl:
            raise SystemExit("appstore template: delete-data part not removed")
    return tpl


def render(out, tpl, docs, local, synced):
    old = out.read_text(encoding="utf-8") if out.exists() else ""
    for key, cfg in docs.items():
        try:
            raw = ((local / f"{key}.html").read_text(encoding="utf-8")
                   if local else fetch(cfg["id"]))
            content = convert(raw, cfg["anchor"])[2]
            if len(content) < 200:
                raise ValueError("document looks empty")
        except Exception as e:
            # keep the previously published text of this document
            m = re.search(rf'<!--{key}-->(.*?)<!--/{key}-->', old, re.S)
            if not m:
                print(f"[{key}] failed, nothing to fall back to: {e}", file=sys.stderr)
                sys.exit(1)
            print(f"[{key}] fetch failed, keeping previous text: {e}", file=sys.stderr)
            content = m.group(1)
        tpl = tpl.replace("{{%s}}" % cfg["anchor"].upper(),
                          f"<!--{key}-->{content}<!--/{key}-->")
    new = tpl.replace("{{SYNCED}}", synced)
    strip = lambda s: re.sub(r'data-synced="[^"]*"', "", s)
    if strip(old) != strip(new):
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(new, encoding="utf-8")
        print(f"{out.relative_to(ROOT)} updated")
    else:
        print(f"{out.relative_to(ROOT)}: no changes")


def main():
    local = None
    if len(sys.argv) > 2 and sys.argv[1] == "--local":
        local = Path(sys.argv[2])
    synced = datetime.datetime.now(datetime.timezone.utc).strftime("%B %d, %Y")
    tpl = (ROOT / "scripts" / "template.html").read_text(encoding="utf-8")
    render(ROOT / "index.html", tpl, DOCS, local, synced)                                   # Google Play
    render(ROOT / "appstore" / "index.html", appstore_template(tpl), IOS_DOCS, local, synced)  # App Store

if __name__ == "__main__":
    main()
