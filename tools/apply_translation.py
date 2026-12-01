#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mImageViewer 简体中文汉化补丁：字符串提取 / 替换工具。

只用 Python 标准库（3.11+；GitHub Actions 的 windows-latest 自带 3.12）。

设计要点（为什么不是一个正则全局替换）：
  1. Rust 里字符串可以有 6 种写法（"", r"", r#".."#、b""、br#".."#、多行 ""），
     还有字符字面量 'a'、生命周期 'a，以及 // /// /* */ 注释。
     用正则做替换一定会打到注释和生命周期上，所以这里写了一个小的词法扫描器，
     只处理"真正的字符串字面量"，其余字节原样保留。
  2. 词典的 key 是"字面量解码之后的内容"（\\n 变成真换行、\\" 变成引号），
     这样同一个日文无论源码里写成 "…" 还是 r#"…"#，都命中同一条译文。
  3. 占位符（{}、{:?}、{name}、{0}、{:.2}）必须在数量、顺序、内容上完全一致，
     否则渲染时会 panic 或者显示错位——不一致就直接报错停下，不写文件。
  4. 写成幂等：对同一个上游版本跑第二次，文件内容不变（因为译文不再是词典 key）。

用法：
  # 提取：扫描源码，生成待翻译清单
  python tools/apply_translation.py extract --root upstream \
      --out translations/untranslated.json

  # 应用：按词典替换，输出覆盖率报告
  python tools/apply_translation.py apply --root upstream \
      --dict translations/zh-CN.json --exclude translations/exclude.json \
      --report-dir build

  # 可选：--include-suspected 强制替换"疑似逻辑字符串"（默认跳过）
  # 可选：--dry-run 只统计不写文件
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

# 日文判定：平假名 / 片假名 / 汉字 / 半角片假名
JP_RE = re.compile(r"[\u3040-\u30ff\u31f0-\u31ff\u4e00-\u9fff\uff66-\uff9d]")

# 不参与替换的目录（相对上游仓库根）
SKIP_DIR_PREFIXES = (
    "target/",
    "vendor/",
    "tools/",           # 开发工具，不随包发布
    "examples/",
    "src/bin/",         # bench / probe 等命令行工具
    "tests/",
)

ESCAPE_MAP = {"n": "\n", "r": "\r", "t": "\t", "0": "\0", "\\": "\\", '"': '"', "'": "'"}


@dataclass
class Literal:
    rel: str                      # 相对仓库根的路径（posix 风格）
    start: int                    # 在文件文本中的起始字节偏移
    end: int                      # 结束偏移（用于切片替换）
    line: int                     # 起始行号（1 基）
    kind: str                     # 'str' | 'raw' | 'byte' | 'byte_raw'
    content: str                  # 解码后的内容
    hashes: int = 0               # raw string 的 # 数量
    in_test: bool = False         # 位于 #[cfg(test)] 块内

    @property
    def placeholders(self) -> list[str]:
        """占位符列表（按出现顺序）。"""
        return parse_placeholders(self.content)


def parse_placeholders(s: str) -> list[str]:
    """按出现顺序取出 {} / {:?} / {name} / {0} 这类占位符，保留原样文本。

    `{{` 和 `}}` 是转义后的字面大括号，不算占位符。
    """
    tokens: list[str] = []
    i, n = 0, len(s)
    while i < n:
        c = s[i]
        if c == "{":
            if s.startswith("{{", i):
                i += 2
                continue
            depth = 0
            j = i
            while j < n:
                if s[j] == "{":
                    depth += 1
                elif s[j] == "}":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            if j >= n:          # 不闭合，原样记下，交给校验去报错
                tokens.append(s[i:])
                break
            tokens.append(s[i:j + 1])
            i = j + 1
        elif s.startswith("}}", i):
            i += 2
        else:
            i += 1
    return tokens


