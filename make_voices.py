"""Đọc sẵn các tin của https://bantinmoi.pages.dev bằng VieNeu-TTS → thư mục site/ (đưa lên GitHub Pages).

  python make_voices.py --plan   # chỉ đếm số tin cần đọc (không cần thư viện giọng), ghi todo=N vào GITHUB_OUTPUT
  python make_voices.py          # tải lại MP3 đã có từ GitHub Pages, đọc tin mới, ghi site/index.json

site/a/<mã tin>.mp3 · site/index.json = {"voice", "updated_at", "items": {mã tin: {"bytes", "duration_s", "hash"}}}
Chỉ giữ tin còn trên trang chủ (khoảng 3 ngày gần nhất).
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from pathlib import Path

import httpx

SITE = os.environ.get("SITE_URL", "https://bantinmoi.pages.dev").rstrip("/")
PAGES = os.environ.get("PAGES_URL", "https://carot-boi.github.io/tin-moi-giong").rstrip("/")
VOICE = os.environ.get("VOICE", "Hải Đăng")
BUDGET_S = int(os.environ.get("BUDGET_S", "2400"))   # mỗi lần chạy đọc tối đa ~40 phút, còn lại để lần sau
MAX_FAILS = 3   # chừng này tin đầu đều lỗi thì báo đỏ, không đưa bộ giọng thiếu lên web
OUT = Path("site")
BITRATE = 48_000
TZ = ZoneInfo("Asia/Ho_Chi_Minh")


def spoken_time(iso: str | None) -> str:
    """"lúc 7 giờ 5 ngày 9 tháng 12" theo giờ Việt Nam."""
    if not iso:
        return ""
    t = datetime.fromisoformat(iso).astimezone(TZ)
    minute = f"{t.minute} " if t.minute else ""
    return f"lúc {t.hour} giờ {minute}ngày {t.day} tháng {t.month}"


def text_of(a: dict, sources: dict) -> str:
    name = a.get("publisher") or (sources.get(a.get("source_id")) or {}).get("name") or a.get("source_id", "")
    when = spoken_time(a.get("published_at"))
    when = f", đăng {when}" if when else ""
    return f"Tin từ {name}{when}. {a.get('title_vi', '').strip()}. {a.get('summary_vi', '').strip()}"


def digest(text: str) -> str:
    return hashlib.sha1(f"{VOICE}|{text}".encode("utf-8")).hexdigest()[:12]


def get_json(client: httpx.Client, url: str, default):
    try:
        r = client.get(url, params={"t": int(time.time())})
        return r.json() if r.status_code == 200 else default
    except (httpx.HTTPError, ValueError):
        return default


def get_retry(client: httpx.Client, url: str, tries: int = 3):
    """Mạng GitHub đôi khi ngắt giữa chừng: thử lại vài lần thay vì làm hỏng cả lượt. None nếu vẫn lỗi."""
    for i in range(tries):
        try:
            return client.get(url)
        except httpx.HTTPError as e:
            if i == tries - 1:
                print(f"  bỏ qua {url}: {e}")
                return None
            time.sleep(2 * (i + 1))


def plan(client: httpx.Client):
    latest = get_json(client, f"{SITE}/data/latest.json", None)
    if not latest:
        sys.exit("Không tải được latest.json")
    sources = latest.get("sources", {})
    old = get_json(client, f"{PAGES}/index.json", {}).get("items", {})
    keep, todo = {}, []
    for a in sorted(latest.get("articles", []), key=lambda a: a.get("fetched_at", ""), reverse=True):
        text = text_of(a, sources)
        h = digest(text)
        if old.get(a["id"], {}).get("hash") == h:
            keep[a["id"]] = old[a["id"]]
        else:
            todo.append((a["id"], text, h))
    dropped = len(set(old) - set(keep) - {i for i, _, _ in todo})
    return keep, todo, dropped


def main() -> None:
    with httpx.Client(timeout=60, follow_redirects=True) as client:
        keep, todo, dropped = plan(client)
        print(f"Có sẵn {len(keep)} · cần đọc {len(todo)} · bỏ {dropped}")
        if "--plan" in sys.argv:
            if gh := os.environ.get("GITHUB_OUTPUT"):
                with open(gh, "a") as f:
                    f.write(f"todo={len(todo)}\nchanged={int(bool(todo or dropped))}\n")
            return

        if OUT.exists():
            shutil.rmtree(OUT)
        (OUT / "a").mkdir(parents=True)
        items = {}
        for aid, meta in keep.items():   # Pages mỗi lần deploy là trọn bộ → tải lại file cũ
            r = get_retry(client, f"{PAGES}/a/{aid}.mp3")   # tải hỏng thì lần sau đọc lại tin đó
            if r is not None and r.status_code == 200 and r.headers.get("content-type", "").startswith("audio"):
                (OUT / "a" / f"{aid}.mp3").write_bytes(r.content)
                items[aid] = meta
        print(f"Tải lại {len(items)}/{len(keep)} file")

    import voice  # chỉ nạp thư viện giọng khi thật sự cần đọc

    t0 = time.time()
    made = failed = 0
    for aid, text, h in todo:
        if time.time() - t0 > BUDGET_S:
            print("Hết thời gian của lần chạy này, phần còn lại để lần sau")
            break
        t = time.time()
        try:
            data = voice.synth_mp3([text], VOICE)
        except Exception as e:  # một tin lỗi không làm hỏng cả lượt
            print(f"  lỗi {aid}: {e}")
            failed += 1
            if not made and failed >= MAX_FAILS:   # hỏng thư viện/mô hình chứ không phải một tin lỗi
                sys.exit(f"{failed} tin đầu đều lỗi: dừng, giữ nguyên bộ giọng đang có trên web")
            continue
        made += 1
        (OUT / "a" / f"{aid}.mp3").write_bytes(data)
        items[aid] = {"bytes": len(data), "duration_s": round(len(data) * 8 / BITRATE), "hash": h}
        print(f"  {aid}: {items[aid]['duration_s']}s âm thanh, tạo mất {time.time() - t:.1f}s", flush=True)

    index = {"voice": VOICE, "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "items": items}
    (OUT / "index.json").write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    (OUT / "index.html").write_text(
        f'<!doctype html><meta charset="utf-8"><title>Tin Mới · giọng đọc</title>'
        f'<p>Giọng đọc {VOICE} (VieNeu-TTS) cho <a href="{SITE}">{SITE}</a>: {len(items)} tin.</p>',
        encoding="utf-8")
    print(f"Xong: {len(items)} tin có giọng đọc")


if __name__ == "__main__":
    main()
