#!/usr/bin/env python3
"""从 page-json-* 提取正文到 txt；将 wav-* 按录音创建日（东八区）+ 显示名重命名。"""
import argparse
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

CN = timezone(timedelta(hours=8))
ROOT = Path(__file__).resolve().parent.parent


def sanitize_stem(name: str) -> str:
    name = name.strip()
    if name.lower().endswith(".wav"):
        name = name[:-4]
    for c in '\\/:*?"<>|':
        name = name.replace(c, "_")
    name = name.strip(" .")
    return name or "unnamed"


def record_date_str(create_time_ms: int) -> str:
    ts = create_time_ms / 1000.0
    return datetime.fromtimestamp(ts, tz=CN).strftime("%Y-%m-%d")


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
    """同一序号若有多份 JSON，取体积更大且 code=000000 的一份。"""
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
    ap.add_argument(
        "--batch-date",
        default="2026-04-10",
        help="与 page-json-YYYY-MM-DD、wav-YYYY-MM-DD 目录名一致",
    )
    args = ap.parse_args()
    batch = args.batch_date
    json_dir = ROOT / f"page-json-{batch}"
    wav_dir = ROOT / f"wav-{batch}"
    out_txt_dir = ROOT / f"正文-from-json-{batch}"

    if not json_dir.is_dir():
        raise SystemExit(f"缺少目录: {json_dir}")

    out_txt_dir.mkdir(parents=True, exist_ok=True)

    index_to_json = pick_json_per_index(json_dir)
    if not index_to_json:
        raise SystemExit(f"{json_dir} 下没有可用的成功 JSON（code=000000）")

    # 1) 写正文 txt
    written = 0
    rows = []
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
        d_str = record_date_str(ct)
        file_name = str(data.get("fileName") or data.get("originalName") or pid)
        stem = sanitize_stem(file_name)
        body = extract_body(data)

        txt_path = out_txt_dir / f"{d_str}_{stem}.txt"
        if txt_path.exists():
            txt_path = out_txt_dir / f"{d_str}_{stem}_{pid}.txt"
        txt_path.write_text(body if body else "", encoding="utf-8")
        written += 1
        rows.append((idx, pid, d_str, stem, body))

    print(f"正文已写入 {out_txt_dir}，共 {written} 个 .txt")

    # 2) 重命名 wav（两阶段，避免互相覆盖）
    if not wav_dir.is_dir():
        print(f"未找到 {wav_dir}，跳过 WAV 重命名")
        return

    plan: list[tuple[Path, Path]] = []
    used_dst: set[str] = set()
    for idx, pid, d_str, stem, _body in rows:
        src = wav_dir / f"{batch}-{idx:03d}.wav"
        if not src.is_file():
            continue
        base = f"{d_str}_{stem}.wav"
        dst = wav_dir / base
        key = dst.name
        if key in used_dst:
            dst = wav_dir / f"{d_str}_{stem}_{pid}.wav"
            key = dst.name
        used_dst.add(key)
        plan.append((src, dst))

    tmp_paths = [wav_dir / f".__ren_{i}.wav" for i in range(len(plan))]
    for i, (src, _dst) in enumerate(plan):
        os.rename(src, tmp_paths[i])
    for i, (_src, dst) in enumerate(plan):
        if dst.exists() and not str(dst.name).startswith(".__ren_"):
            dst.unlink()
        os.rename(tmp_paths[i], dst)

    print(f"已重命名 {len(plan)} 个 WAV -> {wav_dir}（格式: 录音日期_显示名.wav）")


if __name__ == "__main__":
    main()