def iter_literals(text: str, rel: str):
    """扫描一段 Rust 源码，产出所有字符串字面量。注释/字符字面量/生命周期会被跳过。"""
    i, n = 0, len(text)
    line = 1
    while i < n:
        c = text[i]

        if c == "\n":
            line += 1
            i += 1
            continue

        # ---- 注释 ----
        if c == "/" and text.startswith("//", i):
            while i < n and text[i] != "\n":
                i += 1
            continue
        if c == "/" and text.startswith("/*", i):
            depth = 1
            i += 2
            while i < n and depth:
                if text[i] == "\n":
                    line += 1
                elif text.startswith("/*", i):
                    depth += 1
                    i += 1
                elif text.startswith("*/", i):
                    depth -= 1
                    i += 1
                i += 1
            continue

        # ---- 字符字面量 / 生命周期 ----
        if c == "'":
            if _skip_char_or_lifetime(text, i) is not None:
                i = _skip_char_or_lifetime(text, i)  # type: ignore[assignment]
                continue
            i += 1
            continue

        # ---- 原始字符串 r"…" / r#"…"# / br#"…"# ----
        m = re.match(r"(b)?r(#*)\"", text[i:i + 300])
        if m and (m.group(1) is None or text[i:i + 2] == "br"):
            prefix_len = len(m.group(0)) - 1
            hashes = len(m.group(2))
            start = i + prefix_len + 1
            terminator = '"' + "#" * hashes
            j = start
            start_line = line
            while j < n and not text.startswith(terminator, j):
                if text[j] == "\n":
                    line += 1
                j += 1
            if j >= n:
                break
            yield Literal(
                rel=rel, start=i, end=j + len(terminator), line=start_line,
                kind="byte_raw" if m.group(1) == "b" else "raw",
                content=text[start:j], hashes=hashes,
            )
            i = j + len(terminator)
            continue

        # ---- 普通 / 字节字符串 ----
        if c == '"' or text.startswith('b"', i):
            byte_str = c == "b"
            start = i + (2 if byte_str else 1)
            buf: list[str] = []
            j = start
            start_line = line
            while j < n:
                ch = text[j]
                if ch == "\\":
                    nxt = text[j + 1:j + 2]
                    if nxt in ESCAPE_MAP:
                        buf.append(ESCAPE_MAP[nxt])
                        j += 2
                        continue
                    if nxt == "u":
                        close = text.find("}", j)
                        if close == -1:
                            break
                        buf.append(chr(int(text[j + 3:close].replace("_", ""), 16)))
                        j = close + 1
                        continue
                    if nxt == "x":
                        buf.append(chr(int(text[j + 2:j + 4], 16)))
                        j += 4
                        continue
                    if nxt == "\n":           # 行尾续行
                        line += 1
                        j += 2
                        while j < n and text[j] in " \t":
                            j += 1
                        continue
                    buf.append(nxt)
                    j += 2
                    continue
                if ch == '"':
                    break
                if ch == "\n":
                    line += 1
                buf.append(ch)
                j += 1
            if j >= n:
                break
            yield Literal(
                rel=rel, start=i, end=j + 1, line=start_line,
                kind="byte" if byte_str else "str",
                content="".join(buf),
            )
            i = j + 1
            continue

        i += 1


def _skip_char_or_lifetime(text: str, i: int):
    """i 指向 `'`。若是字符字面量或生命周期，返回跳过的位置；否则返回 None。"""
    n = len(text)
    j = i + 1
    if j >= n:
        return None

    # 生命周期：'ident 且后面不是 '
    if re.match(r"[A-Za-z_]", text[j]):
        k = j
        while k < n and (text[k].isalnum() or text[k] == "_"):
            k += 1
        if k < n and text[k] != "'":
            return k                      # 生命周期，跳过标识符
        if k >= n:
            return k

    # 字符字面量：'a'  '\n'  '\u{1F600}'  '\''  '\\'
    if text[j] == "\\":
        k = j + 1
        if k < n and text[k] == "u":
            while k < n and text[k] != "}":
                k += 1
            k += 1
        elif k < n and text[k] in "xX":
            k += 4
        else:
            k += 1
        while k < n and text[k] != "'" and text[k] != "\n":
            k += 1
        return k + 1 if k < n and text[k] == "'" else None

    k = j
    while k < n and text[k] != "'" and text[k] != "\n":
        k += 1
    if k < n and text[k] == "'":
        return k + 1
    return None


