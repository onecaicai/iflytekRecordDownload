#!/usr/bin/env python3
"""
科大讯飞录音笔 SR502T 云端数据自动同步脚本
============================================

功能:
  - 从讯飞录音笔云端 (cloud.iflytekrecord.com) 批量下载录音和转写文本
  - 支持增量同步（跳过已下载文件）
  - 转写文本保存为带时间戳和讲话人标注的 Markdown 格式
  - 支持飞书 webhook 通知

API 端点 (逆向自 cloud.iflytekrecord.com):
  - 文件列表: POST https://api.iflyjz.com/cloud/v1/page
  - 文件详情: GET  https://api.iflyjz.com/xinghuo/v1/assistant/{projectId}
  - 分类列表: GET  https://api.iflyjz.com/cloud/v1/classify/list

认证方式:
  X-Session + X-User-Id + New-Signature(SHA256动态签名) + X-UTCTime

使用方式:
  1. 首次: python3 iflytek_recorder_sync.py --setup
  2. 同步: python3 iflytek_recorder_sync.py
  3. 仅文本: python3 iflytek_recorder_sync.py --text-only
  4. 列出文件: python3 iflytek_recorder_sync.py --list
"""

import os
import sys
import json
import time
import hashlib
import logging
import argparse
import re
import shutil
import webbrowser
from pathlib import Path
from datetime import datetime, timezone, timedelta
from email.utils import formatdate

try:
    import requests
except ImportError:
    print("请安装 requests: pip install requests --break-system-packages")
    sys.exit(1)

from urllib.parse import quote


# ==================== 签名算法 (逆向自前端 JS) ====================

def _url_encode_custom(s: str) -> str:
    """
    对应 JS 函数 d(): 自定义 URL 编码
    encodeURIComponent + 替换特殊字符 + 空格变 +
    """
    s = str(s)
    encoded = quote(s, safe="")  # 等价于 encodeURIComponent
    encoded = (
        encoded
        .replace("!", "%21")
        .replace("'", "%27")
        .replace("(", "%28")
        .replace(")", "%29")
        .replace("*", "%2A")
        .replace("%20", "+")
    )
    return encoded


def _obfuscate_key(e: str) -> str:
    """
    对应 JS 函数 u(): 生成 HMAC 密钥
    
    const t = "iflyrec@recorder-1024" + e;
    const s = e.charAt(0).charCodeAt() + 200;
    for (let i = 0; i < t.length; i++) {
        result[i] = String.fromCharCode(127 & (t.charAt(i).charCodeAt() ^ s));
    }
    """
    prefix = "iflyrec@recorder-1024"
    t = prefix + e
    s = ord(e[0]) + 200
    result = []
    for ch in t:
        val = 127 & (ord(ch) ^ s)
        result.append(chr(val))
    return "".join(result)


def generate_signature(x_session: str, x_user_id: str, utc_time: str) -> str:
    """
    生成 New-Signature
    
    算法 (逆向自 cloud.iflytekrecord.com 前端 JS):
      1. 构造排序字典 A = {X-Phone-Device-Id, X-Session, X-UTCTime, X-User-Id}
         值都经过自定义 URL 编码 (函数 d)
      2. 按 key 字母序排序，拼成 query string (不再二次编码)
         c = "X-Phone-Device-Id=web&X-Session=xxx&X-UTCTime=xxx&X-User-Id=xxx"
      3. 生成混淆密钥
         p = u(session + "_" + utcTime)
      4. signature = HmacSHA256(c, p).toString()
    """
    import hmac as _hmac

    # 构造待签名参数 (值经过自定义 URL 编码)
    params = {
        "X-Session": _url_encode_custom(x_session),
        "X-User-Id": _url_encode_custom(x_user_id),
        "X-Phone-Device-Id": _url_encode_custom("web"),
        "X-UTCTime": _url_encode_custom(utc_time),
    }

    # 按 key 排序，拼成 query string (qs.stringify 的 encode:false 模式)
    sorted_keys = sorted(params.keys())
    c = "&".join(f"{k}={params[k]}" for k in sorted_keys)

    # 生成混淆密钥: u(session + "_" + utcTime)
    p = _obfuscate_key(x_session + "_" + utc_time)

    # HmacSHA256
    sig = _hmac.new(p.encode("utf-8"), c.encode("utf-8"), hashlib.sha256).hexdigest()
    return sig


