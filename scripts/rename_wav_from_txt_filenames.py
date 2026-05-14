#!/usr/bin/env python3
"""
根据「正文-from-json-*」里 .txt 的文件名，把同批 .wav 重命名为：
  {txt里的日期}_{与 txt 相同的后缀}.wav

.txt 命名约定：YYYY-MM-DD_后缀.txt（后缀可与录音显示名一致，可能含 _projectId）

同一「后缀」有多条录音时：将该后缀下的 txt、wav 分别按文件名中的日期排序后一一配对
（与当初按 createTime 生成文件名时的顺序一致；若曾手工改过个别 txt 日期，请核对配对是否合理）。
"""
import argparse
import os
import re
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

TXT_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})_(.+)\.txt$")
WAV_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})_(.+)\.wav$")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--batch-date",
        default="2026-04-10",
        help="正文目录 正文-from-json-YYYY-MM-DD 与 wav 目录 wav-YYYY-MM-DD",
    )
    args = ap.parse_args()
    batch = args.batch_date
    txt_dir = ROOT / f"正文-from-json-{batch}"
    wav_dir = ROOT / f"wav-{batch}"

    if not txt_dir.is_dir():
        raise SystemExit(f"缺少目录: {txt_dir}")
    if not wav_dir.is_dir():
        raise SystemExit(f"缺少目录: {wav_dir}")

    txts_by_suffix: dict[str, list[tuple[str, Path]]] = defaultdict(list)
    for p in txt_dir.glob("*.txt"):
        m = TXT_RE.match(p.name)
        if not m:
            print(f"跳过无法解析的 txt: {p.name}")
            continue
        date_part, suffix = m.group(1), m.group(2)
        txts_by_suffix[suffix].append((date_part, p))

    wavs_by_suffix: dict[str, list[tuple[str, Path]]] = defaultdict(list)
    for p in wav_dir.glob("*.wav"):
        m = WAV_RE.match(p.name)
        if not m:
            print(f"跳过无法解析的 wav: {p.name}")
            continue
        date_part, suffix = m.group(1), m.group(2)
        wavs_by_suffix[suffix].append((date_part, p))

    plan: list[tuple[Path, Path]] = []
    all_suffixes = sorted(set(txts_by_suffix) | set(wavs_by_suffix))

    for suffix in all_suffixes:
        txs = sorted(txts_by_suffix[suffix], key=lambda x: (x[0], x[1].name))
        wavs = sorted(wavs_by_suffix[suffix], key=lambda x: (x[0], x[1].name))
        if not txs and wavs:
            print(f"[提示] 后缀「{suffix}」有 {len(wavs)} 个 wav，无对应 txt，未改动")
            continue
        if txs and not wavs:
            print(f"[提示] 后缀「{suffix}」有 {len(txs)} 个 txt，无对应 wav，跳过")
            continue
        if len(txs) != len(wavs):
            raise SystemExit(
                f"后缀「{suffix}」条数不一致：txt {len(txs)} 个，wav {len(wavs)} 个。\n"
                "请检查是否缺文件，或给冲突的 txt 加上 _projectId 后缀后重新导出配对。"
            )
        for (new_date, _tp), (_old_date, wpath) in zip(txs, wavs):
            target = wav_dir / f"{new_date}_{suffix}.wav"
            if wpath.resolve() == target.resolve():
                continue
            plan.append((wpath, target))

    if not plan:
        print(
            f"无需重命名：每个 wav 已与对应 txt 中的日期+后缀一致（{wav_dir}）。\n"
            "若你修改过 txt 文件名最前面的 YYYY-MM-DD，请保存后再运行本脚本。"
        )
        return

    # 两阶段重命名，避免中间名互相覆盖
    tmp_dir = wav_dir / ".__rename_tmp__"
    tmp_dir.mkdir(exist_ok=True)
    tmp_paths: list[Path] = []
    for i, (src, _dst) in enumerate(plan):
        t = tmp_dir / f"_{i}.wav"
        os.rename(src, t)
        tmp_paths.append(t)

    for i, (_src, dst) in enumerate(plan):
        if dst.exists():
            dst.unlink()
        os.rename(tmp_paths[i], dst)

    # 清理临时目录
    try:
        tmp_dir.rmdir()
    except OSError:
        pass

    print(f"已按 txt 文件名中的日期处理 {len(plan)} 个 wav（目录: {wav_dir}）")


if __name__ == "__main__":
    main()