def test_ranges(text: str) -> list[tuple[int, int]]:
    """找出所有 `#[cfg(test)] mod … { … }` 的区间：这些区间里的字符串是测试断言，不翻译。"""
    ranges: list[tuple[int, int]] = []
    for m in re.finditer(r"#\[cfg\(test\)\]", text):
        i = m.end()
        while i < len(text) and text[i] in " \t\r\n":
            i += 1
        brace = text.find("{", i)
        semi = text.find(";", i)
        if brace == -1:
            continue
        if semi != -1 and semi < brace:
            continue                        # `mod tests;` 是外部文件，由路径规则排除
        depth = 1
        p = brace + 1
        while p < len(text) and depth:
            if text[p] == "{":
                depth += 1
            elif text[p] == "}":
                depth -= 1
            p += 1
        ranges.append((m.start(), p))
    return ranges


SUSPECT_BEFORE = re.compile(
    r"(==|!=|starts_with|ends_with|strip_prefix|strip_suffix|contains|matches!\s*\(|\.get\s*\(|\.find\s*\()\s*$"
)
SUSPECT_AFTER = re.compile(r"^\s*(=>|\|)")


def looks_like_logic(text: str, lit: Literal) -> bool:
    """判断一个字面量是否"被当作逻辑使用"（比较/解析/匹配分支/当作字典 key）。

    这是启发式：命中就进"待确认清单"，默认不替换。
    宁可漏翻，也不要翻出一个运行时会坏的字符串。
    """
    before = text[max(0, lit.start - 48):lit.start]
    after = text[lit.end:lit.end + 24]
    if SUSPECT_BEFORE.search(before):
        return True
    if SUSPECT_AFTER.match(after):
        return True
    return False


def collect(root: Path, exclude: dict) -> tuple[list[Literal], list[Literal], list[str]]:
    """收集所有字面量；返回 (可翻译, 疑似逻辑, 被排除原因列表)。"""
    skip_files = {p.replace("\\", "/") for p in exclude.get("files", [])}
    skip_keys = set(exclude.get("keys", []))
    allowed = set(exclude.get("allow_suspected", []))

    translatable: list[Literal] = []
    suspected: list[Literal] = []
    notes: list[str] = []

    for path in sorted(root.rglob("*.rs")):
        rel = path.relative_to(root).as_posix()
        if any(rel.startswith(p) for p in SKIP_DIR_PREFIXES):
            continue
        if rel in skip_files:
            notes.append(f"skip file: {rel}")
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError) as error:      # 不静默：报出来
            notes.append(f"unreadable: {rel} ({error})")
            continue

        rng = test_ranges(text)
        for lit in iter_literals(text, rel):
            if lit.kind in ("byte", "byte_raw"):
                continue                                    # 字节串不翻译
            if not JP_RE.search(lit.content):
                continue
            if lit.content in skip_keys:
                notes.append(f"skip key: {rel}:{lit.line}")
                continue
            if any(a <= lit.start < b for a, b in rng):
                lit.in_test = True
                continue
            if looks_like_logic(text, lit) and lit.content not in allowed:
                suspected.append(lit)
                continue
            translatable.append(lit)
    return translatable, suspected, notes


def encode_normal(content: str) -> str:
    out: list[str] = []
    for ch in content:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append("\\u{%x}" % ord(ch))
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def encode_raw(content: str, hashes: int) -> str:
    n = hashes
    while True:
        if '"' + "#" * n not in content:
            break
        n += 1
    fence = "#" * n
    return f'r{fence}"{content}"{fence}'


def encode(lit: Literal, translation: str) -> str:
    if lit.kind == "raw":
        return encode_raw(translation, lit.hashes)
    return encode_normal(translation)