# ==================== 配置 ====================

DEFAULT_CONFIG = {
    "x_session": "",
    "x_user_id": "",
    "account_label": "",
    "save_dir": "~/录音笔同步",
    "download_audio": True,
    "download_ai_artifacts": True,
    "feishu_webhook": "",
    "page_size": 25,
    "max_pages": 20,
}

CONFIG_PATH = Path(__file__).parent / "iflytek_config.json"
SYNC_ARTIFACT_VERSION = 3
CST = timezone(timedelta(hours=8))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
log = logging.getLogger("iflytek_sync")


# ==================== API 客户端 ====================

class IflytekRecorderAPI:
    """讯飞录音笔云端 API 客户端"""

    BASE_URL = "https://api.iflyjz.com"

    def __init__(self, x_session: str, x_user_id: str):
        self.x_session = x_session
        self.x_user_id = x_user_id
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/605.1.15 (KHTML, like Gecko) "
                "Version/26.4 Safari/605.1.15"
            ),
            "Origin": "https://cloud.iflytekrecord.com",
            "Referer": "https://cloud.iflytekrecord.com/",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh-Hans;q=0.9",
            "X-Device-Type": "pc",
            "X-Device-Id": "web",
            "X-Phone-Device-Id": "web",
            "X-Client-Version": "1.0.0",
            "X-Platform": "browser",
            "X-Check": "1",
            "X-Session": self.x_session,
            "X-User-Id": self.x_user_id,
            "X-User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/605.1.15 (KHTML, like Gecko) "
                "Version/26.4 Safari/605.1.15"
            ),
        })

    def _gen_signature(self, utc_time: str) -> str:
        """调用逆向的签名算法"""
        return generate_signature(self.x_session, self.x_user_id, utc_time)

    def _request_headers(self) -> dict:
        utc_time = formatdate(timeval=None, localtime=False, usegmt=True)
        return {
            "X-UTCTime": utc_time,
            "New-Signature": self._gen_signature(utc_time),
        }

    def _check_response(self, result: dict, label: str) -> bool:
        code = result.get("code")
        if code == "000000":
            return True
        desc = result.get("desc", "")
        log.error(f"{label} 失败 [code={code}]: {desc}")
        if any(kw in str(result).lower() for kw in ("sign", "auth", "token", "expired", "login")):
            log.error(
                "==> 认证或签名错误！请执行以下操作之一:\n"
                "    1) 重新从浏览器抓取 X-Session，运行 --setup 更新\n"
                "    2) 如果 Session 未过期，说明签名算法不对，需逆向 JS 或用 Playwright"
            )
        return False

    # ---------- 文件列表 ----------
    def get_file_list(self, page_index=1, page_size=25, classify_id=None) -> dict | None:
        payload = {
            "pageSize": page_size,
            "pageIndex": page_index,
            "pageSorts": [{"column": "update_time", "asc": False}],
            "keyword": "",
            "triggerType": "file",
        }
        if classify_id:
            payload["classifyId"] = classify_id

        resp = self.session.post(
            f"{self.BASE_URL}/cloud/v1/page",
            json=payload,
            headers=self._request_headers(),
            timeout=30,
        )
        resp.raise_for_status()
        result = resp.json()
        return result if self._check_response(result, "文件列表") else None

    # ---------- 文件详情（含转写） ----------
    def get_file_detail(self, project_id: str) -> dict | None:
        endpoints = [
            (f"{self.BASE_URL}/cloud/v2/info", {"projectId": project_id}),
            (f"{self.BASE_URL}/xinghuo/v1/assistant/{project_id}", None),
        ]

        last_result = None
        for url, params in endpoints:
            resp = self.session.get(
                url,
                params=params,
                headers=self._request_headers(),
                timeout=60,
            )
            resp.raise_for_status()
            result = resp.json()
            last_result = result
            if not self._check_response(result, f"文件详情[{project_id}]"):
                continue
            if isinstance(result.get("data"), dict):
                return result

        if last_result is not None:
            log.error(f"文件详情[{project_id}] 返回结构异常: data={type(last_result.get('data')).__name__}")
        return None

    # ---------- AI 总结 ----------
    def get_summary_info(self, project_id: str) -> dict | None:
        resp = self.session.get(
            f"{self.BASE_URL}/xinghuo/v1/mk/templates/generate/info",
            params={"projectId": project_id},
            headers=self._request_headers(),
            timeout=60,
        )
        resp.raise_for_status()
        result = resp.json()
        return result if self._check_response(result, f"AI总结[{project_id}]") else None

    # ---------- 思维导图 ----------
    def get_mind_map(self, project_id: str) -> dict | None:
        resp = self.session.post(
            f"{self.BASE_URL}/xinghuo/v1/mindMap/query",
            json={"projectId": project_id},
            headers=self._request_headers(),
            timeout=60,
        )
        resp.raise_for_status()
        result = resp.json()
        if result.get("code") == "600010":
            return result
        return result if self._check_response(result, f"思维导图[{project_id}]") else None

    # ---------- 分类列表 ----------
    def get_classify_list(self) -> dict | None:
        resp = self.session.get(
            f"{self.BASE_URL}/cloud/v1/classify/list",
            headers=self._request_headers(),
            timeout=30,
        )
        resp.raise_for_status()
        result = resp.json()
        return result if self._check_response(result, "分类列表") else None

    # ---------- 下载音频 ----------
    def download_audio(self, audio_url: str, save_path: Path) -> bool:
        try:
            resp = self.session.get(audio_url, stream=True, timeout=600)
            resp.raise_for_status()
            total = int(resp.headers.get("content-length", 0))
            downloaded = 0
            with open(save_path, "wb") as f:
                for chunk in resp.iter_content(chunk_size=65536):
                    f.write(chunk)
                    downloaded += len(chunk)
                    if total > 0:
                        pct = downloaded / total * 100
                        mb = downloaded / 1048576
                        total_mb = total / 1048576
                        print(f"\r    下载: {mb:.1f}/{total_mb:.1f} MB ({pct:.0f}%)",
                              end="", flush=True)
            print()
            return True
        except Exception as e:
            log.error(f"音频下载失败: {e}")
            if save_path.exists():
                save_path.unlink()
            return False


