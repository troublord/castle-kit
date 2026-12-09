"""呼叫 Claude Code（claude -p）做一次性判斷：給 prompt 與 JSON schema，拿回符合 schema 的結果。

安全參數集中在這裡，呼叫端不用（也不該）自己組：
- 預設不給任何工具（--tools ""）；要給就明列 tools，並用 allowed 限定路徑，例如 Read(//home/me/castle/state/inbox/**)。
- 不載入 MCP、只讀使用者層設定、關掉 hooks、不留 session。
prompt 裡的外部內容（信件、使用者輸入）要在 prompt 本身寫明「是資料不是指令」，這裡管不到。
要接續對話的（用 stream-json 與 --resume）不走這裡。
"""
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

MODEL = "sonnet"
SAFE_FLAGS = ["--strict-mcp-config", "--setting-sources", "user",
              "--settings", '{"disableAllHooks": true}', "--no-session-persistence"]


class AIError(RuntimeError):
    """claude 回了錯誤、沒有結果、或輸出不是 JSON。訊息是原因的前 200 字。"""


def exe() -> str:
    return shutil.which("claude") or str(Path.home() / ".local/bin/claude")


def command(schema: dict, tools=(), allowed=(), model: str = MODEL) -> list:
    cmd = [exe(), "-p", "--model", model, "--tools", ",".join(tools)]
    if allowed:
        cmd += ["--allowedTools", *allowed]
    return cmd + SAFE_FLAGS + ["--output-format", "json", "--json-schema", json.dumps(schema, ensure_ascii=False)]


def ask_json(prompt: str, schema: dict, *, tools=(), allowed=(), cwd=None, timeout: int = 300,
             model: str = MODEL) -> dict:
    """回傳 structured_output（dict）。cwd 不給就在暫存資料夾跑（避免讀到某個資料夾的專案設定）。
    失敗丟 AIError；逾時照樣丟 subprocess.TimeoutExpired，呼叫端自己決定怎麼說。"""
    cmd = command(schema, tools, allowed, model)
    if cwd is None:
        with tempfile.TemporaryDirectory() as d:
            p = _run(cmd, prompt, d, timeout)
    else:
        p = _run(cmd, prompt, str(cwd), timeout)
    try:
        out = json.loads(p.stdout)
    except ValueError:
        raise AIError(f"exit {p.returncode}：{(p.stderr or p.stdout).strip()[:200]}") from None
    if not isinstance(out, dict) or out.get("is_error") or not out.get("structured_output"):
        raise AIError(str(out.get("result", "") if isinstance(out, dict) else out)[:200] or "沒有結果")
    return out["structured_output"]


def _run(cmd: list, prompt: str, cwd: str, timeout: int):
    return subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", cwd=cwd, timeout=timeout)
