#!/usr/bin/env python3
import os, re, json, subprocess, hashlib, pathlib, urllib.request, sys

ROOT = pathlib.Path(__file__).resolve().parent
DATA, INBOX, FAIL = ROOT/"data.json", ROOT/"inbox.txt", ROOT/"inbox_failed.txt"
MEDIA = ROOT/"public"/"media"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
REF = "https://jjtv.kr/"

def fetch(url):
    r = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": REF})
    return urllib.request.urlopen(r, timeout=60).read().decode("utf-8", "ignore")

def download(url, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["curl", "-sSL", "--retry", "3", "--retry-delay", "2",
                    "-H", "Referer: " + REF, "-H", "User-Agent: " + UA,
                    "-o", str(dest), url], check=False)
    return dest.exists() and dest.stat().st_size > 15000

def ytdlp(url, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["yt-dlp", "-q", "--no-warnings", "-f",
                    "bv*[height<=1080]+ba/b[height<=1080]/b",
                    "--merge-output-format", "mp4", "-o", str(dest), url], check=False)
    return dest.exists() and dest.stat().st_size > 15000

def parse_line(line):
    parts = [p.strip() for p in line.split("|")]
    url = parts[0]
    cat = parts[1] if len(parts) > 1 and parts[1] else "기타"
    title = parts[2] if len(parts) > 2 and parts[2] else ""
    videos, poster = [], ""

    if re.search(r"\.(mp4|webm)(\?|$)", url):
        videos = [url]
        poster = re.sub(r"_0\.(mp4|webm)$", "_0000.jpg", url)
    elif "youtu" in url:
        m = re.search(r"(?:v=|/shorts/|youtu\.be/)([\w-]{6,})", url)
        if not m: raise ValueError("youtube id 없음")
        vid = m.group(1)
        videos = ["yt:" + vid]
        poster = f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
        title = title or "YouTube " + vid
    else:
        html = fetch(url)
        videos = re.findall(r'<video[^>]+src="([^"]+\.(?:mp4|webm))"', html)
        og = re.search(r'property="og:image"[^>]+content="([^"]+)"', html)
        ot = re.search(r'property="og:title"[^>]+content="([^"]+)"', html)
        poster = og.group(1) if og else ""
        title = title or (ot.group(1) if ot else "제목 없음")
    return cat, title, videos, poster

def main():
    data = {"items": []}
    if DATA.exists():
        try: data = json.loads(DATA.read_text(encoding="utf-8"))
        except Exception: pass
    items = data.get("items", [])
    seen = {i.get("source") for i in items}
    fails, added, total = [], 0, 0

    lines = INBOX.read_text(encoding="utf-8").splitlines() if INBOX.exists() else []
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"): continue
        if line.split("|")[0].strip() in seen:
            print("skip(중복):", line); continue
        try:
            cat, title, videos, poster = parse_line(line)
            if not videos: raise ValueError("영상 없음")
            hid = hashlib.sha1(line.encode()).hexdigest()[:10]
            for n, v in enumerate(videos):
                iid = f"i{hid}_{n}"
                dest = MEDIA/f"{iid}.mp4"
                ok = ytdlp(v[3:], dest) if v.startswith("yt:") else download(v, dest)
                if not ok: fails.append(line); print("fail:", v); continue
                items.append({"id": iid, "title": title, "category": cat,
                              "poster": poster, "video_url": f"media/{iid}.mp4",
                              "source": line.split("|")[0].strip(), "type": "mp4"})
                added += 1; total += dest.stat().st_size
                print("ok:", iid, title)
        except Exception as e:
            fails.append(line); print("fail:", line, e)

    DATA.write_text(json.dumps({"items": items}, ensure_ascii=False, indent=2), encoding="utf-8")
    if fails: FAIL.write_text("\n".join(fails) + "\n", encoding="utf-8")
    INBOX.write_text("", encoding="utf-8")
    print(f"추가 {added}건 / 누적 {len(items)}건 / 신규 {total/1048576:.1f}MB")
    if total > 900*1048576: print("경고: Pages 1GB 한도 근접")

main()
