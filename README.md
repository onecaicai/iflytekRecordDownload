# iflytekRecordDownload

讯飞录音笔云端备份工具。

用于备份讯飞录音笔网页端云端数据：录音音频、转写文本、AI 总结和思维导图。支持按账号分目录保存、增量同步、按录音日期和时分秒整理文件，并可在 macOS 上配置每天自动备份。

## 功能

- 从讯飞录音笔网页端读取云端录音列表。
- 下载每条录音对应的 WAV 音频。
- 导出转写文本为 Markdown。
- 同步 AI 总结和思维导图。
- 按账号分别保存，避免多个讯飞账号混在一起。
- 按录音日期创建文件夹；同一天多条录音按时分秒命名。
- 自动生成当天转写合并 Markdown。
- 支持 macOS LaunchAgent 每天自动备份。

## 快速开始

进入项目目录：

```bash
cd iflytekRecordDownload
```

第一次配置：

```bash
./sync.sh --setup
```

脚本会自动打开讯飞录音笔网页端。登录后，在浏览器开发者工具的 Network 面板中找到 `api.iflyjz.com` 请求，右键选择 `Copy as cURL`，把整段 cURL 粘贴到终端。脚本会自动解析 `X-Session` 和 `X-User-Id`。

之后同步：

```bash
./sync.sh
```

只查看云端列表：

```bash
./sync.sh --list
```

只下载文本，不下载音频：

```bash
./sync.sh --text-only
```

## 获取 Copy as cURL

Chrome / Edge：

1. 打开 `https://cloud.iflytekrecord.com` 并登录。
2. 按 `Option + Command + I` 打开开发者工具。
3. 进入 `Network` 标签页。
4. 刷新页面，或点击任意录音。
5. 过滤 `api.iflyjz.com`。
6. 右键 `cloud/v1/page` 或 `cloud/v2/info` 请求。
7. 选择 `Copy` -> `Copy as cURL`。
8. 回到终端粘贴。

Safari：

1. 在 Safari 设置的高级选项中启用“在菜单栏中显示开发菜单”。
2. 打开网页检查器，进入网络面板。
3. 刷新讯飞录音笔网页端。
4. 找到 `api.iflyjz.com` 请求。
5. 复制为 cURL 后粘贴到终端。

## 文件保存结构

默认保存到：

```text
~/录音笔同步/<账号备注>/
```

示例：

```text
~/录音笔同步/工作账号/
  2026年05月14日/
    17时26分49秒.wav
    17时26分49秒.md
    17时26分49秒_AI总结.md
    17时26分49秒_思维导图.md
    17时26分49秒_思维导图.json
    17时26分49秒_raw.json
    2026年05月14日_转写合并.md
```

同一天内多条录音会按录音创建时间排序。当天目录里的 `<日期>_转写合并.md` 会把当天所有转写按时间从早到晚合并，并在每段开头写入具体时分秒。

## 多账号

切换讯飞账号时重新运行：

```bash
./sync.sh --setup
```

在浏览器中退出旧账号并登录新账号，再复制新账号的 `Copy as cURL`。配置时给不同账号填写不同“账号备注/文件夹名”，脚本会分别保存到不同目录。

同步开始前会打印当前云端账号：

```text
当前云端账号: <userId>
```

如果显示的不是目标账号，请停止同步并重新配置。

## 每天自动备份

macOS 上安装每天 02:00 自动备份：

```bash
./install-daily-sync.sh
```

指定每天 23:30：

```bash
./install-daily-sync.sh 23 30
```

日志位置：

```text
~/Library/Logs/iflytek-recorder-sync.log
~/Library/Logs/iflytek-recorder-sync.err
```

## 配置文件

真实配置文件保存在：

```text
files/iflytek_config.json
```

这个文件包含登录态，已被 `.gitignore` 忽略，不要提交到公开仓库。仓库中只提供示例：

```text
files/iflytek_config.example.json
```

## 安全提醒

不要提交以下内容到 GitHub：

- `files/iflytek_config.json`
- 完整 `Copy as cURL`
- `X-Session`
- `New-Signature`
- `X-User-Id`
- 飞书 Webhook
- 录音音频、转写文本、AI 总结、思维导图
- 抓包归档、接口返回 JSON、音频下载 URL

如果登录态曾经被提交到公开仓库，请退出讯飞网页端重新登录，让旧会话失效，并清理 Git 历史后再公开。

## 项目结构

```text
.
├── sync.sh
├── install-daily-sync.sh
├── files/
│   ├── iflytek_recorder_sync.py
│   └── iflytek_config.example.json
└── scripts/
    ├── batch_fetch_ifly.py
    ├── extract_markdown_from_json.py
    ├── extract_transcripts_and_rename_wav.py
    ├── rename_txt_to_chinese_md.py
    ├── rename_wav_chinese_date_only.py
    └── rename_wav_from_txt_filenames.py
```

日常使用优先运行 `./sync.sh`。`scripts/` 下是早期批处理和整理工具，按需使用。

## 依赖

- macOS 或 Linux
- Python 3
- `requests`

`./sync.sh` 会自动创建本地虚拟环境并安装 `requests`。