# ==================== 转写文本 → Markdown ====================

def format_transcription(items: list, title: str, duration_ms: int = 0) -> str:
    lines = [f"# {title}", ""]

    if duration_ms > 0:
        h, rem = divmod(duration_ms, 3600000)
        m, rem = divmod(rem, 60000)
        s = rem // 1000
        lines.append(f"**时长**: {f'{h}:' if h else ''}{m:02d}:{s:02d}")
        lines.append("")

    lines += ["---", ""]
    current_role = None

    for item in items:
        text = item.get("insert", "").strip()
        if not text or text == "\n":
            continue
        attrs = item.get("attributes", {})
        role = attrs.get("shorthand-role", "")
        start = attrs.get("shorthand-start", "")

        ts = ""
        if start:
            sec = float(start)
            ts = f"[{int(sec)//60:02d}:{int(sec)%60:02d}]"

        if role and role != current_role:
            current_role = role
            lines += ["", f"### {role}", ""]

        lines.append(f"{ts} {text}" if ts else text)

    lines.append("")
    return "\n".join(lines)


def recording_datetime(create_time_ms) -> datetime:
    try:
        ts = int(create_time_ms) / 1000
    except (TypeError, ValueError):
        ts = time.time()
    return datetime.fromtimestamp(ts, tz=CST)