def load_json(path: Path, default):
    if not path.exists():
        if default is not None:
            return default
        sys.exit(f"[error] 找不到 {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        sys.exit(f"[error] {path} 不是合法 JSON：{error}")


def cmd_extract(args) -> int:
    root = Path(args.root)
    exclude = load_json(Path(args.exclude), {"files": [], "keys": []})
    translatable, suspected, notes = collect(root, exclude)

    entries: dict[str, dict] = {}
    for lit in translatable:
        e = entries.setdefault(lit.content, {
            "key": lit.content,
            "placeholders": lit.placeholders,
            "suspected": False,
            "occurrences": [],
        })
        e["occurrences"].append({"file": lit.rel, "line": lit.line})

    for lit in suspected:
        e = entries.setdefault(lit.content, {
            "key": lit.content,
            "placeholders": lit.placeholders,
            "suspected": True,
            "occurrences": [],
        })
        e["suspected"] = True
        e["occurrences"].append({"file": lit.rel, "line": lit.line})

    payload = {
        "upstream_root": str(root),
        "summary": {
            "translatable_occurrences": len(translatable),
            "translatable_unique": len({l.content for l in translatable}),
            "suspected_occurrences": len(suspected),
            "suspected_unique": len({l.content for l in suspected}),
        },
        "entries": sorted(entries.values(), key=lambda e: (-len(e["occurrences"]), e["key"])),
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"[extract] 可翻译 {payload['summary']['translatable_unique']} 条"
          f"（出现 {payload['summary']['translatable_occurrences']} 次）；"
          f"疑似逻辑字符串 {payload['summary']['suspected_unique']} 条（已跳过）")
    print(f"[extract] 写出 {out}")
    for note in notes[:10]:
        print(f"  - {note}")
    return 0


def cmd_apply(args) -> int:
    root = Path(args.root)
    dictionary = load_json(Path(args.dict), None)
    exclude = load_json(Path(args.exclude), {"files": [], "keys": []})
    if not isinstance(dictionary, dict):
        sys.exit("[error] 词典必须是 {原文: 译文} 的 JSON 对象")
    meta = dictionary.get("__meta__")
    entries = {k: v for k, v in dictionary.items() if not k.startswith("__")}

    # ---- 词条自检：占位符一致性 ----
    bad: list[str] = []
    for key, value in entries.items():
        if not isinstance(value, str):
            bad.append(f"{key!r}: 译文不是字符串")
            continue
        if parse_placeholders(key) != parse_placeholders(value):
            bad.append(
                f"{key!r} → {value!r}: 占位符不一致 "
                f"{parse_placeholders(key)} vs {parse_placeholders(value)}"
            )
    if bad:
        print("[error] 词典占位符校验失败，未修改任何文件：", file=sys.stderr)
        for line in bad:
            print(f"  - {line}", file=sys.stderr)
        return 2

    translatable, suspected, notes = collect(root, exclude)

    # ---- 逐文件替换（从后往前，避免偏移错位） ----
    by_file: dict[str, list[Literal]] = {}
    for lit in translatable:
        by_file.setdefault(lit.rel, []).append(lit)

    stats = {"files_changed": 0, "replaced": 0, "missing": 0}
    missing: list[dict] = []
    changed_files: list[str] = []

    for rel, lits in sorted(by_file.items()):
        path = root / rel
        text = path.read_text(encoding="utf-8")
        edits = []
        for lit in lits:
            if lit.content in entries:
                edits.append((lit, entries[lit.content]))
            else:
                stats["missing"] += 1
                missing.append({"key": lit.content, "file": rel, "line": lit.line})
        if not edits:
            continue
        for lit, translation in sorted(edits, key=lambda e: -e[0].start):
            text = text[:lit.start] + encode(lit, translation) + text[lit.end:]
            stats["replaced"] += 1
        if not args.dry_run:
            path.write_text(text, encoding="utf-8")
        stats["files_changed"] += 1
        changed_files.append(rel)

    # ---- 覆盖率报告 ----
    unique_targets = {l.content for l in translatable}
    translated = {k for k in unique_targets if k in entries}
    coverage = (len(translated) / len(unique_targets) * 100) if unique_targets else 0.0

    report = {
        "meta": meta,
        "summary": {
            "target_unique": len(unique_targets),
            "target_occurrences": len(translatable),
            "translated_unique": len(translated),
            "coverage_percent": round(coverage, 2),
            "replaced_occurrences": stats["replaced"],
            "files_changed": stats["files_changed"],
            "suspected_skipped_unique": len({l.content for l in suspected}),
            "dict_entries": len(entries),
            "dict_unused": len({k for k in entries} - unique_targets),
        },
        "untranslated": sorted(
            [{"key": k, "occurrences": sum(1 for l in translatable if l.content == k)}
             for k in (unique_targets - translated)],
            key=lambda e: (-e["occurrences"], e["key"]),
        )[: args.max_untranslated],
        "suspected": sorted({l.content for l in suspected})[:200],
        "changed_files": changed_files,
        "missing_hits": missing[:200],
    }

    if args.report_dir:
        out = Path(args.report_dir)
        out.mkdir(parents=True, exist_ok=True)
        (out / "coverage.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        (out / "coverage.md").write_text(render_markdown(report), encoding="utf-8")
        print(f"[apply] 写出 {out / 'coverage.json'} 和 coverage.md")

    print(f"[apply] 覆盖 {len(translated)}/{len(unique_targets)} 条"
          f" = {coverage:.2f}%；替换 {stats['replaced']} 处，改动 {stats['files_changed']} 个文件")
    if args.dry_run:
        print("[apply] --dry-run：未写入任何文件")
    print(f"[apply] 未命中 {stats['missing']} 处（保持日文，不报错）")
    return 0


def render_markdown(report: dict) -> str:
    s = report["summary"]
    lines = [
        "# 汉化覆盖率报告",
        "",
        f"- 目标词条（去重）：**{s['target_unique']}** 条，出现 **{s['target_occurrences']}** 次",
        f"- 已翻译：**{s['translated_unique']}** 条 → 覆盖率 **{s['coverage_percent']}%**",
        f"- 本次替换：{s['replaced_occurrences']} 处，涉及 {s['files_changed']} 个文件",
        f"- 词典条目：{s['dict_entries']}（其中 {s['dict_unused']} 条在本版本用不到）",
        f"- 疑似逻辑字符串（已跳过）：{s['suspected_skipped_unique']} 条",
        "",
        "## 未翻译（按出现次数排序，最多 200 条）",
        "",
        "| 次数 | 原文 |",
        "| --- | --- |",
    ]
    for item in report["untranslated"]:
        key = item["key"].replace("|", "\\|").replace("\n", "⏎")
        lines.append(f"| {item['occurrences']} | {key} |")
    lines.append("")
    lines.append("## 疑似逻辑字符串（默认不翻译，需人工确认）")
    lines.append("")
    for key in report["suspected"]:
        lines.append(f"- {key!r}")
    lines.append("")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="mImageViewer 汉化补丁工具")
    sub = parser.add_subparsers(dest="mode", required=True)

    p_ex = sub.add_parser("extract", help="扫描源码生成待翻译清单")
    p_ex.add_argument("--root", required=True, help="上游仓库根目录")
    p_ex.add_argument("--out", required=True, help="输出的 untranslated.json")
    p_ex.add_argument("--exclude", default="translations/exclude.json")
    p_ex.set_defaults(func=cmd_extract)

    p_ap = sub.add_parser("apply", help="按词典替换源码并输出覆盖率")
    p_ap.add_argument("--root", required=True)
    p_ap.add_argument("--dict", default="translations/zh-CN.json")
    p_ap.add_argument("--exclude", default="translations/exclude.json")
    p_ap.add_argument("--report-dir", default="build")
    p_ap.add_argument("--dry-run", action="store_true")
    p_ap.add_argument("--max-untranslated", type=int, default=200)
    p_ap.set_defaults(func=cmd_apply)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
