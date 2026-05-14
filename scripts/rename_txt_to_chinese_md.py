#!/usr/bin/env python3
"""
将「正文-from-json-*」下的 txt：
  2024-07-01_07月01日_1.txt -> 2024年07月01日.md

同一天多条：第一个为 YYYY年MM月DD日.md，其余为 _2.md、_3.md …

内容原样写入 .md（纯文本即合法 Markdown），写完后删除原 .txt。
"""
import argparse
import os
import re
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ISO_PREFIX = re.compile(r"^(\d{4})-(\d{2})-(\d{2})_(.+)\.txt$")
ALREADY = re.compile(r"^\d{4}年\d{1,2}月\d{1,2}日")


def chinese_date_name(y: int, m: int, d: int) -> str:
    return f"{y}年{m:02d}月{d:02d}日"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--batch-date", default="2026-04-10", help="正文目录 正文-from-json-YYYY-MM-DD")
    args = ap.parse_args()
    txt_dir = ROOT / f"正文-from-json-{args.batch_date}"
    if not txt_dir.is_dir():
        raise SystemExit(f"缺少目录: {txt_dir}")

    by_day: dict[tuple[int, int, int], list[Path]] = defaultdict(list)
    skip = []
    for p in sorted(txt_dir.glob("*.txt")):
        if ALREADY.match(p.name):
            skip.append(p.name)
            continue
        m = ISO_PREFIX.match(p.name)
        if not m:
            skip.append(p.name)
            continue
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        by_day[(y, mo, d)].append(p)

    if skip:
        print(f"跳过（已是中文日期或无法解析）: {len(skip)} 个")

    n_done = 0
    for day, paths in sorted(by_day.items()):
        y, mo, d = day
        base = chinese_date_name(y, mo, d)
        for i, src in enumerate(paths):
            if i == 0:
                name = f"{base}.md"
            else:
                name = f"{base}_{i + 1}.md"
            dst = txt_dir / name
            body = src.read_text(encoding="utf-8")
            dst.write_text(body, encoding="utf-8")
            src.unlink()
            n_done += 1

    print(f"已转换并重命名 {n_done} 个文件 -> {txt_dir}（.txt -> .md）")


if __name__ == "__main__":
    main()
