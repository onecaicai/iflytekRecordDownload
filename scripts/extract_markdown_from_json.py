#!/usr/bin/env python3
"""从 page-json-* 重新提取正文，保存为纯文本 .txt（默认）或 Markdown .md（可选）。"""
import argparse
import json
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

CN = timezone(timedelta(hours=8))
ROOT = Path(__file__).resolve().parent.parent


def chinese_date_parts(create_time_ms: int) -> tuple[int, int, int]:
    ts = create_time_ms / 1000.0
    dt = datetime.fromtimestamp(ts, tz=CN)
    return dt.year, dt.month, dt.day


def chinese_date_label(y: int, m: int, d: int) -> str:
    return f"{y}年{m:02d}月{d:02d}日"


def extract_body(data: dict) -> str:
    chunks = data.get("data")
    if not isinstance(chunks, list):
        return ""
    parts = []
    for x in chunks:
        if isinstance(x, dict) and isinstance(x.get("insert"), str):
            parts.append(x["insert"])
    return "".join(parts).strip()


def pick_json_per_index(json_dir: Path) -> dict[int, Path]:
    by_idx: dict[int, tuple[Path, int]] = {}
    for path in json_dir.glob("*.json"):
        m = re.match(r"^(\d+)-(\d+)\.json$", path.name)
        if not m:
            continue
        idx = int(m.group(1))
        try:
            raw = path.read_text(encoding="utf-8")
            obj = json.loads(raw)
        except (OSError, json.JSONDecodeError):
            continue
        if str(obj.get("code")) != "000000":
            continue
        sz = path.stat().st_size
        if idx not in by_idx or sz > by_idx[idx][1]:
            by_idx[idx] = (path, sz)
    return {k: v[0] for k, v in by_idx.items()}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--batch-date", default="2026-04-10", help="page-json-YYYY-MM-DD")
    ap.add_argument(
        "--format",
        choices=("txt", "md"),
        default="txt",
        help="输出格式：txt 为纯正文；md 为带一级标题的 Markdown",
    )
    ap.add_argument(
        "--no-clean",
        action="store_true",
        help="不删除目录内已有 .txt / .md（默认会先清空再写入）",
    )
    args = ap.parse_args()
    batch = args.batch_date
    json_dir = ROOT / f"page-json-{batch}"
    out_dir = ROOT / f"正文-from-json-{batch}"

    if not json_dir.is_dir():
        raise SystemExit(f"缺少目录: {json_dir}")

    out_dir.mkdir(parents=True, exist_ok=True)
    if not args.no_clean:
        for p in out_dir.glob("*.txt"):
            p.unlink()
        for p in out_dir.glob("*.md"):
            p.unlink()

    index_to_json = pick_json_per_index(json_dir)
    if not index_to_json:
        raise SystemExit(f"{json_dir} 下没有可用的成功 JSON（code=000000）")

    by_day: dict[tuple[int, int, int], list[tuple[int, str, str]]] = defaultdict(list)
    for idx in sorted(index_to_json):
        path = index_to_json[idx]
        obj = json.loads(path.read_text(encoding="utf-8"))
        data = obj.get("data") or {}
        if not isinstance(data, dict):
            continue
        pid = str(data.get("projectId") or path.stem.split("-", 1)[-1])
        create_time = data.get("createTime")
        if create_time is None:
            continue
        try:
            ct = int(create_time)
        except (TypeError, ValueError):
            continue
        day = chinese_date_parts(ct)
        body = extract_body(data)
        by_day[day].append((idx, body, pid))

    ext = ".md" if args.format == "md" else ".txt"
    written = 0
    for day in sorted(by_day.keys()):
        y, m, d = day
        base = chinese_date_label(y, m, d)
        items = sorted(by_day[day], key=lambda x: x[0])
        for i, (_idx, body, _pid) in enumerate(items):
            if i == 0:
                fname = f"{base}{ext}"
            else:
                fname = f"{base}_{i + 1}{ext}"
            if args.format == "md":
                title = base if i == 0 else f"{base}（{i + 1}）"
                content = f"# {title}\n\n{body if body else '（无正文）'}\n"
            else:
                content = body if body else ""
            (out_dir / fname).write_text(content, encoding="utf-8")
            written += 1

    kind = "Markdown" if args.format == "md" else "纯文本"
    print(f"已写入 {written} 个 {kind}（{ext}）-> {out_dir}")


if __name__ == "__main__":
    main()
