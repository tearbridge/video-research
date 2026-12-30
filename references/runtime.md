# 安装与运行

## 本地环境

依赖为 Python 3.11+、FFmpeg、ffprobe、bili-dl 和 yt-dlp。Linux 下默认位置为 `~/.local/share/video-research`，可用 `VIDEO_RESEARCH_HOME` 调整。优先从该目录的 venv 查找命令。无需全局安装或打开 Web 服务。

在新机器上可按下列方式配置。已安装时先运行诊断，缺什么补什么。首次下载模型需要网络，转写时仅用本地模型和 CPU。

```bash
BASE="${VIDEO_RESEARCH_HOME:-$HOME/.local/share/video-research}"
python3 -m venv "$BASE/venv"
"$BASE/venv/bin/python" -m pip install 'bili-dl==2.1.0' 'faster-whisper==1.2.1' 'playwright==1.66.1'
"$BASE/venv/bin/python" -c 'import sys; from faster_whisper import WhisperModel; WhisperModel("base",device="cpu",compute_type="int8",download_root=sys.argv[1])' "$BASE/models"
python3 -B scripts/research.py --doctor
```

[采集工具](https://github.com/Echoziness/bili-dl) 和 [转写工具](https://github.com/SYSTRAN/faster-whisper) 是外置依赖。本目录不分发上游程序、媒体或模型。若要发布，另行复核各项目及权重许可。

## 采集方式

- `auto` 先使用本 Skill 的独立 bili-dl 会话。若未登录，公开接口无法对齐计数时会补看网页。已达到主楼预算时停止。需要关闭浏览器的场合用 `--comment-source public`，仅走公开评论通路。该选项只控制评论，元数据与视频采集仍可使用独立会话。
- `--comment-source browser` 使用本机 Chrome 与 Playwright，临时空白浏览器环境，禁用播放、媒体请求、第三方网站和 POST。直接读取真实 B 站页面可见的评论组件。登录提示、重复游标、无新数据或页数上限停止。不会连接正在使用的 Chrome。依赖 Chrome 稳定版，未安装时仍可走其他采集方式。该实现借鉴 [开源扩展](third-party.md)。
- `--comment-source cli` 仅用独立 bili-dl 会话采集评论。未指定条数时，已知计数在 1–200 的小讨论按时间顺序取可见主楼和回复。其余情况默认按热度取最多 40 个主楼、每楼 12 条回复。显式指定任一条数时使用抽样模式。指定 `--all-comments` 时通过 CLI 解除条数上限，任务超时为 30 分钟。超大评论区优先限量采样。评论采集默认不写入第三方服务。
- `--roots 0` 跳过评论，`--replies 0` 只看主楼。临时浏览器的主楼与每楼回复分别受 `--pages` 限制，默认 10 页。公开预览最多取首页 20 个主楼并优先展开最多 3 个相关评论串，每串仅第一页，用 `--expand 0` 关闭展开。公开样本在不能确认结尾时始终标作样本。
- `--comments PATH` 支持插件的 JSON 格式 `bili-comment-capture/v1`，以及 bili-dl 主楼和指定单楼 JSON。Chrome 扩展请导出 JSON，不要用 Markdown 代替。离线数据没有平台统计时保留为未知。用原来的 BV 档案补充，避免混入其他视频。导入仅使用结构化字段，不执行外部内容。
- 本地文件可以附 `--info info.json --comments comments.json --subs captions.srt`。没有字幕且有声音时默认本地转写。可加 `--no-asr`。原始字幕时间点与自动转写要分开说明。

## 原片与归档

- 直接运行采集脚本时，成功生成证据索引并通过校验后自动清理本次下载的原片。截图、概览、字幕或转写、评论导出、覆盖统计、链接和笔记继续保留。清理后可用 `--reuse` 更新评论。未抽取的镜头需要重新下载。
- 需要补帧和分析时先传 `--defer-cleanup`。将补帧留在该档案中，写好 `research.md` 后执行 `python3 -B scripts/research.py --finish "$ARCHIVE"`。程序按本机 BASE 下的 pending 记录核验原片身份、截图解码、导出条数和笔记。中断后可用同一个 BASE 和原目录再次执行。不要把 pending 记录打包。
- `--keep-video` 明确保留本次下载，与延迟清理互斥。本地输入、外部字幕、用户导入的文件、旧档案、补抓任务和其他文件始终不参与删除。不会遍历历史档案。下载或采集失败、要求计数相符但未对齐、文件被替换或校验失败时保留原片供排查。正常抽样和明确跳过的项目按所选范围校验。
- `storage.json` 记录清理状态。`pending` 等待研究完成，`cleaned` 记录清掉的原片字节数，`kept` 表示明确保留，`incomplete` 和 `unverified` 表示结果不完整或无法确认文件归属。异常中断时可能尚无记录。

## 扫码登录

登录仅用于已获用户同意的 B 站研究。默认会话在 BASE 的 bilibili-session 子目录，独立于浏览器和系统默认 bili-dl 账号。不得查看凭据文件或把会话打包。只使用状态、扫码登录和用户明确要求的退出操作。用户提出注销时调用同一 CLI 的 auth logout。

```bash
"$BASE/venv/bin/bili-dl" --session-dir "$BASE/bilibili-session" auth status
"$BASE/venv/bin/python" -B scripts/authorize.py "$PRIVATE_TEMP_DIR/bili-login.png"
```

只有获得扫码授权后才运行第二条。指定不在研究档案和仓库内的新 PNG 路径。出现 QR_READY 时立即向当前用户展示临时二维码，让用户在 B 站 App 内确认。不要打印链接、会话字段或 QR 密钥。看到 AUTHORIZED 后再继续。超时、扫码未确认或失败不视为登录成功。临时图片在正常退出时由脚本清理。外部公开分享包不得包含二维码、登录材料、原片或原始评论。

## 解释结果

查看 `coverage.json` 和 `evidence.md`。平台计数可能变化，旧记录和新评论的并集也可能高于当前计数。核对主楼的实际回复数、缺项、分页结尾和冲突。插件作者身份来自导出标志，UID 核验以元数据为准。不同渠道冲突时优先保留 UID 核对结果并标记问题。

默认结果在 BASE 下的 library。每次使用新目录，用 `--out` 指定其他位置。0 表示任务运行完成，仍需看覆盖范围。1 表示有缺项，2 表示参数或处理错误，3 表示启用 `--require-counts` 或 `--all-comments` 后计数未确认。不要覆盖既有笔记或让素材进入源码目录。若 BASE 下有用户配置的 archive.md，按本机目录约定处理。

离线回归无需账号和真实数据，执行 `python3 -B -m unittest discover -s tests -q`。
