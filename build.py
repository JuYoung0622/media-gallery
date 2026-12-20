#!/usr/bin/env python3
"""Build the static gallery.

Reads data.json, downloads every item's video_url to public/media/{id}.mp4
with curl, rewrites video_url to that local path, and writes public/index.html.

Data source, first one found:
  1. env GALLERY_DATA  (the JSON text itself, e.g. from a GitHub Actions secret)
  2. the file given as the first argument, or ./data.json

Expected shape (field names are matched loosely, see FIELD_ALIASES):
  {"items": [{"id": "a1", "title": "...", "category": "...",
              "poster": "https://...jpg", "video_url": "https://...mp4",
              "source": "https://..."}]}
A bare list of items also works.
"""
import html
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PUBLIC = ROOT / "public"
MEDIA = PUBLIC / "media"

FIELD_ALIASES = {
    "id": ["id", "slug", "key"],
    "title": ["title", "name", "caption"],
    "category": ["category", "categories", "tag", "tags", "group", "type"],
    "poster": ["poster", "poster_url", "thumbnail", "thumbnail_url", "thumb", "image", "cover"],
    "video_url": ["video_url", "video", "url", "src", "mp4"],
    "source": ["source", "source_url", "origin", "link", "page_url", "credit_url"],
}


def pick(item, field):
    for key in FIELD_ALIASES[field]:
        value = item.get(key)
        if value not in (None, "", []):
            return value
    return None


def load_data():
    raw = os.environ.get("GALLERY_DATA", "").strip()
    if raw:
        print("data: GALLERY_DATA environment variable")
        return json.loads(raw)
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "data.json"
    print(f"data: {path}")
    if not path.exists():
        sys.exit("::error::No gallery data. Set the GALLERY_DATA secret "
                 "(Settings > Secrets and variables > Actions) or add data.json.")
    return json.loads(path.read_text(encoding="utf-8"))


def safe_id(value, index):
    text = re.sub(r"[^A-Za-z0-9_-]+", "-", str(value or "")).strip("-")
    return text or f"item-{index + 1}"


def download(url, dest):
    if dest.exists() and dest.stat().st_size > 0:
        return True
    tmp = dest.with_suffix(".part")
    result = subprocess.run(
        ["curl", "-fsSL", "--retry", "3", "--retry-delay", "2",
         "--connect-timeout", "20", "--max-time", "900",
         "-A", "Mozilla/5.0 (static-gallery-build)", "-o", str(tmp), url],
        capture_output=True, text=True,
    )
    if result.returncode != 0 or not tmp.exists() or tmp.stat().st_size == 0:
        tmp.unlink(missing_ok=True)
        print(f"  ! download failed ({result.returncode}): {result.stderr.strip()[:200]}")
        return False
    tmp.rename(dest)
    return True


def normalize(data):
    items = data.get("items", []) if isinstance(data, dict) else data
    out, seen = [], set()
    for index, raw in enumerate(items):
        item_id = safe_id(pick(raw, "id"), index)
        while item_id in seen:
            item_id += "-dup"
        seen.add(item_id)
        category = pick(raw, "category") or "기타"
        if isinstance(category, list):
            category = category[0]
        out.append({
            "id": item_id,
            "title": str(pick(raw, "title") or item_id),
            "category": str(category),
            "poster": pick(raw, "poster"),
            "video_url": pick(raw, "video_url"),
            "source": pick(raw, "source"),
        })
    return out


def esc(value):
    return html.escape(str(value or ""), quote=True)


def render_tabs(items):
    categories = []
    for item in items:
        if item["category"] not in categories:
            categories.append(item["category"])
    tabs = [f'<button class="tab is-active" data-cat="*" role="tab" aria-selected="true">전체 <span>{len(items)}</span></button>']
    for cat in categories:
        n = sum(1 for i in items if i["category"] == cat)
        tabs.append(f'<button class="tab" data-cat="{esc(cat)}" role="tab" aria-selected="false">{esc(cat)} <span>{n}</span></button>')
    return "\n".join(tabs)


def render_card(item):
    poster = item["poster"]
    thumb = (f'<img src="{esc(poster)}" alt="" loading="lazy">' if poster else
             f'<video src="{esc(item["video_url"])}#t=0.5" preload="metadata" muted playsinline></video>')
    video = esc(item["video_url"])
    source = (f'<a class="source" href="{esc(item["source"])}" target="_blank" rel="noopener noreferrer">출처</a>'
              if item["source"] else "")
    return f'''<article class="card" data-cat="{esc(item["category"])}" data-id="{esc(item["id"])}">
  <button class="thumb" type="button" data-video="{video}" data-poster="{esc(poster)}" data-title="{esc(item["title"])}" aria-label="{esc(item["title"])} 재생">
    {thumb}<span class="play" aria-hidden="true"></span>
  </button>
  <div class="meta">
    <h2>{esc(item["title"])}</h2>
    <p class="cat">{esc(item["category"])}</p>
    <div class="actions">
      <a class="dl" href="{video}" download="{esc(item["id"])}.mp4">다운로드</a>
      {source}
    </div>
  </div>
</article>'''


def main():
    items = normalize(load_data())
    MEDIA.mkdir(parents=True, exist_ok=True)
    failed = 0
    for item in items:
        url = item["video_url"]
        if not url:
            continue
        print(f"- {item['id']}: {url}")
        if download(url, MEDIA / f"{item['id']}.mp4"):
            item["video_url"] = f"media/{item['id']}.mp4"
            item["local"] = True
        else:
            failed += 1
            item["local"] = False  # keep the original URL so the item still plays
    template = (ROOT / "template.html").read_text(encoding="utf-8")
    title = html.escape(os.environ.get("GALLERY_TITLE", "Gallery"))
    page = (template.replace("__TITLE__", title)
            .replace("__TABS__", render_tabs(items))
            .replace("__CARDS__", "\n".join(render_card(i) for i in items))
            .replace("__COUNT__", str(len(items))))
    (PUBLIC / "data.json").write_text(
        json.dumps({"items": items}, ensure_ascii=False, indent=2), encoding="utf-8")
    (PUBLIC / "index.html").write_text(page, encoding="utf-8")
    print(f"built {len(items)} items, {len(items) - failed} hosted locally, {failed} failed")
    if failed and os.environ.get("STRICT") == "1":
        sys.exit(1)


if __name__ == "__main__":
    main()
