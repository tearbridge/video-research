# Video Research

[![License MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

按时间点整理视频画面、字幕、讲解和评论，适用于课程、访谈、产品评测、软件演示和创作分析。可以作为 Codex Skill 使用，也可以直接运行 Python 脚本。

例如，讲师在哪一段解释了这个概念？评测里的两组数据用的是同一套设置吗？作者有没有在评论里更正视频里的说法？

## 运行效果

| 想看什么 | 打开哪个文件 |
| --- | --- |
| 画面与附近的讲解 | `evidence.md`、`overview.jpg`、`frames/` |
| 带时间点的字幕或本地语音转写 | `transcript.txt`、`cues.json` |
| 主楼、回复、作者发言与评论覆盖范围 | `threads.json`、`coverage.json` |
| 资源链接、采样位置与运行状态 | `links.json`、`manifest.json` |
| 下载原片的清理结果 | `storage.json` |

脚本按实际采集结果生成文件。Skill 还会引导助手复查关键帧、区分作者自述与画面证据，并另写 `research.md`。直接跑脚本时由使用者自行整理这份笔记。

## 安装

以 Linux 和 Python 3.11+ 为例。先准备 Git、FFmpeg 和 ffprobe。只看本地视频并关闭语音识别时，无需登录或下载模型。

```bash
git clone --branch v0.3.1 https://github.com/tearbridge/video-research.git "$HOME/.codex/skills/video-research"
cd "$HOME/.codex/skills/video-research"
python3 -B scripts/research.py --help
```

在 Codex 新会话里用 `$video-research` 指定这个 Skill。也可克隆到其他目录，直接使用下列命令。

### 先用自己的视频试跑

```bash
python3 -B scripts/research.py "/path/to/video.mp4" --at 35 --span 2 --samples 12 --no-asr
```

从第 35 秒开始，在两秒内等距取样。首行输出本次档案路径。抽样适合找镜头，精确判断动作周期请看[逐帧复查方法](references/analysis.md)。

### 研究 B 站视频

先安装 yt-dlp，按照[运行说明](references/runtime.md)配置 bili-dl 和需要的可选功能。网页评论采集使用 Playwright 和本机 Google Chrome，离线语音转写使用 faster-whisper。用自己的 BV 号替换示例。

```bash
python3 -B scripts/research.py --doctor
python3 -B scripts/research.py BVxxxxxxxxxx --no-video --comment-source public
python3 -B scripts/research.py BVxxxxxxxxxx --samples 20 --defer-cleanup
```

第一条采集命令只取视频信息和公开评论，第二条会下载视频供补帧研究。把第二条采集输出的档案目录赋给 `ARCHIVE`，看完细节并保存 `research.md` 后再运行下列命令。

```bash
python3 -B scripts/research.py --finish "$ARCHIVE"
```

- 直接采集默认在成功归档并校验后删除本次下载的原片。需要保留时加 `--keep-video`。本地输入文件始终保留。
- 补抓评论可用 `--reuse "$ARCHIVE"`，无需原片。支持用 `--comments` 导入「B站评论导出助手」的 JSON。平台计数相符也无法证明所有历史评论都可见。
- 登录由使用者自主选择，使用独立的 B 站扫码会话。只处理有权访问和保存的内容。请勿分享会话、登录二维码、个人评论库或未经授权的媒体。
- 工作数据默认放在 `~/.local/share/video-research/`。请将 `--out` 和 `VIDEO_RESEARCH_HOME` 设在源码目录之外。

## 测试与来源

```bash
python3 -B -m unittest discover -s tests -v
```

离线测试使用合成评论和测试视频。未安装 FFmpeg 或 ffprobe 时会跳过视频相关用例。

[Skill 工作流程](SKILL.md) · [配置与扫码登录](references/runtime.md) · [第三方来源和许可声明](references/third-party.md)

## 许可证

本项目采用 [MIT 许可证](LICENSE)。第三方代码的署名与许可见[第三方声明](references/third-party.md)。外部依赖、模型和所研究的视频等内容各自适用其原有许可或使用条款。