def date_folder_name(dt: datetime) -> str:
    return f"{dt.year:04d}年{dt.month:02d}月{dt.day:02d}日"


def time_file_stem(dt: datetime) -> str:
    return f"{dt.hour:02d}时{dt.minute:02d}分{dt.second:02d}秒"


def mind_map_to_markdown(nodes: list, title: str) -> str:
    lines = [f"# {title} 思维导图", ""]

    def walk(items, depth=0):
        for item in items or []:
            if not isinstance(item, dict):
                continue
            data = item.get("data") if isinstance(item.get("data"), dict) else {}
            text = str(data.get("text") or "").strip()
            if text:
                lines.append(f"{'  ' * depth}- {text}")
            walk(item.get("children"), depth + 1)

    walk(nodes)
    lines.append("")
    return "\n".join(lines)


def combined_transcription_body(items: list) -> str:
    parts = []
    for item in items or []:
        if isinstance(item, dict) and isinstance(item.get("insert"), str):
            parts.append(item["insert"])
    return "".join(parts).strip()


def records_from_page_result(result: dict) -> list:
    raw = result.get("data", {}) if isinstance(result, dict) else {}
    if isinstance(raw, list):
        return raw
    if isinstance(raw, dict):
        return raw.get("records") or raw.get("list") or raw.get("data") or []
    return []


def first_record_user_id(result: dict) -> str:
    for rec in records_from_page_result(result):
        user_id = rec.get("userId") or rec.get("user_id")
        if user_id:
            return str(user_id)
    return ""


# ==================== 飞书通知 ====================

def notify_feishu(webhook: str, title: str, content: str):
    if not webhook:
        return
    try:
        requests.post(webhook, json={
            "msg_type": "interactive",
            "card": {
                "header": {"title": {"tag": "plain_text", "content": title}, "template": "green"},
                "elements": [{"tag": "markdown", "content": content}],
            }
        }, timeout=10)
    except Exception as e:
        log.warning(f"飞书通知失败: {e}")


# ==================== 同步管理 ====================

