#!/usr/bin/env python3
"""Build the static gallery.

Reads the gallery data, downloads every item's video to public/media/{id}.mp4
and its poster to public/media/{id}.jpg, rewrites both to those local paths,
and writes public/index.html and public/data.json.

Data source, first one found:
  1. env GALLERY_DATA  (the JSON text itself, e.g. from a GitHub Actions secret)
  2. the file given as the first argument, or ./data.json

Item fields (names matched loosely, see FIELD_ALIASES):
  id, title, category, poster, video_url, source, type
  type "image" (or an empty video_url) renders the poster only.
  type "youtube" (or a YouTube video_url) is fetched with yt-dlp unless
  public/media/{id}.mp4 already holds a real video.

Files already in public/media/ that pass the checks are not downloaded again.
Every failure goes to the log and to build_failed.txt; nothing falls back to
the original (hotlinked) URL. STRICT=1 makes any failure exit with status 1.
"""
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PUBLIC = ROOT / "public"
MEDIA = PUBLIC / "media"
FAILED_FILE = ROOT / "build_failed.txt"

REFERER = "https://jjtv.kr/"
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
MIN_BYTES = 15 * 1024          # smaller than this is treated as broken
WARN_BYTES = 900 * 1024 * 1024  # GitHub Pages sites are capped at 1 GB

FIELD_ALIASES = {
    "id": ["id", "slug", "key"],
    "title": ["title", "name", "caption"],
    "category": ["category", "categories", "tag", "tags", "group"],
    "poster": ["poster", "poster_url", "thumbnail", "thumbnail_url", "thumb", "image", "cover"],
    "video_url": ["video_url", "video", "src", "mp4"],
    "source": ["source", "source_url", "origin", "link", "page_url", "credit_url", "url"],
    "type": ["type", "kind", "media_type"],
}
YOUTUBE_ID = re.compile(r"(?:youtube\.com/(?:watch\?(?:.*&)?v=|shorts/|embed/)|youtu\.be/)([\w-]{6,})")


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


# ---------- file checks ----------

def is_video(path):
    if not path.exists() or path.stat().st_size < MIN_BYTES:
        return False
    head = path.read_bytes()[:12]
    return head[4:8] == b"ftyp" or head[:4] == b"\x1a\x45\xdf\xa3"  # MP4/MOV or WebM/MKV


def is_image(path):
    if not path.exists() or path.stat().st_size < 100:
        return False
    head = path.read_bytes()[:12]
    return (head[:3] == b"\xff\xd8\xff" or head[:8] == b"\x89PNG\r\n\x1a\n"
            or head[:6] in (b"GIF87a", b"GIF89a") or (head[:4] == b"RIFF" and head[8:12] == b"WEBP"))


# ---------- downloads ----------

