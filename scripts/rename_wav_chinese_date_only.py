#!/usr/bin/env python3
"""
将 wav 文件名由「YYYY-MM-DD_显示名…」改为仅中文日期：
  2023-12-04_12月04日_1.wav -> 2023年12月04日.wav

同一天多条录音时：第一个为 YYYY年MM月DD日.wav，其余为 YYYY年MM月DD日_2.wav、_3.wav …
（两阶段重命名，避免互相覆盖）
"""
import argparse
import os
import re
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ISO_PREFIX = re.compile(r"^(\d{4})-(\d{2})-(\d{2})_(.+)\.wav$")
ALREADY = re.compile(r"^\d{4}年\d{1,2}月\d{1,2}日")


def chinese_date_name(y: int, m: int, d: int) -> str:
    return f"{y}年{m:02d}月{d:02d}日"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--batch-date", default="2026-04-10", help="wav 所在目录 wav-YYYY-MM-DD")
    args = ap.parse_args()
    wav_dir = ROOT / f"wav-{args.batch_date}"
    if not wav_dir.is_dir():
        raise SystemExit(f"缺少目录: {wav_dir}")

    # 按日历日分组：(y,m,d) -> [Path...]
    by_day: dict[tuple[int, int, int], list[Path]] = defaultdict(list)
    skip = []
    for p in sorted(wav_dir.glob("*.wav")):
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

    plan: list[tuple[Path, Path]] = []
    for day, paths in sorted(by_day.items()):
        y, mo, d = day
        base = chinese_date_name(y, mo, d)
        for i, src in enumerate(paths):
            if i == 0:
                name = f"{base}.wav"
            else:
                name = f"{base}_{i + 1}.wav"
            dst = wav_dir / name
            if src.resolve() != dst.resolve():
                plan.append((src, dst))

    if not plan:
        print(f"无需重命名: {wav_dir}")
        return

    tmp_dir = wav_dir / ".__cn_date_tmp__"
    tmp_dir.mkdir(exist_ok=True)
    tmp_paths = []
    for i, (src, _dst) in enumerate(plan):
        t = tmp_dir / f"_{i}.wav"
        os.rename(src, t)
        tmp_paths.append(t)

    for i, (_src, dst) in enumerate(plan):
        if dst.exists():
            dst.unlink()
        os.rename(tmp_paths[i], dst)

    try:
        tmp_dir.rmdir()
    except OSError:
        pass

    print(f"已重命名 {len(plan)} 个文件 -> {wav_dir}")


if __name__ == "__main__":
    main()