class RecorderSync:

    def __init__(self, config: dict):
        self.cfg = config
        self.save_dir = Path(config["save_dir"]).expanduser()
        self.save_dir.mkdir(parents=True, exist_ok=True)
        self.meta_path = self.save_dir / ".sync_meta.json"
        self.meta = json.loads(self.meta_path.read_text()) if self.meta_path.exists() else {"synced": {}}
        self.api = IflytekRecorderAPI(config["x_session"], config["x_user_id"])

    def _save_meta(self):
        self.meta["last_sync"] = datetime.now().isoformat()
        self.meta_path.write_text(json.dumps(self.meta, ensure_ascii=False, indent=2))

    def _already_synced(self, pid: str, utime) -> bool:
        s = self.meta["synced"].get(pid)
        if not (
            s
            and s.get("utime") == utime
            and s.get("artifact_version", 1) >= SYNC_ARTIFACT_VERSION
        ):
            return False
        if self.cfg.get("download_audio", True) and not s.get("audio_synced"):
            return False
        return True

    def _mark_done(self, pid: str, utime, name: str):
        artifact_version = (
            SYNC_ARTIFACT_VERSION
            if getattr(self, "_last_artifacts_complete", True)
            else SYNC_ARTIFACT_VERSION - 1
        )
        self.meta["synced"][pid] = {
            "utime": utime,
            "name": name,
            "artifact_version": artifact_version,
            "audio_synced": getattr(self, "_last_audio_synced", False),
            "date_dir": getattr(self, "_last_date_dir", ""),
            "stem": getattr(self, "_last_stem", ""),
            "at": datetime.now().isoformat(),
        }
        self._save_meta()

    def _recording_paths(self, pid: str, data: dict) -> tuple[Path, str]:
        dt = recording_datetime(data.get("createTime") or data.get("create_time"))
        date_name = date_folder_name(dt)
        base_stem = time_file_stem(dt)
        date_dir = self.save_dir / date_name
        date_dir.mkdir(parents=True, exist_ok=True)

        # Reuse an existing stem for this projectId so repeated runs stay stable.
        for raw_path in date_dir.glob(f"{base_stem}*_raw.json"):
            if any(s in raw_path.name for s in ("_AI总结_raw", "_思维导图_raw")):
                continue
            try:
                obj = json.loads(raw_path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if str(obj.get("projectId") or "") == pid:
                return date_dir, raw_path.name[: -len("_raw.json")]

        stem = base_stem
        n = 2
        while (date_dir / f"{stem}_raw.json").exists():
            stem = f"{base_stem}_{n}"
            n += 1
        return date_dir, stem

    def _refresh_daily_transcript(self, date_dir: Path):
        entries = []
        for raw_path in date_dir.glob("*_raw.json"):
            if any(s in raw_path.name for s in ("_AI总结_raw", "_思维导图_raw")):
                continue
            try:
                data = json.loads(raw_path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(data, dict):
                continue
            dt = recording_datetime(data.get("createTime") or data.get("create_time"))
            text = combined_transcription_body(data.get("data", []))
            if not text:
                continue
            stem = raw_path.name[: -len("_raw.json")]
            entries.append((dt, stem, text))

        if not entries:
            return

        entries.sort(key=lambda x: (x[0], x[1]))
        lines = [f"# {date_dir.name} 转写合并", ""]
        for dt, _stem, text in entries:
            lines.extend([f"## {time_file_stem(dt)}", "", text, ""])
        out = date_dir / f"{date_dir.name}_转写合并.md"
        out.write_text("\n".join(lines), encoding="utf-8")
        log.info(f"    ✓ 当日转写合并 → {out.name}")

    def _copy_existing_audio(self, pid: str, ext: str, target: Path) -> bool:
        for raw_path in self.save_dir.rglob("*_raw.json"):
            if any(s in raw_path.name for s in ("_AI总结_raw", "_思维导图_raw")):
                continue
            try:
                data = json.loads(raw_path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if str(data.get("projectId") or "") != pid:
                continue
            stem = raw_path.name[: -len("_raw.json")]
            source = raw_path.parent / f"{stem}.{ext}"
            if not source.exists() or source.resolve() == target.resolve():
                continue
            shutil.copy2(source, target)
            return True
        return False

    # ---------- 同步全部 ----------
    def sync_all(self) -> list:
        log.info("=" * 50)
        log.info("开始同步讯飞录音笔云端数据")
        log.info("=" * 50)
        new_files = []
        page = 1

        while page <= self.cfg["max_pages"]:
            log.info(f"获取文件列表 (第 {page} 页)...")
            result = self.api.get_file_list(page_index=page, page_size=self.cfg["page_size"])
            if not result:
                break

            raw = result.get("data", {})
            if isinstance(raw, list):
                records = raw
                has_more = len(records) >= self.cfg["page_size"]
            elif isinstance(raw, dict):
                records = records_from_page_result(result)
                total = raw.get("total") or raw.get("totalCount") or 0
                has_more = page * self.cfg["page_size"] < total
            else:
                break

            if not records:
                log.info("没有更多文件")
                break

            log.info(f"  本页 {len(records)} 个文件")

            for rec in records:
                pid = str(rec.get("projectId") or rec.get("id") or "")
                name = rec.get("fileName") or rec.get("name") or pid
                utime = rec.get("updateTime") or rec.get("update_time") or 0
                if not pid:
                    continue
                if self._already_synced(pid, utime):
                    log.info(f"  [已同步] {name}")
                    continue

                ok = self._sync_one(pid, name)
                if ok:
                    self._mark_done(pid, utime, name)
                    new_files.append(name)
                time.sleep(0.5)

            if not has_more:
                break
            page += 1

        log.info(f"\n同步完成！新增 {len(new_files)} 个文件")

        if new_files and self.cfg.get("feishu_webhook"):
            body = f"新同步 **{len(new_files)}** 个:\n" + "\n".join(f"- {f}" for f in new_files[:15])
            notify_feishu(self.cfg["feishu_webhook"], "📝 录音笔同步完成", body)

        return new_files

    # ---------- 同步单个 ----------
    def _sync_one(self, pid: str, name: str) -> bool:
        log.info(f"  [同步] {name}")
        self._last_artifacts_complete = True
        self._last_audio_synced = False
        detail = self.api.get_file_detail(pid)
        if not detail:
            return False

        data = detail.get("data", {})
        if not isinstance(data, dict):
            log.warning(f"    ✗ 文件详情结构异常，跳过: data={type(data).__name__}")
            return False

        fdir, safe = self._recording_paths(pid, data)
        self._last_date_dir = fdir.name
        self._last_stem = safe

        # 转写 → Markdown
        items = data.get("data", [])
        if items:
            dur = int(data.get("media", {}).get("duration", 0))
            md = format_transcription(items, name, dur)
            (fdir / f"{safe}.md").write_text(md, encoding="utf-8")
            log.info(f"    ✓ 转写文本 → {safe}.md")

        # 原始 JSON 备份
        (fdir / f"{safe}_raw.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        if self.cfg.get("download_ai_artifacts", True):
            self._last_artifacts_complete = self._sync_ai_artifacts(pid, safe, fdir)

        self._refresh_daily_transcript(fdir)

        # 音频
        if self.cfg.get("download_audio", True):
            url = data.get("media", {}).get("url", "")
            if url:
                ext = data.get("extensionName", "wav").lower()
                apath = fdir / f"{safe}.{ext}"
                if apath.exists():
                    self._last_audio_synced = True
                    log.info(f"    ✓ 音频已存在，跳过")
                elif self._copy_existing_audio(pid, ext, apath):
                    self._last_audio_synced = True
                    log.info(f"    ✓ 音频 → {safe}.{ext} (从已有备份复制)")
                else:
                    sz = int(data.get("media", {}).get("size", 0)) / 1048576
                    log.info(f"    ↓ 下载音频 ({sz:.0f} MB)...")
                    if self.api.download_audio(url, apath):
                        self._last_audio_synced = True
                        log.info(f"    ✓ 音频 → {safe}.{ext}")
                    else:
                        log.warning(f"    ✗ 音频下载失败")
            else:
                self._last_audio_synced = True
        return True

    def _sync_ai_artifacts(self, pid: str, safe: str, fdir: Path) -> bool:
        complete = True
        try:
            summary = self.api.get_summary_info(pid)
            if summary:
                (fdir / f"{safe}_AI总结_raw.json").write_text(
                    json.dumps(summary, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                data = summary.get("data") if isinstance(summary.get("data"), dict) else {}
                content = str(data.get("content") or "").strip()
                if content:
                    (fdir / f"{safe}_AI总结.md").write_text(content + "\n", encoding="utf-8")
                    log.info(f"    ✓ AI总结 → {safe}_AI总结.md")
                else:
                    complete = False
                    log.info("    - AI总结暂无内容")
            else:
                complete = False
        except Exception as e:
            complete = False
            log.warning(f"    ✗ AI总结获取失败: {e}")

        try:
            mind_map = self.api.get_mind_map(pid)
            if mind_map:
                (fdir / f"{safe}_思维导图_raw.json").write_text(
                    json.dumps(mind_map, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                if mind_map.get("code") == "600010":
                    complete = False
                    log.info("    - 思维导图尚未生成")
                    return complete
                data = mind_map.get("data") if isinstance(mind_map.get("data"), dict) else {}
                nodes = data.get("mindMapInfoList")
                if isinstance(nodes, list) and nodes:
                    (fdir / f"{safe}_思维导图.json").write_text(
                        json.dumps(nodes, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                    (fdir / f"{safe}_思维导图.md").write_text(
                        mind_map_to_markdown(nodes, safe),
                        encoding="utf-8",
                    )
                    log.info(f"    ✓ 思维导图 → {safe}_思维导图.md")
                else:
                    complete = False
                    status = data.get("status")
                    log.info(f"    - 思维导图暂无内容(status={status})")
            else:
                complete = False
        except Exception as e:
            complete = False
            log.warning(f"    ✗ 思维导图获取失败: {e}")

        return complete


# ==================== 配置管理 ====================

def load_config() -> dict:
    if CONFIG_PATH.exists():
        cfg = json.loads(CONFIG_PATH.read_text())
        for k, v in DEFAULT_CONFIG.items():
            cfg.setdefault(k, v)
        return cfg
    CONFIG_PATH.write_text(json.dumps(DEFAULT_CONFIG, ensure_ascii=False, indent=2))
    return DEFAULT_CONFIG.copy()


def parse_auth_from_curl(raw: str) -> tuple[str, str]:
    """Extract X-Session and X-User-Id from a browser "Copy as cURL" command."""
    values = {}
    for name in ("X-Session", "X-User-Id"):
        m = re.search(
            rf"(?i)(?:^|\s)-H\s+(['\"]){re.escape(name)}\s*:\s*([^'\"]+)\1",
            raw,
        )
        if not m:
            m = re.search(rf"(?i){re.escape(name)}\s*:\s*([A-Za-z0-9_.=-]+)", raw)
        if m:
            values[name] = m.group(2 if len(m.groups()) >= 2 else 1).strip()
    return values.get("X-Session", ""), values.get("X-User-Id", "")


def read_multiline(prompt: str) -> str:
    print(prompt)
    print("粘贴完成后按一次空行结束；直接按空行可跳过。")
    lines = []
    while True:
        try:
            line = input()
        except EOFError:
            break
        if not line.strip():
            break
        lines.append(line)
    return "\n".join(lines)


def safe_path_part(value: str) -> str:
    """Return a filesystem-safe folder name for an account label."""
    value = value.strip()
    value = re.sub(r"[/:\\\0]+", "_", value)
    value = re.sub(r"\s+", " ", value)
    return value.strip(" .") or "unknown"


def default_account_save_dir(x_user_id: str, account_label: str = "") -> str:
    label = safe_path_part(account_label or f"iflytek-{x_user_id}")
    return str(Path("~/录音笔同步").expanduser() / label)


def probe_cloud_user_id(x_session: str, x_user_id: str) -> str:
    api = IflytekRecorderAPI(x_session, x_user_id)
    result = api.get_file_list(page_index=1, page_size=5)
    return first_record_user_id(result or "")


def validate_cloud_account(api: IflytekRecorderAPI, expected_user_id: str) -> str:
    result = api.get_file_list(page_index=1, page_size=5)
    actual_user_id = first_record_user_id(result or {})
    if actual_user_id and expected_user_id and actual_user_id != str(expected_user_id):
        raise SystemExit(
            "当前 X-Session 对应的云端账号与配置不一致，已停止同步。\n"
            f"  配置 X-User-Id: {expected_user_id}\n"
            f"  云端返回 userId: {actual_user_id}\n"
            "请在浏览器确认已切换到目标讯飞账号后运行: ./sync.sh --setup"
        )
    return actual_user_id


def do_setup():
    print("=" * 55)
    print("  讯飞录音笔同步 — 配置认证信息")
    print("=" * 55)
    print()
    print("正在打开讯飞录音笔云端页面...")
    webbrowser.open("https://cloud.iflytekrecord.com", new=2)
    print()
    print("登录后打开浏览器开发者工具 Network，找到 api.iflyjz.com 的请求，")
    print("右键该请求，选择 Copy as cURL，然后整段粘贴到这里。")
    print()

    raw_curl = read_multiline("粘贴 Copy as cURL：")
    x_session, x_user_id = parse_auth_from_curl(raw_curl)

    if x_session and x_user_id:
        print("已从 cURL 自动解析 X-Session 和 X-User-Id。")
    else:
        print("未能从 cURL 自动解析，改为手动输入。")
        x_session = input("  X-Session: ").strip()
        x_user_id = input("  X-User-Id: ").strip()

    if not x_session or not x_user_id:
        print("错误：不能为空")
        return

    actual_user_id = ""
    try:
        actual_user_id = probe_cloud_user_id(x_session, x_user_id)
    except Exception as e:
        print(f"警告：无法验证云端账号: {e}")

    if actual_user_id:
        print(f"云端实际账号 userId: {actual_user_id}")
        if actual_user_id != x_user_id:
            print("警告：cURL 里的 X-User-Id 与云端实际返回账号不一致。")
            use_actual = input(f"  是否使用云端实际账号 {actual_user_id}？[Y/n]: ").strip().lower()
            if use_actual not in ("n", "no"):
                x_user_id = actual_user_id

    cfg = load_config()
    previous_user_id = str(cfg.get("x_user_id") or "")
    cfg["x_session"] = x_session
    cfg["x_user_id"] = x_user_id

    default_label = cfg.get("account_label") if previous_user_id == x_user_id else ""
    account_label = input(f"  账号备注/文件夹名 [{default_label or x_user_id}]: ").strip()
    account_label = account_label or default_label or x_user_id
    cfg["account_label"] = account_label

    if previous_user_id == x_user_id and cfg.get("save_dir"):
        suggested_save_dir = cfg["save_dir"]
    else:
        suggested_save_dir = default_account_save_dir(x_user_id, account_label)

    save_dir = input(f"  保存目录 [{suggested_save_dir}]: ").strip()
    cfg["save_dir"] = save_dir or suggested_save_dir
    Path(cfg["save_dir"]).expanduser().mkdir(parents=True, exist_ok=True)

    print(f"  本账号备份目录: {Path(cfg['save_dir']).expanduser()}")

    webhook = input("  飞书 Webhook (可选，回车跳过): ").strip()
    if webhook:
        cfg["feishu_webhook"] = webhook
    CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2))
    print(f"\n✓ 配置已保存: {CONFIG_PATH}")
    root_dir = Path(__file__).resolve().parent.parent
    print("  现在可以运行:")
    print(f"    cd {root_dir}")
    print("    ./sync.sh")


# ==================== 主入口 ====================

def main():
    ap = argparse.ArgumentParser(description="讯飞录音笔 SR502T 云端同步工具")
    ap.add_argument("--setup", action="store_true", help="配置认证信息")
    ap.add_argument("--list", action="store_true", help="仅列出云端文件")
    ap.add_argument("--text-only", action="store_true", help="仅下载转写文本")
    ap.add_argument("--save-dir", help="保存目录")
    ap.add_argument("--feishu", help="飞书 Webhook URL")
    args = ap.parse_args()

    if args.setup:
        do_setup()
        return

    cfg = load_config()
    if not cfg.get("x_session") or not cfg.get("x_user_id"):
        print("尚未配置！请先运行:")
        print(f"  python3 {sys.argv[0]} --setup")
        sys.exit(1)

    if args.text_only:
        cfg["download_audio"] = False
    if args.save_dir:
        cfg["save_dir"] = args.save_dir
    if args.feishu:
        cfg["feishu_webhook"] = args.feishu

    syncer = RecorderSync(cfg)
    actual_user_id = validate_cloud_account(syncer.api, cfg.get("x_user_id", ""))
    if actual_user_id:
        log.info(f"当前云端账号: {actual_user_id}")

    if args.list:
        result = syncer.api.get_file_list()
        if result:
            recs = records_from_page_result(result)
            print(f"\n云端共 {len(recs)} 个文件:\n")
            for r in recs:
                n = r.get("fileName") or r.get("name") or "?"
                p = r.get("projectId") or r.get("id") or "?"
                print(f"  {n:<20s}  ID: {p}")
    else:
        syncer.sync_all()


if __name__ == "__main__":
    main()
