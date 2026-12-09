#!/usr/bin/env python3
"""castle.ai 的測試：用假的 claude 指令，不真的呼叫 Claude。
  python3 lib/tests/test_ai.py
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # 測的是這個資料夾的 lib，不是 .pth 指到的那份
import castle.ai as A  # noqa: E402

tmp = Path(tempfile.mkdtemp())
FAKE = tmp / "bin" / "claude"
FAKE.parent.mkdir()
# 假 claude：把參數、工作目錄、stdin 存下來，照 FAKE_MODE 回不同的輸出
FAKE.write_text(f"""#!{sys.executable}
import json, os, sys, time
rec = {{"argv": sys.argv[1:], "cwd": os.getcwd(), "stdin": sys.stdin.read()}}
open({str(tmp / "rec.json")!r}, "w", encoding="utf-8").write(json.dumps(rec, ensure_ascii=False))
m = os.environ.get("FAKE_MODE", "ok")
if m == "ok": print(json.dumps({{"is_error": False, "structured_output": {{"answer": "好"}}}}))
elif m == "error": print(json.dumps({{"is_error": True, "result": "Credit balance is too low"}}))
elif m == "empty": print(json.dumps({{"is_error": False, "result": "x"}}))
elif m == "garbage": print("OAuth session expired", file=sys.stderr); sys.exit(1)
elif m == "slow": time.sleep(5)
""", encoding="utf-8")
FAKE.chmod(0o755)
os.environ['PATH'] = f"{FAKE.parent}:{os.environ['PATH']}"
SCHEMA = {"type": "object", "properties": {"answer": {"type": "string"}}}
fails = 0


def check(name, ok, detail=""):
    global fails
    fails += not ok
    print(("✓ " if ok else "✗ ") + name + (f"（{detail}）" if detail else ""))


def rec():
    return json.loads((tmp / "rec.json").read_text(encoding="utf-8"))


def raises(exc, **kw):
    try:
        A.ask_json("問題", SCHEMA, **kw)
    except exc as e:
        return str(e)
    return None


os.environ["FAKE_MODE"] = "ok"
got = A.ask_json("中文問題", SCHEMA)
r = rec()
a = r["argv"]
check("成功時回 structured_output", got == {"answer": "好"})
check("prompt 從 stdin 送（中文不亂碼）", r["stdin"] == "中文問題")
check("預設不給工具（--tools 空字串）", a[a.index("--tools") + 1] == "")
check("安全參數都在", all(f in a for f in A.SAFE_FLAGS), " ".join(A.SAFE_FLAGS))
check("用預設模型", a[a.index("--model") + 1] == A.MODEL)
check("帶 schema", json.loads(a[a.index("--json-schema") + 1]) == SCHEMA)
check("沒給 allowed 就沒有 --allowedTools", "--allowedTools" not in a)
check("沒給 cwd 在暫存資料夾跑", r["cwd"].startswith(tempfile.gettempdir()) and not Path(r["cwd"]).exists())

A.ask_json("q", SCHEMA, tools=["Read"], allowed=["Read(//x/**)"], cwd=tmp)
a, r = rec()["argv"], rec()
check("給工具與路徑限制", a[a.index("--tools") + 1] == "Read" and a[a.index("--allowedTools") + 1] == "Read(//x/**)")
check("給 cwd 就在那裡跑", Path(r["cwd"]) == tmp)

os.environ["FAKE_MODE"] = "error"
m = raises(A.AIError)
check("is_error 丟 AIError、帶原因", m is not None and "Credit balance" in m, m)
os.environ["FAKE_MODE"] = "empty"
check("沒有 structured_output 丟 AIError", raises(A.AIError) is not None)
os.environ["FAKE_MODE"] = "garbage"
m = raises(A.AIError)
check("輸出不是 JSON 丟 AIError、帶 exit 與 stderr", m is not None and "exit 1" in m and "OAuth" in m, m)
check("AIError 是 RuntimeError（舊的 except RuntimeError 照樣接得到）", issubclass(A.AIError, RuntimeError))
os.environ["FAKE_MODE"] = "slow"
check("逾時丟 subprocess.TimeoutExpired", raises(subprocess.TimeoutExpired, timeout=1) is not None)

print("全部通過" if not fails else f"{fails} 項失敗")
sys.exit(1 if fails else 0)
