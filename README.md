# mImageViewer 简体中文汉化（非官方）

**这是非官方汉化版，与上游作者无关。** 上游项目：[MikageSawatari/mimageviewer](https://github.com/MikageSawatari/mimageviewer)（MIT License，版权归 SANO Taku / Mikage Sawatari 所有）。

本仓库**不含上游源码**，只存"补丁"：一份日→中词典、一个替换脚本、一条构建流程。每次构建时现场拉取指定版本的上游源码，叠上补丁再编译。

## 这个仓库里有什么

```
translations/zh-CN.json     词典：日文原文 → 简体中文（key 是"解码后的字面量内容"）
translations/exclude.json   排除表：不许替换的 key 或文件（逻辑字符串 / 二进制串）
translations/glossary.md    术语表：保证同一概念全程用词一致
tools/apply_translation.py  提取 / 替换脚本（只用 Python 标准库）
.github/workflows/build-zh.yml  构建流程（手动触发）
LICENSE                     上游 MIT 许可证原文
```

## 怎么用

1. 仓库 `Actions` → `build-zh` → `Run workflow`
2. 参数：
   - `upstream_ref`：上游 tag / 分支 / commit，默认 `v5.10.0`
   - `profile`：`dev-runtime`（默认，**不触发 release 专属的 VLM/VST3 身份校验**）或 `release`
   - `apply_translation`：关掉就编译纯日文上游，用来区分"构建问题"和"翻译问题"
3. 跑完在 Artifacts 下载三样东西：
   - `mImageViewer_zh-CN_portable_vX.Y.Z.zip`（解压即用，配置写在 `data\`）
   - `coverage.json` / `coverage.md`（覆盖率报告 + 未翻译清单）
   - `untranslated.json`（待翻译清单，含文件与行号）

## 已知限制（都是"为了不越界"主动砍掉的，不是 bug）

| 砍掉的东西 | 后果 | 原因 |
| --- | --- | --- |
| AI 模型（8 个 `.onnx`） | AI 超分、去噪、人脸检测不可用 | 上游要求用户另行下载；其中部分模型是 CC BY-NC 等非商业许可，不能打包 |
| `mimageviewer-vlm.exe` | 本地 AI 说明文 / 字幕不可用 | 需要用 llama.cpp + Vulkan SDK 从源码编，本流程不编 |
| `mimageviewer-vst3-host.exe` + `effetune\` | 音響調整（mIV Sound）不可用 | 需要 490 MB 的 VST3 SDK 与 CMake 编 C++ 桥 |
| Authenticode 签名 | 首次运行可能弹 SmartScreen 提示 | 上游签名用作者本机证书，本仓库不持有任何证书 |
| 上游 UI 快照测试 | 不跑 | 译文改变文字宽度，像素快照必然失配；本流程只编译 |

此外：**界面字体**默认还是 Yu Gothic，简体中文可能缺字或出现日式字形。启动后在 `环境设定 → UI 字体` 里选「微软雅黑」即可正常显示（只读取系统字体，不打包字体文件）。后续若要开箱即用，会另开一个"字体回退补丁"，与词典脚本分开。

## 上游版本更新（5 步）

1. 把 `upstream_ref` 改成新 tag（例如 `v5.11.0`）跑一次，`apply_translation` 关掉 → 先确认"新版本不改字也能编译"
2. 打开 `apply_translation` 跑一次 → 下载 `untranslated.json` 与 `coverage.md`
3. 按 `coverage.md` 补 `translations/zh-CN.json` 的新词条（占位符必须和原文一致，脚本会校验）
4. 再跑一次构建
5. 看 `coverage.md` 的覆盖率数字，确认没有回退

## 词典写法

```json
{
  "開く": "打开",
  "{} 件を処理しました": "已处理 {} 项",
  "「{name}」を削除しますか？": "要删除“{name}”吗？"
}
```

- key 必须是**字面量解码后**的内容（源码里写 `\n` 就是真换行，写 `r#"…"#` 也是普通内容）
- 译文里的占位符（`{}` `{:?}` `{name}` `{0}` `{:.1}`）数量与顺序必须与 key 完全一致，否则脚本报错退出、**一个文件都不写**
- 同一句日文全仓库只会有一条译文（按内容匹配），所以"代码里两处比较同一句话"仍然自洽

## 许可与署名

- 上游代码与二进制：MIT，见 `LICENSE`
- 本仓库新增的词典 / 脚本 / workflow：同样以 MIT 发布
- 打包时会一并带上上游的许可证文件（FFmpeg LGPL、PDFium、LibRaw、libavif、dav1d、libyuv、zlib、libjpeg-turbo、egui 等）
