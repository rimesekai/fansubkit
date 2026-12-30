# `fansubkit` 实战避坑与调参指南（Field Guide）

**简体中文** | [English](FIELD_GUIDE.en.md)

> 本文档提炼自大量日语 VTuber 直播切片、多人电台回放、竖屏 Shorts 与歌回 MC 的实战烤肉经验。所有规矩、参数与踩坑解法均来自真实生产排障，旨在帮助人类烤肉曼与 AI Agent 一次绕开最耗时的隐蔽坑位。

---

## 目录

1. [译者注释（`notes.json`）拿捏准则：宁缺毋滥](#1-译者注释notesjson拿捏准则宁缺毋滥)
2. [多人电台与竖屏 ASS 排版调参定稿](#2-多人电台与竖屏-ass-排版调参定稿)
3. [YouTube 下载与 Cookie 轮换失效避坑](#3-youtube-下载与-cookie-轮换失效避坑)
4. [Windows + RTX 50 系列（Blackwell）本地 ASR 避坑](#4-windows--rtx-50-系列blackwell本地-asr-避坑)
5. [FFmpeg `fontsdir`、`-copyts` 与 2×2 抽帧验收陷阱](#5-ffmpeg-fontsdir-copyts-与-22-抽帧验收陷阱)
6. [为什么词级时间戳完胜静音切分，以及延长媒体同步红线](#6-为什么词级时间戳完胜静音切分以及延长媒体同步红线)
7. [多模态复核纪律：亮圈说话人核验与直听漏听补全](#7-多模态复核纪律亮圈说话人核验与直听漏听补全)

---

## 1. 译者注释（`notes.json`）拿捏准则：宁缺毋滥

译者注释的核心原则是 **“宁缺毋滥、点到为止”**——只补齐会让普通观众笑点哑火或语义断层的信息，绝不刷屏说教。

### 1.1 应当添加的场景（存在真实理解断层）

1. **日本特有实物 / 网红商品 / 地域梗**：没见过实物就无法理解主播的画面联想（例如“睡眠用乌冬面被子”由多条白布条拼成 → 像鱿鱼触手）。
2. **日语谐音 / 拆字 / 双关梗**：直译会丢掉笑点且无法靠意译无损传达（如双关造字、强行读音梗、Logo 形似汉字梗）。
3. **强前置老梗 / 圈内黑话**：主播突然玩起往期名场面，路人观众不补一句背景会一头雾水。
4. **单条切片的“零前情”断层补全**：整期回放前文已介绍过、但本条切片未剪入的品牌名、线下活动名或前置小游戏规则，原则上保留原词并补一句简明注释；同类概念译名全片保持简洁统一。

### 1.2 禁止添加的场景（保持画面清爽）

- 靠顺畅意译或上下文就能直接看懂的普通表达（如「Space 语音直播」已足够清晰，不必再注“X 平台功能”）。
- 视频平台 / V 圈观众默认熟知的通用词（歌回、杂谈、SC、自搜、中二病、咬舌头等）。
- 偏离当前笑点的长篇百科科普或炫技式考据。

### 1.3 排版、字数与时长红线

- 统一以 `注：` 开头，每条控制在 **1–2 行、总字数 ≤ 35 字**，确保观众一眼扫完不抢主字幕风头；
- 显示时长不少于 **3 秒**，同屏不堆叠多条注释；
- 视觉采用较小字号 + 柔和配色（`Resource Han Rounded CN Bold`），退居主字幕之后的第二视觉层级；
- **避让画面主 Logo**：横屏电台模板默认顶中往往会撞上节目主 Logo，优先采用左上角左对齐置于空白区域（例如 `align: 7, pos: [58, 360], fontsize: 32`，纯白字心 `#FFFFFF` + 深灰细边 `#2C3038` `outline: 2.8` + 极淡柔影），避开四周装饰贴纸。

---

## 2. 多人电台与竖屏 ASS 排版调参定稿

### 2.1 为什么不要把黑外描边和柔影开得太重？

初学者常把 `outer_outline.width` 拉到 `7.5–10` 再叠加高不透明度重影，结果在 1080p 手机端看字块发黑发闷、笔画粘连。经过多轮压片盲测的横屏双人/多人电台 **方案 B（清爽细黑边）** 基准参数：

- **主角主字幕**：`fontsize: 68`，`max_width: 1320`，底部居中 `pos: [960, 875]`（或依画面 UI 微调）；
- **画外工作人员 / 读题音**：`fontsize: 65`，纯白字心 `#FFFFFF` + **银灰描边 `#8D96A0`**，一眼与主角高饱和代表色拉开主次；
- **双层描边 + 柔影黄金配比**：
  - 内彩边：`outline: 3.4`（角色代表色）；
  - 实黑外边：`outer_outline: {"color": "000000", "width": 5.0}`；
  - 极淡柔影：`soft_shadow: {"color": "000000", "alpha": "C0", "spread": 7, "blur": 5, "x": 0, "y": 2}`。

### 2.2 `max_width` 等比防溢出，禁止只压 `fscx`

当某一句台词超出安全宽度 `max_width` 时，只缩横向 `\\fscx` 会把圆体汉字压成细长“面条字”。`fansubkit ass` 默认同步等比缩放 `\\fscx` 与 `\\fscy`（下限保护 `72%`），既避免折行炸屏，又保住字形比例；遇到明显超长句，仍应优先人工在语义停顿处拆成两轴。

### 2.3 特殊字体缺字（豆腐块）防护

花字与情绪字体（如源界明朝 `Genkaimincho`、马善政楷书、龙珠体）往往缺部分生僻简体汉字或全角符号。`fansubkit ass` 会直接解析真实 TrueType/OpenType `cmap` + `loca` 表（过滤掉 `glyph_id=0` 与空轮廓占位符），遇到缺字自动用 `{\fn...}` 单字精准回退到资源圆体或思源宋体并在终端打印 `[glyph-fallback]` 提示，彻底杜绝压完才发现豆腐块。

---

## 3. YouTube 下载与 Cookie 轮换失效避坑

1. **新版浏览器 App-Bound 加密**：Windows 新版 Chrome / Edge 开启了 App-Bound Cookie 加密，直接运行 `yt-dlp --cookies-from-browser` 经常触发 DPAPI 解密失败。稳妥做法是通过浏览器导出标准 Netscape 格式 `cookies.txt`（务必加入 `.gitignore`，严禁提交到仓库）。
2. **Cookie 几分钟后失效（`cookies are no longer valid`）**：如果你从**日常活跃的主浏览器窗口**导出 YouTube Cookie，Google 的会话安全轮换机制很快会把旧 Cookie 顶掉。
   - **根治解法**：打开一个**无痕 / 隐私窗口**，登录一次 YouTube，立刻导出 `cookies.txt`，然后**直接关闭该无痕窗口**（不要点退出登录）。这样导出的 Cookie 不会和日常标签页争夺轮换，可长期稳定复用。
3. **`n challenge solving failed` 报错**：YouTube 频繁更新播放器 JS 挑战脚本。务必使用最新版 `yt-dlp[default]` 并显式启用 JS 运行时与远程求解组件：
   ```bash
   yt-dlp --js-runtimes node --remote-components ejs:github ...
   ```
4. **PowerShell 5.1 文件名通配符陷阱**：YouTube 视频文件名默认含 `[video_id]` 方括号。在 Windows PowerShell 5.1 中，`Get-Item`、`Get-Content`、`Move-Item` 会把 `[...]` 当作通配符导致“找不到文件”。处理媒体路径时务必使用 `-LiteralPath`。
5. **YAML Frontmatter 中的 `#shorts` 截断坑**：视频标题常包含 `#shorts` 或话题标签。写入 Markdown frontmatter 时，`media:`、`title:`、`url:` 必须用双引号包裹，否则 `#` 会被 YAML 解析器当成行内注释截断。

---

## 4. Windows + RTX 50 系列（Blackwell）本地 ASR 避坑

`fansubkit asr serve` 已将以下全部踩坑内置固化为默认保护；如果你自行排查环境，这些根因会帮你省下几小时：

1. **`CUBLAS_STATUS_NOT_SUPPORTED`**：RTX 5060 / 5070 / 5080 / 5090（Blackwell `sm_120`）在 CTranslate2 上选择 `int8` 或 `int8_float16` 量化可能直接报错。必须锁定 `compute_type="float16"`。
2. **Windows CUDA / cuDNN DLL 找不到**：通过 pip/uv 安装在虚拟环境里的 `nvidia-cublas-cu12`、`nvidia-cudnn-cu12` 不会自动加入 `PATH`。必须在导入 `ctranslate2` / `faster_whisper` 之前，调用 `os.add_dll_directory(...)` 注册 venv 内的 `nvidia/*/bin` 目录。
3. **`faster-whisper` + `PyAV 19` 参数冲突**：新版 PyAV 移除了部分 `av.open(..., metadata_errors=...)` 关键字参数导致解码崩溃。`fansubkit asr serve` 统一改用本机 `ffmpeg` 将任意音视频解码为 `16kHz` 单声道 `float32` PCM 喂给模型，彻底绕开 PyAV 兼容问题。
4. **蒸馏模型开 `word_timestamps=True` 静默崩溃**：`kotoba-whisper-v2.0` 等 2 层 decoder 蒸馏模型在 CTranslate2 上开启词级对齐可能触发底层进程直接崩溃退出。服务端对 `kotoba` / `distil` 模型会自动关闭 `word_timestamps` 改走分段时间戳；需要高精度词级时间戳时优先使用 `large-v3` 或 `large-v3-turbo`。
5. **用完释放显存**：跑完短片后可向 `POST http://127.0.0.1:8123/unload` 发送卸载请求释放显存，无需重启进程。

---

## 5. FFmpeg `fontsdir`、`-copyts` 与 2×2 抽帧验收陷阱

1. **Windows 盘符冒号转义坑**：FFmpeg 滤镜字符串 `-vf "ass=C:\foo\sub.ass:fontsdir=C:\fonts"` 中的冒号和反斜杠极易解析失败。**最稳的跨平台写法**（`fansubkit clip burn` 已内置）：将子进程 `cwd` 切到 `.ass` 所在目录，传入纯相对路径文件名与相对 `fontsdir`（如 `ass=styled.ass:fontsdir=../../fonts`）。
2. **`fonts/` 目录卫生**：`fonts/` 根目录只放 `.ttf` / `.otf` 字体文件，**不要把 `LICENSE.txt` 或 `README.md` 混放在会被 `fontsdir` 扫描到的非必要杂项里**（或将许可统一收入 `fonts/licenses/` 子目录），减少 `libass` 打开非字体文件时的警告噪音。
3. **禁止用 `select='eq(t\,...)'` 抽帧拼验收图**：浮点 PTS 几乎不可能精确等于目标秒数，极易抽出黑格或少帧。`fansubkit clip burn` 统一采用**多路前置 `-ss` 输入 + `xstack` 2×2 拼图**，秒级出图且零漏帧。
4. **带 ASS 字幕临时单帧预览错位坑**：如果你把 `-ss 120` 放在 `-i video.mp4` 之前直接叠加 `-vf "ass=..."`，FFmpeg 会把视频 PTS 重置为 `0`，导致字幕从第 0 秒开始渲染完全错位！预览某秒字幕画面时，必须加上 `-copyts`：
   ```bash
   ffmpeg -ss 118 -copyts -i clip.mp4 -ss 120 -vf "ass=styled.ass:fontsdir=../fonts" -frames:v 1 preview.jpg
   ```

---

## 6. 为什么词级时间戳完胜静音切分，以及延长媒体同步红线

### 6.1 严禁靠静音检测或粗听手工估轴

在超过 20 秒的连麦、快语速杂谈或延长切片尾部补字幕时，用静音能量阈值切轴或凭感觉手估时间点，极易累计 **3–7 秒的时间轴漂移**。

正确做法：保留完整原片 ASR 的**词级时间戳**（`words[]`），当切片需要拉长或补剪片段时，使用 `fansubkit qa align` 通过多锚点实测偏移量，把原片词级时间戳精确映射平移到切片轴上。

### 6.2 延长已有切片媒体前的防覆盖铁律

如果你在 `rajio` 会话中已经完成了大部分人工/AI 校对与翻译，后来发现切片开头或结尾需要多剪几秒：
- 原视频文件变动会改变 `media_sha256`，直接跑导出会触发 `Media changed` 并将阶段重置；
- **严禁直接运行全量重转写（如 `--reset audio`）**，那会直接冲掉你辛辛苦苦精修好的译稿！
- 正确流程：**先备份工作稿** → 替换延长后的媒体 → 用 `fansubkit qa resync` 无损更新音频元数据与 `session.toml` 指纹 → 再用 `fansubkit qa align` 补齐新增尾段。

---

## 7. 多模态复核纪律：亮圈说话人核验与直听漏听补全

1. **视觉亮圈交叉校验说话人（`fansubkit qa lights`）**：多人连麦/电台画面通常带有“发言头像亮起/波形跳动”指示。仅靠纯音频声纹聚类在笑声重叠、连麦插嘴处仍有 5%–10% 误判；用 `fansubkit qa lights` 以 5fps 采样头像区域亮度并与字幕说话人标签交叉比对，可把说话人归属错误压到 **0 mismatches**。
2. **异常空白必须亲耳听原音**：当字幕中出现 `> 3 秒` 的异常空白、上下文突然断层、或主播疑似小声吐槽/唱歌被 VAD 滤掉时，切忌脑补或跳过——直接用 `ffmpeg` 切出该区间 30–60 秒小段 `.mp3`，由人类或支持原生音频输入的多模态 Agent 直接听辨补全。
3. **自带日文花字的 Shorts 必抽联系表**：官方切片/Shorts 往往自带高精度日文特效花字，先抽 `1fps` 联系表扫一遍，既能瞬间修正 ASR 专名误听，也能提前避让中文字幕与原片花字重叠的位置。

---

## 八、原字幕视觉同构原则（Source-Caption Visual Matching）

当原片本身带有**官方硬日文字幕或特效花字**（如料理/企划 Vlog 的固定硬日字、Shorts 里的标题条/吐槽花字）时，不要机械套用同一套默认模板，应遵循**「视觉同构匹配」**原则，让中文字幕像“原生汉化”一样融入画面：

1. **先看帧再定样式**：用 `fansubkit preview` 或 1fps 联系表先观察原日文字幕的视觉属性，再写入 `events.json`：
   - **字体家族对齐**：原片圆体 → `round` / `round_bold`；明朝/衬线/抒情强调 → `mincho` 或 `diamond`；手写软萌备注 → `casual`；粗毛笔/宣言 → `brush`；综艺爆点粗马克笔 → `marker`；恐怖/崩坏震颤字 → `fracture`。
   - **字号与比例协调**：中文字幕视觉高度与原日字保持协调（位于原硬日字正上方时通常为原字的 `0.78×–0.95×`，既不喧宾夺主也清晰好读；替代型/画内译字则尽量与原块体量一致）。
   - **颜色、描边与形态对齐**：对齐原字的字心色、描边色/粗细（单边 vs 双层描边）、投影/柔影强度以及倾斜或对齐方向。可以直接用 `fansubkit sample --video raw.mp4 --at 00:34.5` 自动采样生成 `events.json` 初稿，再配合 `fansubkit loupe` 实时拖动滑动条对照微调，或用 `fansubkit preview --video raw.mp4 --srt sub.zh.srt --events events.json --at 00:34.5 --out check.jpg` 1 秒验图。