def curl(url, dest, check):
    """Download url to dest; return None on success or a short reason."""
    if url.startswith(("media/", "/media/")):
        return None if check(dest) else f"local file missing or invalid: {dest.name}"
    tmp = dest.with_name(dest.name + ".part")
    result = subprocess.run(
        ["curl", "-fsSL", "--retry", "3", "--retry-delay", "2",
         "--connect-timeout", "20", "--max-time", "900",
         "-H", f"Referer: {REFERER}", "-H", f"User-Agent: {USER_AGENT}",
         "-o", str(tmp), url],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        tmp.unlink(missing_ok=True)
        return f"curl {result.returncode}: {result.stderr.strip()[:160]}"
    if not check(tmp):
        size = tmp.stat().st_size if tmp.exists() else 0
        tmp.unlink(missing_ok=True)
        return f"not a valid file ({size} bytes)"
    tmp.replace(dest)
    return None


def youtube(video_id, dest):
    if not shutil.which("yt-dlp"):
        return "yt-dlp is not installed"
    tmp = dest.with_name(dest.stem + ".part.mp4")
    last = ""
    for client in (None, "tv", "web_safari", "android", "ios", "mweb"):
        cmd = ["yt-dlp", "-q", "--no-warnings", "--no-playlist",
               "-f", "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[height<=1080][ext=mp4]/b[height<=1080]/b",
               "--merge-output-format", "mp4", "-o", str(tmp)]
        if client:
            cmd += ["--extractor-args", f"youtube:player_client={client}"]
        result = subprocess.run(cmd + [f"https://www.youtube.com/watch?v={video_id}"],
                                capture_output=True, text=True)
        if result.returncode == 0 and is_video(tmp):
            tmp.replace(dest)
            print(f"  video: yt-dlp ok (client {client or 'default'})")
            return None
        tmp.unlink(missing_ok=True)
        last = f"yt-dlp {result.returncode}: {result.stderr.strip()[-160:]}"
    return last


def page_video_urls(page_url):
    """Video URLs found on the item's source page (<video src>, <source src>, og:video, bare .mp4 links)."""
    if not page_url.startswith(("http://", "https://")):
        return []
    result = subprocess.run(
        ["curl", "-fsSL", "--max-time", "60", "-H", f"Referer: {REFERER}",
         "-H", f"User-Agent: {USER_AGENT}", page_url],
        capture_output=True, text=True, errors="ignore",
    )
    if result.returncode != 0:
        return []
    text = result.stdout
    found = re.findall(r'<(?:video|source)[^>]+src="([^"]+)"', text)
    found += re.findall(r'property="og:video(?::url|:secure_url)?"[^>]+content="([^"]+)"', text)
    found += re.findall(r'https?://[^"\'\s<>]+\.(?:mp4|webm)(?:\?[^"\'\s<>]*)?', text)
    urls = []
    for u in found:
        u = html.unescape(u)
        if u.startswith("//"):
            u = "https:" + u
        if u.startswith("http") and u not in urls:
            urls.append(u)
    return urls


def fetch_video(url, source, dest, taken=frozenset()):
    """Original URL, then the URLs on the source page, then the Wayback Machine.

    taken: other items' video URLs. A source page often holds several videos;
    those belong to other items and must not stand in for this one.
    """
    reasons = []
    reason = curl(url, dest, is_video)
    if not reason:
        return None
    reasons.append(f"original: {reason}")
    if url.startswith(("media/", "/media/")):
        return "; ".join(reasons)
    for alt in [u for u in page_video_urls(source) if u != url and u not in taken][:5]:
        if not curl(alt, dest, is_video):
            print(f"  video: recovered from source page {alt}")
            return None
    reasons.append("source page: no working video")
    if not curl(f"https://web.archive.org/web/2id_/{url}", dest, is_video):
        print("  video: recovered from Wayback Machine")
        return None
    reasons.append("wayback: no copy")
    return "; ".join(reasons)


# ---------- data ----------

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
        video = str(pick(raw, "video_url") or "").strip()
        kind = str(pick(raw, "type") or "").strip().lower()
        yt = YOUTUBE_ID.search(video) or YOUTUBE_ID.search(str(pick(raw, "source") or ""))
        if kind == "image" or (not video and kind != "youtube"):
            kind = "image"
        elif kind == "youtube" or (video and YOUTUBE_ID.search(video)):
            kind = "youtube"
        else:
            kind = "video"
        out.append({
            "id": item_id,
            "title": str(pick(raw, "title") or item_id),
            "category": str(category),
            "poster": str(pick(raw, "poster") or "").strip(),
            "video_url": video,
            "original_url": video,
            "source": str(pick(raw, "source") or "").strip(),
            "type": kind,
            "youtube_id": yt.group(1) if (kind == "youtube" and yt) else None,
        })
    return out


def drop_wrong_duplicates(items):
    """Delete local videos that are byte-identical across items with different
    original URLs: one of them was filled with another item's video. The
    files are fetched again, each from its own URL."""
    by_hash = {}
    for item in items:
        f = MEDIA / f"{item['id']}.mp4"
        if item["type"] == "video" and is_video(f):
            digest = hashlib.sha1(f.read_bytes()).hexdigest()
            by_hash.setdefault(digest, []).append(item)
    for group in by_hash.values():
        if len({i["video_url"] for i in group}) > 1:
            names = ", ".join(i["id"] for i in group)
            print(f"identical files for different URLs, fetching again: {names}")
            for i in group:
                (MEDIA / f"{i['id']}.mp4").unlink()


def fetch_media(items):
    """Make every video and poster local. Returns (failure lines, YouTube embed lines)."""
    failures, embeds = [], []
    drop_wrong_duplicates(items)
    for item in items:
        iid = item["id"]
        print(f"- {iid} [{item['type']}]")

        if item["type"] != "image":
            dest = MEDIA / f"{iid}.mp4"
            if is_video(dest):
                print("  video: already local")
                reason = None
            elif item["type"] == "youtube":
                dest.unlink(missing_ok=True)  # drops an earlier non-video file
                reason = (youtube(item["youtube_id"], dest) if item["youtube_id"]
                          else "no YouTube id in video_url or source")
            else:
                dest.unlink(missing_ok=True)
                taken = {i["original_url"] for i in items if i is not item and i["original_url"]}
                reason = fetch_video(item["video_url"], item["source"], dest, taken)
            if reason and item["type"] == "youtube" and item["youtube_id"]:
                # Not archived: play through YouTube's own player while the video exists there.
                embeds.append(f"{iid}\tvideo\t{item['video_url']}\tYOUTUBE EMBED (not archived): {reason}")
                print(f"  ~ video not archived, using YouTube embed: {reason}")
                item["video_url"] = ""
                item["embed"] = f"https://www.youtube-nocookie.com/embed/{item['youtube_id']}"
                reason = None
            elif reason:
                failures.append(f"{iid}\tvideo\t{item['video_url']}\t{reason}")
                print(f"  ! video failed: {reason}")
                item["video_url"] = ""
                item["broken"] = True
            elif "embed" not in item:
                item["video_url"] = f"media/{iid}.mp4"

        poster = item["poster"]
        if not poster and item["youtube_id"]:
            poster = f"https://i.ytimg.com/vi/{item['youtube_id']}/hqdefault.jpg"
        if poster:
            dest = MEDIA / f"{iid}.jpg"
            reason = None if is_image(dest) else curl(poster, dest, is_image)
            if reason:
                failures.append(f"{iid}\tposter\t{poster}\t{reason}")
                print(f"  ! poster failed: {reason}")
                item["poster"] = ""
            else:
                item["poster"] = f"media/{iid}.jpg"
        elif item["type"] == "image":
            failures.append(f"{iid}\tposter\t\timage item has no poster")
            print("  ! image item has no poster")
            item["broken"] = True
    return failures, embeds


# ---------- rendering ----------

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


VIDEO_ATTRS = 'referrerpolicy="no-referrer" preload="metadata" muted playsinline controls'


def render_card(item):
    poster, video, title = item["poster"], item["video_url"], item["title"]
    source = (f'<a class="source" href="{esc(item["source"])}" target="_blank" rel="noopener noreferrer">출처</a>'
              if item["source"] else "")
    if item.get("embed"):
        thumb = (f'<img src="{esc(poster)}" alt="" loading="lazy">' if poster
                 else '<span class="missing">YouTube</span>')
        opener = (f'<button class="thumb" type="button" data-kind="embed" data-embed="{esc(item["embed"])}" '
                  f'data-title="{esc(title)}" aria-label="{esc(title)} 재생">'
                  f'{thumb}<span class="play" aria-hidden="true"></span></button>')
        return f'''<article class="card" data-cat="{esc(item["category"])}" data-id="{esc(item["id"])}">
  {opener}
  <div class="meta">
    <h2>{esc(title)}</h2>
    <p class="cat">{esc(item["category"])}</p>
    <div class="actions">
      {source or f'<a class="source" href="https://www.youtube.com/watch?v={esc(item["youtube_id"])}" target="_blank" rel="noopener noreferrer">YouTube</a>'}
    </div>
  </div>
</article>'''
    if item["type"] == "image" or not video:
        kind = "image" if item["type"] == "image" else "broken"
        thumb = (f'<img src="{esc(poster)}" alt="{esc(title)}" loading="lazy">' if poster
                 else '<span class="missing">이미지 없음</span>')
        note = '<p class="broken-note">영상을 가져오지 못했어요</p>' if kind == "broken" else ""
        opener = (f'<button class="thumb" type="button" data-kind="image" data-poster="{esc(poster)}" '
                  f'data-title="{esc(title)}" aria-label="{esc(title)} 크게 보기">{thumb}</button>'
                  if poster else f'<div class="thumb">{thumb}</div>')
        download = ""
    else:
        thumb = (f'<img src="{esc(poster)}" alt="" loading="lazy">' if poster else
                 f'<video src="{esc(video)}#t=0.5" {VIDEO_ATTRS.replace(" controls", "")}></video>')
        opener = (f'<button class="thumb" type="button" data-kind="video" data-video="{esc(video)}" '
                  f'data-poster="{esc(poster)}" data-title="{esc(title)}" aria-label="{esc(title)} 재생">'
                  f'{thumb}<span class="play" aria-hidden="true"></span></button>')
        note = ""
        download = f'<a class="dl" href="{esc(video)}" download="{esc(item["id"])}.mp4">다운로드</a>'
    return f'''<article class="card" data-cat="{esc(item["category"])}" data-id="{esc(item["id"])}">
  {opener}
  <div class="meta">
    <h2>{esc(title)}</h2>
    <p class="cat">{esc(item["category"])}</p>{note}
    <div class="actions">
      {download}
      {source}
    </div>
  </div>
</article>'''


# ---------- checks ----------

def folder_size(path):
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())


