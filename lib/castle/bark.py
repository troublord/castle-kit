"""推播到 iPhone：Bark（https://github.com/Finb/Bark）。提醒中心與 castle notify 共用。

設定檔 ~/.config/castle/bark.env（權限 600，不進 git）：
  BARK_KEY=<Bark App 裡的 device key>
  BARK_SERVER=https://api.day.app   # 選填；自架 bark-server 就填自己的位址

也可以直接從指令列發：python3 -m castle.bark info|urgent "文字"
"""
import json
import sys
import urllib.request
from pathlib import Path

CONFIG = Path.home() / ".config/castle/bark.env"
DEFAULT_SERVER = "https://api.day.app"
# 三種強度：只有 urgent 會響
STYLE = {
    "normal": {"level": "timeSensitive", "sound": "silence"},       # 穿過專注模式，不響
    "quiet": {"level": "passive", "sound": "silence"},              # 只進通知中心，不響
    "urgent": {"level": "critical", "volume": 8, "call": "1"},      # 無視靜音與勿擾，重複響約 30 秒
}


def load_config() -> dict:
    cfg = {}
    if CONFIG.exists():
        for line in CONFIG.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                cfg[k.strip()] = v.strip()
    return cfg


def push(title: str, body: str, level: str = "normal", url: str | None = None, group: str = "castle") -> None:
    """發一則推播；發不出去丟 RuntimeError。"""
    cfg = load_config()
    key = cfg.get("BARK_KEY")
    if not key:
        raise RuntimeError(f"{CONFIG} 沒有 BARK_KEY")
    server = (cfg.get("BARK_SERVER") or DEFAULT_SERVER).rstrip("/")
    data = {"device_key": key, "title": title or "Castle", "body": body or " ", "group": group,
            **STYLE.get(level, STYLE["normal"])}
    if url:
        data["url"] = url
    req = urllib.request.Request(f"{server}/push", data=json.dumps(data, ensure_ascii=False).encode("utf-8"),
                                 headers={"Content-Type": "application/json; charset=utf-8"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        d = json.load(resp)
    if d.get("code") != 200:
        raise RuntimeError(f"Bark 回 {d}")


def main(argv: list) -> int:
    levels = {"info": "quiet", "urgent": "urgent"}
    if len(argv) < 2 or argv[0] not in levels:
        print('用法：castle notify info|urgent "文字"（第一行當標題）', file=sys.stderr)
        return 2
    first, _, rest = " ".join(argv[1:]).partition("\n")
    push(first.strip(), rest.strip(), levels[argv[0]])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
