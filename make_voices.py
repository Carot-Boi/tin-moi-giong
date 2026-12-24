"""Đọc sẵn các tin của https://bantinmoi.pages.dev bằng VieNeu-TTS → thư mục site/ (đưa lên GitHub Pages).

  python make_voices.py --plan       # tìm tin cần đọc, ghi todo.json; chia phần cho nhiều máy (GITHUB_OUTPUT)
  python make_voices.py --read 0/6   # đọc phần thứ 0 trong 6 phần của todo.json → parts/
  python make_voices.py --publish    # tải lại MP3 đã có từ GitHub Pages, ghép với parts/ → site/
  python make_voices.py              # làm cả ba bước trên một máy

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
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from pathlib import Path

import httpx

SITE = os.environ.get("SITE_URL", "https://bantinmoi.pages.dev").rstrip("/")
PAGES = os.environ.get("PAGES_URL", "https://carot-boi.github.io/tin-moi-giong").rstrip("/")
VOICE = os.environ.get("VOICE", "Hải Đăng")
BUDGET_S = int(os.environ.get("BUDGET_S", "2400"))   # mỗi lần chạy đọc tối đa ~40 phút, còn lại để lần sau
MAX_FAILS = 3   # chừng này tin đầu đều lỗi thì báo đỏ, không đưa bộ giọng thiếu lên web
PER_SHARD = 5   # mỗi máy đọc khoảng chừng này tin (~15 giây một tin)
MAX_SHARDS = 6
OUT = Path("site")
PARTS = Path("parts")
TODO = Path("todo.json")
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


def get_json(client: httpx.Client, url: str) -> dict | None:
    """None = chưa có file (404). Lỗi khác thì dừng: coi nhầm là "chưa có giọng nào" sẽ xoá sạch bộ giọng."""
    r = get_retry(client, f"{url}?t={int(time.time())}")
    if r is not None and r.status_code == 404:
        return None
    if r is None or r.status_code != 200:
        sys.exit(f"Không tải được {url}")
    return r.json()


def find_work(client: httpx.Client) -> tuple[dict, list, int]:
    """(giọng đang có của tin còn trên web, tin cần đọc [mã, lời, hash], số giọng cũ bỏ đi)."""
    latest = get_json(client, f"{SITE}/data/latest.json")
    if not latest:
        sys.exit("Không tải được latest.json")
    sources = latest.get("sources", {})
    old = (get_json(client, f"{PAGES}/index.json") or {}).get("items", {})
    keep, todo = {}, []
    for a in sorted(latest.get("articles", []), key=lambda a: a.get("fetched_at", ""), reverse=True):
        text = text_of(a, sources)
        h = digest(text)
        if a["id"] in old:
            keep[a["id"]] = old[a["id"]]   # lời đã đổi thì vẫn giữ giọng cũ cho tới khi đọc lại xong
        if old.get(a["id"], {}).get("hash") != h:
            todo.append([a["id"], text, h])
    return keep, todo, len(set(old) - set(keep))


def plan() -> None:
    with httpx.Client(timeout=60, follow_redirects=True) as client:
        keep, todo, dropped = find_work(client)
    print(f"Có sẵn {len(keep)} · cần đọc {len(todo)} · bỏ {dropped}")
    TODO.write_text(json.dumps(todo, ensure_ascii=False), encoding="utf-8")
    n = min(MAX_SHARDS, -(-len(todo) // PER_SHARD))
    if gh := os.environ.get("GITHUB_OUTPUT"):
        with open(gh, "a") as f:
            f.write(f"todo={len(todo)}\nchanged={int(bool(todo or dropped))}\n")
            f.write(f"shards={json.dumps([f'{i}/{n}' for i in range(n)])}\n")


def read(shard: str) -> None:
    i, n = map(int, shard.split("/"))
    todo = json.loads(TODO.read_text(encoding="utf-8"))[i::n]   # xen kẽ: máy nào cũng đọc tin mới nhất trước
    PARTS.mkdir(exist_ok=True)

    import voice  # chỉ nạp thư viện giọng khi thật sự cần đọc

    t0 = time.time()
    items, failed = {}, 0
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
            if not items and failed >= min(MAX_FAILS, len(todo)):   # hỏng thư viện/mô hình chứ không phải một tin lỗi
                sys.exit(f"{failed} tin đầu đều lỗi: dừng, giữ nguyên bộ giọng đang có trên web")
            continue
        (PARTS / f"{aid}.mp3").write_bytes(data)
        items[aid] = {"bytes": len(data), "duration_s": round(len(data) * 8 / BITRATE), "hash": h}
        print(f"  {aid}: {items[aid]['duration_s']}s âm thanh, tạo mất {time.time() - t:.1f}s", flush=True)
    (PARTS / f"phan-{i}.json").write_text(json.dumps(items), encoding="utf-8")


def publish() -> None:
    new = {}
    for f in PARTS.glob("phan-*.json"):
        new |= json.loads(f.read_text(encoding="utf-8"))
    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "a").mkdir(parents=True)
    items = {}
    for aid, meta in new.items():
        shutil.copy(PARTS / f"{aid}.mp3", OUT / "a" / f"{aid}.mp3")
        items[aid] = meta

    with httpx.Client(timeout=60, follow_redirects=True) as client:
        keep = {k: v for k, v in find_work(client)[0].items() if k not in new}

        def fetch(aid: str) -> bool:   # Pages mỗi lần deploy là trọn bộ → tải lại file cũ
            r = get_retry(client, f"{PAGES}/a/{aid}.mp3")   # tải hỏng thì lần sau đọc lại tin đó
            if r is None or r.status_code != 200 or not r.headers.get("content-type", "").startswith("audio"):
                return False
            (OUT / "a" / f"{aid}.mp3").write_bytes(r.content)
            return True

        with ThreadPoolExecutor(12) as pool:
            got = list(pool.map(fetch, keep))
    items |= {aid: meta for (aid, meta), ok in zip(keep.items(), got) if ok}
    print(f"Tải lại {sum(got)}/{len(keep)} file")
    if sum(got) < len(keep) * 0.9:
        sys.exit("Tải lại thiếu quá nhiều giọng cũ: dừng, giữ nguyên bộ giọng đang có trên web")

    index = {"voice": VOICE, "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "items": items}
    (OUT / "index.json").write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    (OUT / "index.html").write_text(
        f'<!doctype html><meta charset="utf-8"><title>Tin Mới · giọng đọc</title>'
        f'<p>Giọng đọc {VOICE} (VieNeu-TTS) cho <a href="{SITE}">{SITE}</a>: {len(items)} tin.</p>',
        encoding="utf-8")
    print(f"Xong: {len(items)} tin có giọng đọc")


def main() -> None:
    args = sys.argv[1:]
    if "--plan" in args:
        plan()
    elif "--read" in args:
        read(args[args.index("--read") + 1])
    elif "--publish" in args:
        publish()
    else:
        plan()
        if json.loads(TODO.read_text(encoding="utf-8")):
            read("0/1")
        publish()


if __name__ == "__main__":
    main()
