"""知識庫檢查：掃整個 wiki/ 與 archive/，查 frontmatter、死連結、歧義連結。

用法：castle library check [知識庫路徑]
  不給路徑時用 $CASTLE_LIBRARY，再沒有就用 ~/castle/library。
  規則見 .claude/specs/library.md。

檢查項目：
  frontmatter  （只查 wiki/）五欄位齊全；type 在 TYPES 內；tags 是清單；
               created、updated 是 YYYY-MM-DD；sources 是非負整數
  deadlink     [[連結]] 找不到頁面（查 wiki/、archive/、index.md；log.md 不查；
               指到 raw/ 的檔案算有效）
  ambiguous    [[連結]] 對到兩個以上的頁面

頁面的完整路徑：wiki 頁相對 wiki/（如 `我/個人檔案`），archive 頁寫 `library/archive/...`。
連結解析順序：完整路徑 → 相對本頁目錄 → 唯一路徑尾段 → 唯一檔名；
同一層有多個候選算 ambiguous。程式碼區塊與 inline code 裡的 [[ ]] 不算，![[ ]] 嵌入也不算。

輸出：一個 JSON 物件，每項一個清單；全部為空代表通過。
結束碼：0 通過、1 有問題、2 檢查本身出錯。
"""

import json
import os
import posixpath
import re
import sys
import traceback
from pathlib import Path

FIELDS = ["type", "tags", "created", "updated", "sources"]
TYPES = {"index", "topic", "decision-log", "article"}

LINK_RE = re.compile(r"(?<!!)\[\[([^\]]+)\]\]")
FENCE_RE = re.compile(r"^(`{3,}|~{3,})")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def strip_inline_code(line):
    out, i, n = [], 0, len(line)
    while i < n:
        if line[i] != "`":
            out.append(line[i]); i += 1; continue
        j = i
        while j < n and line[j] == "`":
            j += 1
        run = j - i
        k, close = j, -1
        while k < n:
            if line[k] == "`":
                k2 = k
                while k2 < n and line[k2] == "`":
                    k2 += 1
                if k2 - k == run:
                    close = k2; break
                k = k2
            else:
                k += 1
        if close == -1:
            out.append(line[i:j]); i = j
        else:
            out.append(" " * (close - i)); i = close
    return "".join(out)


def strip_code(text):
    out, fence_char, fence_len = [], None, 0
    for line in text.split("\n"):
        s = line.strip()
        if fence_char is None:
            m = FENCE_RE.match(s)
            if m:
                fence_char, fence_len = m.group(1)[0], len(m.group(1))
                out.append(""); continue
            out.append(strip_inline_code(line))
        else:
            if s and set(s) == {fence_char} and len(s) >= fence_len:
                fence_char, fence_len = None, 0
            out.append("")
    return "\n".join(out)


def normalize(raw):
    t = raw.split("|", 1)[0].split("#", 1)[0].strip()
    if not t:
        return ""
    if t.endswith(".md"):
        t = t[:-3]
    for prefix in ("library/wiki/", "wiki/"):
        if t.startswith(prefix):
            t = t[len(prefix):]
    return t.lstrip("/")


def links_of(text):
    for i, line in enumerate(strip_code(text).split("\n"), start=1):
        for m in LINK_RE.finditer(line):
            t = normalize(m.group(1))
            if t:
                yield i, t, m.group(1)


class Resolver:
    def __init__(self, pages):
        self.pages = pages
        self.parts = {r: r.split("/") for r in pages}

    def resolve(self, target, src):
        target = posixpath.normpath(target)
        if target in self.pages:
            return "ok", target
        cand = posixpath.normpath(posixpath.join(posixpath.dirname(src), target))
        if cand in self.pages:
            return "ok", cand
        tp = target.split("/")
        for matches in (
            [r for r, p in self.parts.items() if len(p) >= len(tp) and p[-len(tp):] == tp],
            [r for r, p in self.parts.items() if p[-1] == tp[-1]],
        ):
            if len(matches) == 1:
                return "ok", matches[0]
            if len(matches) > 1:
                return "ambiguous", matches
        return "none", None


