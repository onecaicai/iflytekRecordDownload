#!/usr/bin/env python3
"""Batch fetch cloud/v2/info + download WAV from audio-page-url-list.txt."""
import argparse
import json
import os
import re
import subprocess
import time
from datetime import date
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import ssl

ROOT = Path(__file__).resolve().parent.parent
URL_LIST = ROOT / "audio-page-url-list.txt"

# Legacy batch helper. Provide credentials through environment variables; do not
# hardcode values copied from browser requests in a public repository.
HEADERS = {
    "Referer": "https://cloud.iflytekrecord.com/",
    "Cache-Control": "no-cache",
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.4 Safari/605.1.15",
    "Pragma": "no-cache",
    "Origin": "https://cloud.iflytekrecord.com",
    "Accept-Language": "zh-CN,zh-Hans;q=0.9",
    "Accept": "application/json, text/plain, */*",
    "Sec-Fetch-Mode": "cors",
    "X-Session": "",
    "New-Signature": "",
    "X-User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.4 Safari/605.1.15",
    "X-Device-Type": "pc",
    "X-Device-Id": "web",
    "X-Client-Version": "1.0.0",
    "X-Check": "1",
    "X-Platform": "browser",
    "X-User-Id": "",
    "X-UTCTime": "",
    "X-Phone-Device-Id": "web",
}

API_BASE = "https://api.iflyjz.com/cloud/v2/info"
CTX = ssl.create_default_context()


def load_ids():
    ids = []
    for line in URL_LIST.read_text(encoding="utf-8").splitlines():
        m = re.search(r"id=(\d+)", line.strip())
        if m:
            ids.append(m.group(1))
    return ids


def _headers_must_be_latin1(hdr: dict) -> None:
    """urllib/http.client require header values encodable as latin-1."""
    bad = []
    for name, value in hdr.items():
        try:
            str(value).encode("latin-1")
        except UnicodeEncodeError:
            bad.append(name)
    if not bad:
        return
    raise SystemExit(
        "请求头里含有非 ASCII 字符，urllib 无法发送。"
        "请从 Safari/Chrome 的「Copy as cURL」里复制真实取值，不要保留说明文字或中文占位符。\n"
        "  - New-Signature：应为 64 位十六进制字符串（仅 0-9 a-f）\n"
        "  - X-UTCTime：应为英文格式，例如 Thu, 09 Apr 2026 22:19:03 GMT\n"
        f"当前无法编码的字段: {', '.join(bad)}"
    )


def _apply_env_headers(hdr: dict) -> None:
    env_map = {
        "IFLY_X_SESSION": "X-Session",
        "IFLY_X_USER_ID": "X-User-Id",
        "IFLY_NEW_SIGNATURE": "New-Signature",
        "IFLY_X_UTCTIME": "X-UTCTime",
    }
    for env_name, header_name in env_map.items():
        if os.environ.get(env_name):
            hdr[header_name] = os.environ[env_name].strip()

    missing = [name for name in env_map.values() if not hdr.get(name)]
    if missing:
        raise SystemExit(
            "缺少讯飞网页请求鉴权头。请从浏览器 Copy as cURL 中取值后通过环境变量传入：\n"
            "  IFLY_X_SESSION\n"
            "  IFLY_X_USER_ID\n"
            "  IFLY_NEW_SIGNATURE\n"
            "  IFLY_X_UTCTIME\n"
            f"当前缺少: {', '.join(missing)}"
        )


