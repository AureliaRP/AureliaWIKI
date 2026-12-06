"""Publish the wiki's bundled article data as individually addressable HTML."""
from argparse import ArgumentParser
import base64
import gzip
from html import escape, unescape
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
from urllib.parse import quote, unquote
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
ORIGIN = "https://wiki.projectaurelia.ru"
HOME = "Aurelia Вики"
ARTICLE_INDEX = "Все статьи"

DATA = ("wiki-pages", "wiki-images", "wiki-redirects", "wiki-external-redirects")


def data_block(identifier):
    return re.compile(r'<script\b[^>]*\bid="' + identifier + r'"[^>]*>(.*?)</script>', re.S)


class Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.chunks = []

    def handle_data(self, data):
        self.chunks.append(data)

    def text(self):
        return " ".join("".join(self.chunks).split())


def describe(markup, default):
    for paragraph in re.findall(r"<p(?:\s[^>]*)?>(.*?)</p>", markup, flags=re.S | re.I):
        parser = Text()
        parser.feed(paragraph)
        line = parser.text()
        if len(line) >= 55:
            return line if len(line) <= 165 else line[:162].rsplit(" ", 1)[0] + "…"
    return default


def script_json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")


def build(output):
    source = (ROOT / "index.html").read_text(encoding="utf-8")
    blocks = {name: data_block(name).search(source)[1] for name in DATA}
    pages = json.loads(gzip.decompress(base64.b64decode(blocks["wiki-pages"])))
    images = json.loads(blocks["wiki-images"])
    redirects = json.loads(blocks["wiki-redirects"])
    external = json.loads(blocks["wiki-external-redirects"])

    slugs = {title: title.replace('"', "").replace(" ", "_") for title in pages if title != HOME}
    if len(set(slugs.values())) != len(slugs) or any(
        not slug or slug in {".", ".."} or "/" in slug or "\\" in slug for slug in slugs.values()
    ):
        raise ValueError("An article title needs a unique URL slug")
    paths = {title: "/wiki/" + quote(slug, safe="") + "/" for title, slug in slugs.items()}
    paths[HOME] = "/"
    all_paths = {**paths, ARTICLE_INDEX: "/articles/"}

    for image in images.values():
        if image.get("local"):
            image["local"] = "/" + image["local"].lstrip("/")

    def rewrite_link(match):
        title, _, section = unescape(match[1]).partition("#")
        title = unquote(title) or HOME
        seen = set()
        while title in redirects and title not in seen:
            seen.add(title)
            title, anchor = redirects[title]
            section = section or quote(anchor, safe="")
        if title in external:
            address = external[title]
        else:
            address = all_paths[title]
            if section:
                address += "#" + quote(unquote(section), safe="")
        return 'href="' + escape(address, quote=True) + '"'

    def rewrite_image(match):
        image = images.get(unescape(match[2]), {})
        address = image.get("local") or image.get("fallback")
        if not address:
            return match[0]
        return match[1] + ' src="' + escape(address, quote=True) + '" loading="lazy" decoding="async" referrerpolicy="no-referrer">'

    styles = re.search(r"<style>(.*?)</style>", source, flags=re.S)
    code = re.search(r"<script>(.*?)</script>", source, flags=re.S)
    mark = re.search(r"data:image/png;base64,([A-Za-z0-9+/=]+)", source)
    css = styles[1].strip().replace(".desktop-notice h1", ".desktop-notice-title")
    shell = source.replace(styles[0], '<link rel="stylesheet" href="/wiki-static/site.css">')
    shell = shell.replace(code[0], '<script src="/wiki-static/site.js" defer></script>')
    shell = shell.replace(mark[0], "/wiki-static/mark.png")
    for name in DATA:
        shell = data_block(name).sub("", shell)
    shell = shell.replace("<title>project:aurelia</title>", "@@METADATA@@")
    shell = shell.replace("img-src 'self'", "connect-src 'self'; img-src 'self'")
    shell = shell.replace("style-src 'unsafe-inline'", "style-src 'self' 'unsafe-inline'")
    shell = shell.replace("script-src 'unsafe-inline'", "script-src 'self'")
    shell = shell.replace('<main class="desktop-notice">', '<section class="desktop-notice" aria-label="Версия для ПК">')
    shell = shell.replace('<h1>На ПК пока не сделали :(</h1>', '<p class="desktop-notice-title">На ПК пока не сделали :(</p>')
    shell = shell.replace('  </main>\n  <a class="skip"', '  </section>\n  <a class="skip"', 1)
    shell = re.sub(r'<main class="page" id="wiki-page" tabindex="-1">\s*<noscript>.*?</noscript>\s*</main>',
                   '@@BODY@@', shell, count=1, flags=re.S)
    shell = re.sub(r'href="#/([^"]*)"', rewrite_link, shell)
    if shell.count("@@METADATA@@") != 1 or shell.count("@@BODY@@") != 1:
        raise ValueError("Wiki shell slots are missing")

    static = output / "wiki-static"
    static.mkdir(parents=True, exist_ok=True)
    (static / "mark.png").write_bytes(base64.b64decode(mark[1]))
    (static / "site.css").write_text(css + "\n", encoding="utf-8")
    (static / "site.js").write_text(code[1].strip() + "\n", encoding="utf-8")
    catalog = {"paths": paths, "images": images, "redirects": redirects, "externalRedirects": external}
    (static / "catalog.json").write_text(script_json(catalog), encoding="utf-8")
    shutil.copytree(ROOT / "images", output / "images", dirs_exist_ok=True)

    def page(title, markup, destination, view):
        article = view == "article"
        label = f"{title} - project:aurelia" if title != HOME else "project:aurelia"
        default = "Энциклопедия государств, народов и истории вымышленного мира Аурелии."
        description = describe(markup, default)
        canonical = ORIGIN + all_paths[title]
        metadata = (
            f"<title>{escape(label)}</title>\n"
            f'  <meta name="description" content="{escape(description, quote=True)}">\n'
            f'  <link rel="canonical" href="{escape(canonical, quote=True)}">'
        )
        markup = re.sub(r'href="#/([^"]*)"', rewrite_link, markup)
        markup = re.sub(r'(<img\b[^>]*\bdata-asset="([^"]*)"[^>]*)>', rewrite_image, markup)
        body = (
            f'<main class="page" id="wiki-page" tabindex="-1" data-view="{view}">{markup}</main>\n'
            f'<script type="application/json" id="wiki-context">{script_json({"title": title, "article": article})}</script>'
        )
        destination.mkdir(parents=True, exist_ok=True)
        result = shell.replace("@@METADATA@@", metadata).replace("@@BODY@@", body)
        (destination / "index.html").write_text(result, encoding="utf-8")

    for title, markup in pages.items():
        destination = output if title == HOME else output / "wiki" / slugs[title]
        page(title, markup, destination, "index" if title == HOME else "article")

    links = "".join(
        f'<li><a href="{paths[title]}">{escape(title if title != HOME else "project:aurelia")}</a></li>'
        for title in pages
    )
    page(ARTICLE_INDEX, f'<h1>Все статьи</h1><ul class="search-list">{links}</ul>',
         output / "articles", "search")

    sitemap = ET.Element("urlset", xmlns="http://www.sitemaps.org/schemas/sitemap/0.9")
    for path in all_paths.values():
        ET.SubElement(ET.SubElement(sitemap, "url"), "loc").text = ORIGIN + path
    ET.indent(sitemap)
    ET.ElementTree(sitemap).write(output / "sitemap.xml", encoding="utf-8", xml_declaration=True)
    (output / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {ORIGIN}/sitemap.xml\n", encoding="utf-8")
    key = (ROOT / "scripts" / "indexnow.txt").read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"[a-f0-9]{32}", key):
        raise ValueError("Invalid IndexNow verification key")
    (output / f"{key}.txt").write_text(key, encoding="utf-8")
    print(f"Built {len(pages)} wiki pages and the article index")


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("output", type=Path)
    build(parser.parse_args().output)
