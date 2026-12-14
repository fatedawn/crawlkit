"""抓指定 L 站帖子的正文（复用 crawlkit 的 bsk engine，绕开 tab 争用）。"""
import json
import re
import sys

from crawlkit.config import load_profile
from crawlkit.engines import build_engine

IDS = [int(x) for x in sys.argv[2:]] or [3195056, 3307679]


def clean(html: str, n: int = 900) -> str:
    txt = re.sub(r"<[^>]+>", " ", html or "")
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt[:n]


def main() -> int:
    prof = load_profile(sys.argv[1] if len(sys.argv) > 1 else "webshare")
    eng = build_engine(prof, "auth")
    try:
        for tid in IDS:
            data = eng.fetch_json(f"/t/{tid}.json")
            if not data or "post_stream" not in data:
                print(f"### {tid} 未取到 ({str(data)[:120]})")
                continue
            print(f"\n=== {tid} :: {data.get('title')} ===")
            print(f"views={data.get('views')} replies={data.get('posts_count')} "
                  f"created={data.get('created_at')}")
            for i, p in enumerate(data["post_stream"]["posts"][:8], 1):
                print(f"--- #{i} {p.get('username')} ---")
                print(clean(p.get("cooked")))
    finally:
        close = getattr(eng, "close", None)
        if callable(close):
            close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())