def raw_checker(lib):
    raw = lib / "raw"
    names = None

    def valid(target):
        nonlocal names
        if target.startswith("raw/") or target.startswith("library/raw/"):
            p = lib / target.removeprefix("library/")
            return p.exists() or p.with_name(p.name + ".md").exists()
        if names is None:
            files = [p for p in raw.rglob("*") if p.is_file()] if raw.is_dir() else []
            names = {p.stem for p in files} | {p.name for p in files}
        return target.split("/")[-1] in names

    return valid


def parse_frontmatter(text):
    if not text.startswith("---"):
        return None
    fm, key = {}, None
    for line in text.split("\n")[1:]:
        if line.strip() == "---":
            return fm
        m = re.match(r"^([A-Za-z_-]+):\s*(.*)$", line)
        if m:
            key = m.group(1)
            fm[key] = m.group(2).strip()
        elif key and re.match(r"^\s+-\s+", line):
            fm[key] = (fm[key] + "\n" if fm[key] else "") + line.strip()
    return None  # 沒有結尾的 ---


def check_frontmatter(rel, text):
    fm = parse_frontmatter(text)
    if fm is None:
        return [{"file": rel, "problem": "沒有 frontmatter 或沒有結尾的 ---"}]
    probs = [f"缺 {f}" for f in FIELDS if f not in fm]
    v = fm.get("type", "").strip("'\"")
    if "type" in fm and v not in TYPES:
        probs.append(f"type 值「{v}」不在允許值內（{'、'.join(sorted(TYPES))}）")
    tags = fm.get("tags")
    if tags is not None and not (re.match(r"^\[.*\]$", tags) or tags.startswith("- ")):
        probs.append("tags 不是清單")
    for k in ("created", "updated"):
        v = fm.get(k, "").strip("'\"")
        if k in fm and not DATE_RE.match(v):
            probs.append(f"{k} 不是 YYYY-MM-DD")
    v = fm.get("sources")
    if v is not None and not v.isdigit():
        probs.append("sources 不是非負整數")
    return [{"file": rel, "problem": "；".join(probs)}] if probs else []


def check(lib):
    lib = Path(lib)
    wiki, archive = lib / "wiki", lib / "archive"
    if not wiki.is_dir():
        raise FileNotFoundError(f"找不到 {wiki}")
    pages = {p.relative_to(wiki).as_posix()[:-3]: p for p in wiki.rglob("*.md")}
    wiki_pages = set(pages)
    if archive.is_dir():
        pages.update({"library/archive/" + p.relative_to(archive).as_posix()[:-3]: p
                      for p in archive.rglob("*.md")})
    if (lib / "index.md").exists():
        pages["library/index"] = lib / "index.md"
    res, valid_raw = Resolver(pages), raw_checker(lib)

    out = {k: [] for k in ("frontmatter", "deadlink", "ambiguous")}
    for rel, path in pages.items():
        text = path.read_text(encoding="utf-8")
        f = path.relative_to(lib).as_posix()
        if rel in wiki_pages:
            out["frontmatter"] += check_frontmatter(f, text)
        for line, target, raw in links_of(text):
            status, r = res.resolve(target, rel)
            if status == "ok":
                continue
            if status == "ambiguous":
                out["ambiguous"].append({"file": f, "line": line, "link": f"[[{raw}]]",
                                         "matches": [pages[m].relative_to(lib).as_posix() for m in r]})
            elif not valid_raw(target):
                out["deadlink"].append({"file": f, "line": line, "link": f"[[{raw}]]"})
    return out


def main(argv):
    sys.stdout.reconfigure(encoding="utf-8")
    lib = argv[0] if argv else os.environ.get("CASTLE_LIBRARY") or Path.home() / "castle" / "library"
    out = check(lib)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 1 if any(out.values()) else 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception:
        traceback.print_exc()
        sys.exit(2)
