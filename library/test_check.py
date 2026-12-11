"""知識庫檢查的離線測試：範例知識庫要通過；故意弄壞的暫存知識庫要抓到每一種問題。"""
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check as C

# 1. repo 附的範例要通過（範例改壞了也會擋 commit）
out = C.check(HERE / "example")
assert not any(out.values()), out

# 2. 弄壞的知識庫
lib = Path(tempfile.mkdtemp())
(lib / "wiki" / "甲").mkdir(parents=True)
(lib / "wiki" / "乙").mkdir(parents=True)
(lib / "archive" / "舊案").mkdir(parents=True)
(lib / "raw" / "甲").mkdir(parents=True)
(lib / "raw" / "甲" / "來源.md").write_text("原樣", encoding="utf-8")
(lib / "index.md").write_text("# 總索引\n", encoding="utf-8")
(lib / "log.md").write_text("## [2026-01-01] ingest | — | [[不存在也不管]]\n", encoding="utf-8")

FM = "---\ntype: topic\ntags: [x]\ncreated: 2026-01-01\nupdated: 2026-01-01\nsources: 1\n---\n> 範圍：測試\n\n"
(lib / "wiki" / "甲" / "筆記.md").write_text(
    FM + "[[乙/筆記]] [[raw/甲/來源]] [[來源]] [[library/archive/舊案/結案]]\n"
    "`[[程式碼裡不算]]`\n```\n[[區塊裡也不算]]\n```\n"
    "[[筆記]]\n"          # 甲/筆記、乙/筆記 都叫筆記，但相對本頁目錄先對到自己 → ok
    "[[不存在的頁]]\n",
    encoding="utf-8")
(lib / "wiki" / "乙" / "筆記.md").write_text(FM + "[[筆記|自己]]\n", encoding="utf-8")
(lib / "wiki" / "乙" / "壞.md").write_text(
    "---\ntype: memo\ntags: x\ncreated: 2026/1/1\nupdated: 2026-01-01\nsources: -1\n---\n"
    "[[筆記]]\n",  # 相對本頁目錄對到 乙/筆記 → ok
    encoding="utf-8")
(lib / "wiki" / "乙" / "沒頭.md").write_text("沒有 frontmatter\n[[甲]]\n", encoding="utf-8")
(lib / "wiki" / "丙.md").write_text(FM + "[[乙/筆記]]\n[[其他/頁]]\n", encoding="utf-8")
# archive 不查 frontmatter，但查連結
(lib / "archive" / "舊案" / "結案.md").write_text("# 結案\n[[甲/筆記]]\n[[消失的頁]]\n", encoding="utf-8")

out = C.check(lib)
fm = {x["file"]: x["problem"] for x in out["frontmatter"]}
assert set(fm) == {"wiki/乙/壞.md", "wiki/乙/沒頭.md"}, fm
for want in ("type 值「memo」", "tags 不是清單", "created 不是", "sources 不是非負整數"):
    assert want in fm["wiki/乙/壞.md"], (want, fm["wiki/乙/壞.md"])
assert "沒有 frontmatter" in fm["wiki/乙/沒頭.md"]

dead = sorted((x["file"], x["link"]) for x in out["deadlink"])
assert dead == sorted([
    ("wiki/甲/筆記.md", "[[不存在的頁]]"),
    ("wiki/乙/沒頭.md", "[[甲]]"),
    ("wiki/丙.md", "[[其他/頁]]"),
    ("archive/舊案/結案.md", "[[消失的頁]]"),
]), dead

amb = [(x["file"], x["link"]) for x in out["ambiguous"]]
assert amb == [], amb  # 丙.md 在 wiki 根目錄，[[乙/筆記]] 寫了完整路徑 → ok

# 歧義：根目錄的頁只寫檔名，對到兩頁
(lib / "wiki" / "丁.md").write_text(FM + "[[筆記]]\n", encoding="utf-8")
out = C.check(lib)
amb = [(x["file"], sorted(x["matches"])) for x in out["ambiguous"]]
assert amb == [("wiki/丁.md", ["wiki/乙/筆記.md", "wiki/甲/筆記.md"])], amb

# 3. 找不到 wiki/ 要報錯，不是默默通過
try:
    C.check(lib / "不存在")
    raise AssertionError("沒有 wiki/ 卻通過")
except FileNotFoundError:
    pass

print("ok")