def replace_md_section(md: str, idx: int, replacement: str) -> str:
    """Replace the ## NNN | ... block; append if missing."""
    replacement = replacement.rstrip() + "\n"
    pat = re.compile(rf"^## {idx:03d} \|.*?(?=^## \d{{3}} \||\Z)", re.MULTILINE | re.DOTALL)
    m = pat.search(md)
    if not m:
        return md.rstrip() + "\n\n" + replacement
    return md[: m.start()] + replacement + md[m.end() :]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--from", dest="from_i", type=int, default=1, help="1-based start index (inclusive)")
    ap.add_argument("--to", dest="to_i", type=int, default=None, help="1-based end index (inclusive)")
    ap.add_argument(
        "--date-str",
        dest="date_str",
        default=None,
        metavar="YYYY-MM-DD",
        help="Use this date for output paths (default: today). Use when continuing a previous run.",
    )
    args = ap.parse_args()

    ids = load_ids()
    if not ids:
        raise SystemExit("No IDs in audio-page-url-list.txt")

    lo = max(1, args.from_i)
    hi = args.to_i if args.to_i is not None else len(ids)
    if lo > hi or hi > len(ids):
        raise SystemExit(f"Invalid range {lo}-{hi} (have {len(ids)} ids)")

    hdr = dict(HEADERS)
    _apply_env_headers(hdr)
    _headers_must_be_latin1(hdr)

    date_str = args.date_str or date.today().isoformat()
    md_path = ROOT / f"正文提取-{date_str}.md"
    audio_url_path = ROOT / f"audio-download-urls-{date_str}.txt"
    json_dir = ROOT / f"page-json-{date_str}"
    audio_dir = ROOT / f"wav-{date_str}"
    json_dir.mkdir(parents=True, exist_ok=True)
    audio_dir.mkdir(parents=True, exist_ok=True)

    api_ok = api_fail = 0
    audio_ok = audio_fail = 0
    slice_ids = [(i, ids[i - 1]) for i in range(lo, hi + 1)]
    full_run = lo == 1 and hi == len(ids)
    md_lines = (
        [f"# 正文提取 {date_str}", "", f"- 总条目: {len(ids)}", ""] if full_run else None
    )
    audio_lines = []
    partial_patches = []

    for i, pid in slice_ids:
        page_url = f"https://cloud.iflytekrecord.com/cn/audio-page?id={pid}"
        json_path = json_dir / f"{i:03d}-{pid}.json"
        local_audio_name = f"{date_str}-{i:03d}.wav"
        local_audio_path = audio_dir / local_audio_name

        raw = ""
        obj = None
        if json_path.exists():
            raw = json_path.read_text(encoding="utf-8")
            try:
                obj = json.loads(raw)
            except json.JSONDecodeError:
                obj = None
            if obj is not None and str(obj.get("code")) != "000000":
                obj = None
                raw = ""

        if obj is None:
            api_url = f"{API_BASE}?{urlencode({'projectId': pid})}"
            req = Request(api_url, headers=hdr, method="GET")
            try:
                with urlopen(req, timeout=30, context=CTX) as r:
                    raw = r.read().decode("utf-8", "ignore")
            except Exception as e:
                api_fail += 1
                block = "\n".join(
                    [
                        f"## {i:03d} | ID: {pid}",
                        "",
                        f"- 页面URL: {page_url}",
                        f"- 状态: 接口失败: {e}",
                        "",
                    ]
                )
                if full_run:
                    md_lines.extend(block.split("\n"))
                else:
                    partial_patches.append((i, block))
                print(f"[{i}/{hi}] API_FAIL {pid} {e}", flush=True)
                continue

            json_path.write_text(raw, encoding="utf-8")

            try:
                obj = json.loads(raw)
            except Exception as e:
                api_fail += 1
                block = "\n".join(
                    [
                        f"## {i:03d} | ID: {pid}",
                        "",
                        f"- 页面URL: {page_url}",
                        f"- 状态: JSON解析失败: {e}",
                        "",
                    ]
                )
                if full_run:
                    md_lines.extend(block.split("\n"))
                else:
                    partial_patches.append((i, block))
                print(f"[{i}/{hi}] JSON_FAIL {pid} {e}", flush=True)
                continue

        code = str(obj.get("code", ""))
        data = obj.get("data") or {}
        if code != "000000" or not isinstance(data, dict):
            api_fail += 1
            block = "\n".join(
                [
                    f"## {i:03d} | ID: {pid}",
                    "",
                    f"- 页面URL: {page_url}",
                    f"- 状态: code={obj.get('code')}, desc={obj.get('desc')}",
                    "",
                ]
            )
            if full_run:
                md_lines.extend(block.split("\n"))
            else:
                partial_patches.append((i, block))
            print(f"[{i}/{hi}] CODE_FAIL {pid} {obj.get('code')}", flush=True)
            continue
        api_ok += 1

        media = data.get("media") or {}
        media_url = media.get("url", "") if isinstance(media, dict) else ""
        chunks = data.get("data") if isinstance(data.get("data"), list) else []
        full_text = "".join(
            x.get("insert", "")
            for x in chunks
            if isinstance(x, dict) and isinstance(x.get("insert"), str)
        ).strip()
        file_name = data.get("fileName") or data.get("originalName") or pid

        audio_status = "无音频URL"

        if media_url:
            audio_lines.append(f"{pid}\t{media_url}")
            if local_audio_path.exists() and local_audio_path.stat().st_size > 0:
                audio_ok += 1
                audio_status = f"已存在: {local_audio_name} ({local_audio_path.stat().st_size} bytes)"
            else:
                cmd = [
                    "curl",
                    "-sS",
                    "-fL",
                    "--max-time",
                    "600",
                    "--retry",
                    "2",
                    "-A",
                    hdr["User-Agent"],
                    "-e",
                    "https://cloud.iflytekrecord.com/",
                    media_url,
                    "-o",
                    str(local_audio_path),
                ]
                res = subprocess.run(cmd, capture_output=True, text=True)
                if res.returncode == 0 and local_audio_path.exists() and local_audio_path.stat().st_size > 0:
                    audio_ok += 1
                    audio_status = f"已下载: {local_audio_name} ({local_audio_path.stat().st_size} bytes)"
                else:
                    if local_audio_path.exists():
                        local_audio_path.unlink(missing_ok=True)
                    audio_fail += 1
                    err = (res.stderr or res.stdout or "").strip().replace("\n", " ")[:240]
                    audio_status = f"下载失败: {err}"
        else:
            audio_fail += 1

        block = "\n".join(
            [
                f"## {i:03d} | {file_name}",
                "",
                f"- ID: `{pid}`",
                f"- 页面URL: {page_url}",
                f"- 音频URL: {media_url if media_url else '(未获取)'}",
                f"- 音频文件: {local_audio_name}",
                f"- 音频状态: {audio_status}",
                "",
                "### 正文",
                "",
                full_text if full_text else "(未提取到正文)",
                "",
            ]
        )
        if full_run:
            md_lines.extend(block.split("\n"))
        else:
            partial_patches.append((i, block))
        print(f"[{i}/{hi}] OK {pid} text={len(full_text)} audio={'Y' if media_url else 'N'}", flush=True)
        time.sleep(0.06)

    if full_run:
        md_path.write_text("\n".join(md_lines), encoding="utf-8")
    else:
        if not md_path.exists():
            raise SystemExit(f"Partial run needs existing {md_path.name}; run full batch first.")
        md_body = md_path.read_text(encoding="utf-8")
        for idx, block in sorted(partial_patches, key=lambda x: x[0]):
            md_body = replace_md_section(md_body, idx, block)
        md_path.write_text(md_body, encoding="utf-8")

    if full_run:
        audio_url_path.write_text(("\n".join(audio_lines) + "\n") if audio_lines else "", encoding="utf-8")
    elif audio_lines:
        existing = set()
        if audio_url_path.exists():
            for ln in audio_url_path.read_text(encoding="utf-8").splitlines():
                if "\t" in ln:
                    existing.add(ln.split("\t", 1)[0])
        new_lines = []
        for ln in audio_lines:
            pid_part = ln.split("\t", 1)[0]
            if pid_part not in existing:
                new_lines.append(ln)
                existing.add(pid_part)
        if new_lines:
            with audio_url_path.open("a", encoding="utf-8") as f:
                for ln in new_lines:
                    f.write(ln + "\n")

    print("---DONE---", flush=True)
    print(f"ids_total={len(ids)}", flush=True)
    print(f"api_ok={api_ok} api_fail={api_fail}", flush=True)
    print(f"audio_ok={audio_ok} audio_fail={audio_fail}", flush=True)
    print(f"md={md_path}", flush=True)
    print(f"audio_url_list={audio_url_path}", flush=True)


if __name__ == "__main__":
    main()