def verify(items):
    """Return problems: non-local video URLs and media files under 15 KB."""
    problems = []
    for item in items:
        if item["type"] != "image" and item["video_url"] and not item["video_url"].startswith("media/"):
            problems.append(f"{item['id']}\tvideo_url not local: {item['video_url']}")
    for f in sorted(MEDIA.glob("*.mp4")):
        if f.stat().st_size < MIN_BYTES:
            problems.append(f"{f.name}\tunder 15KB ({f.stat().st_size} bytes)")
    return problems


def main():
    strict = os.environ.get("STRICT") == "1"
    items = normalize(load_data())
    MEDIA.mkdir(parents=True, exist_ok=True)
    for stale in MEDIA.glob("*.part*"):
        stale.unlink()

    failures, embeds = fetch_media(items)

    template = (ROOT / "template.html").read_text(encoding="utf-8")
    title = html.escape(os.environ.get("GALLERY_TITLE", "Gallery"))
    page = (template.replace("__TITLE__", title)
            .replace("__TABS__", render_tabs(items))
            .replace("__CARDS__", "\n".join(render_card(i) for i in items))
            .replace("__COUNT__", str(len(items))))
    public_items = [{k: v for k, v in i.items() if k not in ("youtube_id", "broken", "original_url")} for i in items]
    (PUBLIC / "data.json").write_text(
        json.dumps({"items": public_items}, ensure_ascii=False, indent=2), encoding="utf-8")
    (PUBLIC / "index.html").write_text(page, encoding="utf-8")

    problems = verify(items)
    videos = [i for i in items if i["type"] != "image"]
    local = sum(1 for i in videos if i["video_url"].startswith("media/"))
    embedded = sum(1 for i in videos if i.get("embed"))
    size = folder_size(PUBLIC)

    print()
    print(f"items {len(items)}: videos {len(videos)} ({local} local, {embedded} YouTube embed, "
          f"{len(videos) - local - embedded} failed), images {len(items) - len(videos)}")
    print(f"public/ total: {size / 1048576:.1f} MB")
    if size > WARN_BYTES:
        print(f"::warning::public/ is {size / 1048576:.0f} MB; GitHub Pages sites are limited to 1 GB")

    lines = failures + [f"CHECK\t{p}" for p in problems]
    if embeds:
        print(f"\n{len(embeds)} YouTube items play through YouTube's player (not archived):")
        for line in embeds:
            print("  " + line)
    if lines or embeds:
        FAILED_FILE.write_text("\n".join(lines + embeds) + "\n", encoding="utf-8")
    if lines:
        print(f"\n{len(failures)} download failures, {len(problems)} check problems "
              f"(written to {FAILED_FILE.name}):")
        for line in lines:
            print("  " + line)
        if strict:
            sys.exit("::error::Build failed under STRICT=1; see build_failed.txt")
    elif not embeds:
        FAILED_FILE.unlink(missing_ok=True)
        print("all media local and valid")


if __name__ == "__main__":
    main()
