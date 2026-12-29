# Fonts Directory

To keep this repository lightweight, binary font files (`.ttf` / `.otf`) are excluded via `.gitignore`.

Run the bundled pure-Python downloader to fetch all **8 SIL OFL 1.1** (free for personal & commercial use) CJK expressive subtitle fonts:

```bash
python scripts/download_fonts.py
```

For faster GitHub access in mainland China, pass a GitHub proxy mirror prefix:

```bash
python scripts/download_fonts.py --mirror https://ghfast.top/
```

To inspect font packs and licenses without downloading, run `python scripts/download_fonts.py --list`.

## Included Font Roles (8 Fonts, All SIL OFL 1.1)

| `fansubkit ass` Role | ASS Font Family | Filename | Typical Emotion / Use Case | Upstream Source & License |
| --- | --- | --- | --- | --- |
| `main` / `round` | `Resource Han Rounded CN Heavy` | `ResourceHanRoundedCN-Heavy.ttf` | Primary daily dialogue (clean rounded heavy stroke) | [Resource-Han-Rounded](https://github.com/CyanoHao/Resource-Han-Rounded) (SIL OFL 1.1) |
| `round_bold` / `Note` / `JaSub` | `Resource Han Rounded CN Bold` | `ResourceHanRoundedCN-Bold.ttf` | Translator notes & secondary Japanese subtitle line | [Resource-Han-Rounded](https://github.com/CyanoHao/Resource-Han-Rounded) (SIL OFL 1.1) |
| `mincho` | `Source Han Serif SC Heavy` | `SourceHanSerifSC-Heavy.otf` | Literary, serious, or dramatic monologue | [adobe-fonts/source-han-serif](https://github.com/adobe-fonts/source-han-serif) (SIL OFL 1.1) |
| `diamond` | `MaoKenWangFengYaSong` | `MaoKenWangFengYaSong.ttf` | Sharp stylized serif, sarcastic or dignified emphasis | [maoken-fonts/fengyasong](https://github.com/maoken-fonts/fengyasong) (SIL OFL 1.1) |
| `fracture` | `Genkaimincho` | `Genkaimincho.ttf` | Shattered horror, shock, or mental breakdown | Flop Design / `@fontpkg/genkaimincho` (SIL OFL 1.1) |
| `casual` | `Yozai` | `Yozai-Regular.ttf` | Soft handwritten tone, cute or relaxed muttering | [lxgw/yozai-font](https://github.com/lxgw/yozai-font) (SIL OFL 1.1) |
| `brush` | `Ma Shan Zheng` | `MaShanZheng-Regular.ttf` | Brush calligraphy, bold declarations, shouting | [googlefonts/mashanzheng](https://github.com/googlefonts/mashanzheng) (SIL OFL 1.1) |
| `marker` | `LongZhuTi` | `LongZhuTi-Regular.ttf` | Variety-show pop-out punchlines & comedic cues | [maoken-fonts/LongZhuTi](https://github.com/maoken-fonts/LongZhuTi) (SIL OFL 1.1) |

## Practical Notes

- **Custom Location**: Pass `--fonts-dir <path>` to `fansubkit ass` / `fansubkit clip burn`, or set the `FANSUBKIT_FONTS_DIR` environment variable.
- **Keep `fonts/` Clean for `libass`**: Place only `.ttf` / `.otf` binaries directly inside `fonts/`. Store license texts in `fonts/licenses/` so FFmpeg's `libass` does not log font-open warnings on `.txt` files.
- **Automatic Missing-Glyph Fallback**: Expressive display fonts like `Genkaimincho` or `Ma Shan Zheng` may lack rare Simplified Chinese characters. `fansubkit ass` inspects each font's TrueType/OpenType `cmap` + `loca` tables and automatically wraps missing characters with an inline fallback (`Source Han Serif SC Heavy` for `fracture`, `Resource Han Rounded CN Heavy` for all other roles).
