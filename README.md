# fansubkit

[![CI](https://github.com/rimesekai/fansubkit/actions/workflows/ci.yml/badge.svg)](https://github.com/rimesekai/fansubkit/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](pyproject.toml)
[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/rimesekai/fansubkit/blob/main/notebooks/colab_asr.ipynb)

**简体中文** | [English](README.en.md)

> **End-to-end Agent-Native VTuber & Japanese radio fansub toolkit — expressive multi-font ASS rendering, 3-tier free ASR, lossless clipping/burning, and multimodal QA.**
>
> 资源圆体 + 7 种情绪字体的双层描边柔影 ASS 引擎 · 零成本三档 ASR 方案（免费 Colab T4 / 本地显卡 / 外部 API）· 跨平台安全压制与 2×2 抽帧验收 · 多模态 QA 套件（附标准 Agent Skill）

`fansubkit` 是一套经过大量日语 VTuber 切片、多人电台回放、竖屏 Shorts 与歌回 MC 实战打磨的 **Agent-Native 熟肉制作工具链**。它可以**完全独立运行在任意 `.srt` 字幕上**，也可以与优秀的 AI 翻译工作流工具 [`yjl9903/rajio`](https://github.com/yjl9903/rajio)（另行通过 `npm i -g rajio` 安装）无缝衔接；视觉排版核心致敬 [`yjl9903/shiteharu`](https://github.com/yjl9903/shiteharu) 的 Forge 渲染美学，并用纯开源免费商用字体（SIL OFL 1.1）一键复现高对比海报级熟肉观感。

---

## 排版效果对比（Before / After）

![fansubkit Before / After Showcase](docs/assets/showcase_before_after.jpg)

> **真实实战对照（左：日语原片 / 右：`fansubkit` 压制成片）**：
> - **上排（高饱和双人电台）**：理芽代表色内描边 + 实黑外描边 + 柔影立体主字幕，配左上角避让主 Logo 译者注释；
> - **中排（自带硬日字实拍）**：花谱樱粉双层描边中文字幕精准贴合原片日字上方，配点睛式译者注释；
> - **下排（9:16 竖屏 Shorts × 2）**：左为顶部画内中文译字 + 思源宋体情绪换字演出，右为大花字避让 + 底部乌冬面被子译者注释。
>
> （仓库另附 `examples/generate_showcase.py`，可供本地离线合成测试图验字与调色。）

---

## 为什么选择 `fansubkit`？

- **独立可用，也与 `rajio` 天作之合**：手里只有 `.srt`？直接跑 `fansubkit ass` + `fansubkit clip burn` 即可出片；如果你用 [`yjl9903/rajio`](https://github.com/yjl9903/rajio) 做分批 AI 校对翻译，`fansubkit asr import --format rajio`、`fansubkit clip init`、`fansubkit qa align/resync` 与它原生打通。
- **零付费算力门槛的三档 ASR 矩阵**：没有 Colab Pro 积分、甚至电脑没有独立显卡？免费 Colab T4 Notebook（自动按显存降档 + Google Drive 断点续传）、本地 NVIDIA 显卡零上传服务、外部 OpenAI 兼容免费 API 三条路全打通。
- **7 种情绪字体 + 双层描边柔影 ASS 引擎（`ass`）**：
  - 内置 `round`（资源圆体）、`mincho`（思源宋体）、`diamond`（风雅宋）、`casual`（悠哉体）、`brush`（马善政楷书）、`marker`（龙珠体）、`fracture`（源界明朝）；
  - 支持多说话人 JSON 预设（`--preset`）、逐句覆写与画内译字（`--events`）、译者注释（`--notes`）；
  - 等比 `max_width` 防溢出缩放（不把字压扁）+ 真实 `cmap`/`loca` 缺字单字精准回退。
- **帧精确切片 + Windows 零转义坑压制与 2×2 验收（`clip`）**：
  - 多片段精确拼接（`clip cut`）；
  - 跨平台相对路径 `fontsdir` 烧录（绕开 Windows 盘符冒号转义坑），自动输出四路前置 `-ss` + `xstack` 2×2 验收拼图（`clip burn`）。
- **实战级多模态 QA 套件（`qa`）**：
  - `qa lights`：5fps 头像/发言亮圈像素级说话人交叉校验，把多人连麦插嘴误判压到 0；
  - `qa align`：基于整期词级时间戳的多锚点偏移补轴，彻底告别 3–7 秒静音估轴漂移；
  - `qa resync`：延长切片媒体后无损同步 `session.toml` 指纹与音频元数据，不丢一句人工精修稿。
- **开箱即用的「圈子三件套」与 Agent Skill**：内置神椿系（KAMITSUBAKI STUDIO / V.W.P）完整示例包、一键模板脚手架 `fansubkit init`，以及可直接装入 Claude Code / Antigravity / Cursor 的 [`skills/fansubkit/SKILL.md`](skills/fansubkit/SKILL.md)。

---

## 三档免费 / 低成本 ASR 方案矩阵

> 即使你**没有 Colab Pro 付费算力（Compute Units）**，甚至**本机没有独立显卡**，也能零门槛跑通整套流程：

| 档位 | 适用场景 | 成本 | 硬件要求 | 核心工具 / 入口 | 特色与保护机制 |
| --- | --- | --- | --- | --- | --- |
| **Tier 1：免费 Google Colab T4** | 长回放 / 强 BGM 歌回 / 多人连麦（推荐主力） | **$0**（免费版可用） | 仅需浏览器 | [`notebooks/colab_asr.ipynb`](notebooks/colab_asr.ipynb) | 自动探测显存：免费 **T4 (~15 GB)** 自动切换保守 batch + 阶段间 GC + 可选 `--skip-separation`；支持 **Google Drive 断点续传**（断线不丢人声与转写）；若你有 L4/A100 自动切高速档，跑满 **BS-RoFormer 人声分离 + Whisper Large-v3/Turbo** |
| **Tier 2：本机 NVIDIA GPU 服务** | `< 2 分钟` Shorts / 极速出稿 / 离线隐私 | **$0** | 本机 NVIDIA 显卡 | `fansubkit asr serve` | 启动本地 OpenAI 兼容接口（`/v1/audio/transcriptions`），**内置 Windows + RTX 50 系 Blackwell (`sm_120`) 全套修复**（锁定 `float16`、自动注册 venv CUDA DLL、FFmpeg 解码绕开 PyAV 19、蒸馏模型安全保护），用完 `POST /unload` 释显存 |
| **Tier 3：外部免费 API / 已有 `.srt`** | 轻薄本 / 纯 CPU / Mac 无独显 | **$0** / 极低 | 任意电脑 | Groq 等 OpenAI 兼容接口 或 直接接 `.srt` | 完全跳过本地重依赖与 GPU，直接将现成 `.srt` 喂给 `fansubkit ass` + `fansubkit clip burn`，零 GPU 也能享受全套精烤排版与质检 |

---

## 5 分钟搭建你自己的「推 / 圈子三件套」

想要 AI 烤肉不翻车（不听错专词、不串戏、不带翻译腔），最有效的方法不是堆砌冗长 Prompt，而是维护轻量、可复用的**三件套上下文包**：

1. **视觉预设（`Preset`）**：定义每位成员的官方代表色、画外工作人员银灰配色、安全边距与译者注释坐标。
2. **术语与 ASR 避坑库（`Glossary`）**：把**「高频 ASR 误听还原表」**（作用于日语校对 + 填入 Whisper `initial_prompt`）和**「专有名词固定译法表」**拆开维护，从源头拦截同音乱码（如 `観測車` → `観測者`、`神椿放送部` → `神椿報奏部`）。
3. **角色语感表（`Persona` / AI Character Voice Sheet）**：用极简的性格底色、Do / Don't 规则、直译 vs 人设译法对比、以及成员互称表锁死每个人说话的灵魂。

仓库自带完整的**神椿系（KAMITSUBAKI STUDIO / V.W.P）实战示例包**供直接参考，也支持一条命令生成属于你自己的空白模板：

```bash
# 查看官方神椿系实战示例（Preset + Glossary + Persona）
# - examples/presets/kamitsubaki_vwp.json
# - examples/glossaries/kamitsubaki.md
# - examples/personas/kamitsubaki.md

# 5 分钟生成你自己的推/团体三件套模板
fansubkit init preset   --out presets/my_group.json
fansubkit init glossary --out glossaries/my_group.md
fansubkit init persona  --out personas/my_group.md
```

---

## 工作流一览

```text
原片 / 直播回放
  │
  ├─► [可选] fansubkit init preset|glossary|persona  ──► 搭建圈子三件套（配色 + ASR避坑术语 + 角色人设）
  ├─► [可选] fansubkit clip cut                      ──► 帧精确多段切片拼接
  ├─► 3-Tier ASR（免费 Colab T4 / 本地 asr serve / 外部 API）
  │     ├─► [可选] fansubkit asr diarize             ──► WeSpeaker ONNX 说话人分离
  │     └─► fansubkit asr import --format srt|rajio  ──► 导出独立 .srt 或 rajio 会话工作区
  ├─► 校对与人设润色（独立编辑 .srt，或配合 `npm i -g rajio` 分批精校）
  ├─► fansubkit ass --preset ... --events ... --notes ...
  │                                                  ──► 7 种情绪字体 + 双层描边柔影 + 缺字保护 ASS
  ├─► fansubkit clip burn --qa-out qa_2x2.jpg        ──► 跨平台压制成片 + 2×2 抽帧验收图
  └─► fansubkit qa lights / align / resync           ──► 5fps 亮圈核验 / 词级补轴 / 无损同步指纹
```

---

## 快速开始

### 1. 安装（核心零 GPU 依赖）

需要 Python `>= 3.10` 和系统 PATH 中的 `ffmpeg` / `ffprobe`。

```bash
# 方式 A：无需 clone 仓库，用 uv 一行全局安装（推荐）
uv tool install git+https://github.com/rimesekai/fansubkit.git

# 方式 B：克隆仓库本地开发 / 按需安装可选功能组
git clone https://github.com/rimesekai/fansubkit.git
cd fansubkit

# 核心安装包（零重型依赖，支持 ass / preview / clip / init / context / fonts / doctor / asr import / qa align & resync）
pip install -e .

# 按需安装可选功能组：
pip install -e ".[qa]"       # 5fps 亮圈说话人核验（numpy + pillow）
pip install -e ".[asr]"      # 本地 NVIDIA GPU ASR 服务端（faster-whisper + fastapi）
pip install -e ".[diarize]"  # 本地 WeSpeaker ONNX 声纹分离
pip install -e ".[all]"      # 全部安装
```

> **搭配 `rajio` 使用（可选）**：如需使用 `rajio` 的分批 AI 校对/翻译工作流，请按官方方式单独安装：
> ```bash
> npm install -g rajio
> ```

### 2. 一键下载免费商用字体（SIL OFL 1.1）与环境自检

仓库不包含大体积二进制字体文件；直接使用内置 `fansubkit fonts` 命令即可一键拉取全部 **8 款 SIL OFL 1.1 免费商用字体**，并用 `fansubkit doctor` 体检环境：

```bash
# 查看字体清单与开源授权
fansubkit fonts list

# 一键下载到 ./fonts 目录（国内可加 --mirror https://ghfast.top/）
fansubkit fonts download --dir fonts

# 体检 ffmpeg / 8 款字体 / 可选扩展 / GPU / rajio 就绪状态
fansubkit doctor --fonts-dir fonts
```

### 3. 一键体验示例排版与 Before/After 生成器

```bash
# 使用自带示例字幕 + 神椿系 V.W.P 预设生成动态 ASS
fansubkit ass \
  --srt examples/sample.srt \
  --preset examples/presets/kamitsubaki_vwp.json \
  --events examples/sample_events.json \
  --notes examples/sample_notes.json \
  --fonts-dir fonts \
  --out examples/out/sample.ass

# 生成零版权 Before/After 效果对比图（需已安装 ffmpeg 与 pillow）
python examples/generate_showcase.py
```

---

## CLI 命令速查

| 命令 | 作用 | 示例 |
| --- | --- | --- |
| `fansubkit ass` | 生成双层描边柔影、多角色分色与多情绪字体 ASS | `fansubkit ass --srt sub.zh.srt --preset examples/presets/kamitsubaki_vwp.json --notes notes.json --out styled.ass` |
| `fansubkit loupe` | 本地浏览器审片对照台（实时编辑 `events`/`notes` + 热重载） | `fansubkit loupe --video clip.mp4 --srt sub.zh.srt --preset examples/presets/kamitsubaki_vwp.json` |
| `fansubkit sample` | 从原片硬字幕自动采样字色/描边/字高/安全避让框 | `fansubkit sample --video clip.mp4 --at 00:34.5 --placement above` |
| `fansubkit preview` | 1 秒精确 PTS 单帧 / 多时间点字幕样式预览图 | `fansubkit preview --video clip.mp4 --ass styled.ass --at 01:25,02:49 --out preview.jpg` |
| `fansubkit clip cut` | 帧精确多段切片与无损拼接 | `fansubkit clip cut --src vod.mp4 --parts "00:05:10-00:06:40" --out clip.mp4` |
| `fansubkit clip burn` | 跨平台安全 `fontsdir` 压制 + 2×2 抽帧验收 | `fansubkit clip burn --video clip.mp4 --ass styled.ass --fonts-dir fonts --out export.mp4 --qa-out qa.jpg` |
| `fansubkit clip init` | 从整期会话与 `plan.json` 初始化切片工作区 | `fansubkit clip init --episode-session sessions/ep01 --plan plan.json --sessions-root sessions` |
| `fansubkit init` | 生成 `preset` / `glossary` / `persona` 空白模板 | `fansubkit init glossary --out glossaries/my_oshi.md` |
| `fansubkit context` | 按 `--cast` 切片术语与人设（离线 `rajio` 或紧凑实时同传） | `fansubkit context --glossary examples/glossaries/kamitsubaki.md --persona examples/personas/kamitsubaki.md --cast 理芽,Guiano --mode offline --whisper-prompt` |
| `fansubkit fonts` | 列出或一键下载 8 款 SIL OFL 1.1 商用免费字体 | `fansubkit fonts download --dir fonts` |
| `fansubkit doctor` | 体检 `ffmpeg` / 字体 / 可选扩展 / GPU / `rajio` 环境 | `fansubkit doctor --fonts-dir fonts` |
| `fansubkit asr serve` | 启动本地 OpenAI 兼容 Whisper GPU 服务 | `fansubkit asr serve --model turbo --port 8123` |
| `fansubkit asr import` | 将词级 Whisper JSON 导入 `.srt` 或 `rajio` | `fansubkit asr import --transcript transcript.json --format srt --out sub.ja.srt` |
| `fansubkit asr diarize` | 基于 WeSpeaker ONNX 对人声轨做说话人分离 | `fansubkit asr diarize --audio vocals.wav --segments transcript.json --speakers "A,B" --out diarize.json` |
| `fansubkit asr colab` | 运行/定位免费 Colab T4 人声分离+转写流水线 | `fansubkit asr colab --print-notebook-path` |
| `fansubkit qa lights` | 5fps 发言头像亮圈像素交叉校验说话人 | `fansubkit qa lights --clip clip.mp4 --segments segments.toml --regions-config rois.json` |
| `fansubkit qa align` | 从整期词级时间戳精确对齐延长切片尾段 | `fansubkit qa align --episode-raw ep_segments.toml --clip-segments clip_segments.toml --anchor 1:120 --ep-start 300 --ep-end 360` |
| `fansubkit qa resync` | 延长媒体后无损同步 `session.toml` 指纹与元数据 | `fansubkit qa resync --session sessions/clip01 --media clips/clip01.mp4` |

---

## 安装 Agent Skill（Claude Code / Antigravity / Cursor）

将 [`skills/fansubkit/`](skills/fansubkit/) 复制到你所用 AI Coding Agent 的技能目录即可直接激活完整熟肉制作与质检工作流：

- **Antigravity**：复制到 `~/.gemini/config/skills/fansubkit/`（全局）或 `<project>/.agents/skills/fansubkit/`（项目级）
- **Claude Code**：复制到 `~/.claude/skills/fansubkit/` 或 `<project>/.claude/skills/fansubkit/`

---

## 目录结构

```text
fansubkit/
├── src/fansubkit/
│   ├── ass.py              # 多字体情绪 ASS 引擎（双层描边/柔影/预设/cmap 缺字保护）
│   ├── loupe.py            # 本地浏览器审片对照台（实时热重载 + 滑动条/并排对比）
│   ├── sampler.py          # 原字幕视觉样式采样器（字色/描边/字高/避让框）
│   ├── preview.py          # PTS 精确单帧/网格字幕预览
│   ├── context.py          # 按 --cast 切片术语与人设（离线/实时双模式）
│   ├── fonts.py            # 内置 SIL OFL 1.1 字体清单与下载器
│   ├── doctor.py           # 环境体检命令
│   ├── clip.py             # 帧精确切片、跨平台烧录与 2×2 xstack 抽帧验收
│   ├── templates.py        # `fansubkit init preset|glossary|persona` 模板生成器
│   ├── asr_server.py       # 本地 RTX 50 系兼容 OpenAI-API Whisper 服务端
│   ├── asr_colab.py        # 自适应显存（T4/L4/A100）BS-RoFormer + Whisper 流水线
│   ├── asr_import.py       # 词级 Whisper JSON -> 独立 .srt 或 rajio 会话导入
│   ├── diarize.py          # 通用 WeSpeaker ONNX 多说话人声纹分离
│   ├── qa.py               # 5fps 亮圈说话人核验 / 词级补轴 / 无损指纹同步
│   ├── asr_cli.py          # `fansubkit asr` 子命令入口
│   └── cli.py              # 零 GPU 依赖统一 CLI 入口
├── notebooks/
│   └── colab_asr.ipynb     # 免费 Colab T4 一键人声分离 + Whisper 转写笔记本
├── scripts/
│   └── download_fonts.py   # 8 款 SIL OFL 1.1 免费商用字体零依赖下载器
├── skills/fansubkit/
│   └── SKILL.md            # 标准 Agent Skill 规范
├── docs/
│   ├── FIELD_GUIDE.md      # 实战避坑与调参指南（中文）
│   ├── FIELD_GUIDE.en.md   # Field Guide: pitfalls & recipes (English)
│   └── assets/             # Before/After 效果对比展示图
├── examples/
│   ├── presets/            # 神椿 V.W.P / 双人电台 / 竖屏 Shorts ASS 样式预设
│   ├── glossaries/         # 神椿实战术语与 ASR 避坑库 + 空白模板
│   ├── personas/           # 神椿实战角色语感表 + 空白模板
│   ├── sample.srt          # 零版权示例字幕
│   ├── sample_events.json  # 逐句情绪覆写与画内译字示例
│   ├── sample_notes.json   # 译者注释示例
│   └── generate_showcase.py# 一键生成 Before/After 对比图
├── tests/                  # Pytest 自动化测试套件
├── pyproject.toml
└── LICENSE                 # MIT
```

---

## 版本演进（v0.2.0 新增）

- [x] **轻量本地浏览器审片对照台（`fansubkit loupe`，借鉴 `shiteharu/Loupe`）**：零前端构建依赖的本地 HTTP + SPA 页面，支持原片与成片同步滑动条/并排对照、实时热重载编辑 `events.json` / `notes.json`、缺字与 CPS 预警、一键采样原字幕与导出 `.ass`；
- [x] **原字幕视觉采样辅助（`fansubkit sample`）**：自动识别或按 `--roi` 采样原片硬日文字幕的填充色、描边色、字高与安全避让 Y 坐标，直接生成 `events.json` 覆写片段；
- [x] **实拍展示图模式（`examples/generate_showcase.py --mode real`）**：支持传入自己的原片/成片截帧一键生成统一浅灰双栏对比卡片。

---

## 姊妹项目与致谢

- **姊妹项目（Agent-Native 本地化套件）**：[**`rimesekai/mangakit`**](https://github.com/rimesekai/mangakit) — 无损漫画去字、气泡探测、OpenType 竖排渲染与像素级质检工具链。
- **实战避坑与调参指南**：[中文版 `docs/FIELD_GUIDE.md`](docs/FIELD_GUIDE.md) | [English `docs/FIELD_GUIDE.en.md`](docs/FIELD_GUIDE.en.md)
- **开源协议**：本项目全部原创代码与文档采用 [MIT License](LICENSE)。
- **特别致谢**：
  - [**`yjl9903/rajio`**](https://github.com/yjl9903/rajio)：感谢 `rajio` 提供的优秀结构化日语音视频校对与翻译会话模型；`fansubkit` 与其会话格式兼容，但**不包含任何 `rajio` 源码**，请按其协议另行安装（`npm i -g rajio`）。
  - [**`yjl9903/shiteharu`**](https://github.com/yjl9903/shiteharu)：感谢 `shiteharu`（Forge 排版哲学）对资源圆体白字粗黑边、双层描边、底层柔影与情绪换字视觉美学的启发。
- **版权与隐私声明**：本仓库不包含任何视频原片、音轨、第三方字幕合集、个人 Cookie 或 API 密钥；展示图 `docs/assets/showcase_before_after.jpg` 仅为工具排版效果对照演示，画面原素材版权归原权利方（KAMITSUBAKI STUDIO 等）所有。请在遵守创作者与平台二次创作规范的前提下使用本工具。
