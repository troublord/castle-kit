"""TheCastle 提醒中心。

每則提醒是 reminders.json 裡的一筆設定；castle-remind timer 每分鐘跑 `remind.py run`，
照清單判斷要不要發，執行時不用 AI。經 Bark 推到 iPhone（castle.bark）：
normal 時效性、不響；quiet 安靜送達、不響；urgent 重要警示、大聲重複響。點通知開管理頁按「完成」，
標成 done 後面排的不再發。Bark 發不出去就記在 failed，之後每分鐘重試，CATCH_UP 分鐘內都發不出去就放棄。
也是待辦的正本：沒有時間點的待辦（when 空、skip_if done）不推播、只列著；
有日期的待辦（due）當天 09:00 推一次，沒完成就留在今日報的逾期區（agenda()）。

  remind.py list                                   列出全部提醒與狀態、下一次發送
  remind.py add <id> [--at "YYYY-MM-DD HH:MM"]… [--cron "分 時 日 月 週"]…
                [--until "YYYY-MM-DD HH:MM"] [--skip-if-done] [--level normal|quiet|urgent]
                (--text "文字" | --run "指令") [--replace]
  remind.py add <id> --todo --text "文字"          沒有時間的待辦：不推播，可按完成
  remind.py add <id> --due YYYY-MM-DD --text "文字" 有日期的待辦：當天 09:00 推一次（另給 --at 就用那個時間）
  remind.py agenda [YYYY-MM-DD]                    今日報用：今天的、逾期沒完成的、沒時間的待辦、七天數量（JSON）
  remind.py done <id> | undone <id> | rm <id>
  remind.py add <id> --cron "…" --each --text "文字"  重複任務：每一次各自完成
  remind.py done <id> ["YYYY-MM-DD HH:MM"]          重複任務給那一次；不給＝逾期那次，沒有就下一次
  remind.py missed <id> ["YYYY-MM-DD HH:MM"]        重複任務記「這次沒做」
  remind.py reschedule <id> YYYY-MM-DD              一次性待辦改到那天（當天 09:00 推，改回未完成）
  remind.py send <id>                              馬上發一次（測試用，不算進排程）
  remind.py run                                    排程用：發這一分鐘（與漏掉的 60 分鐘內）該發的
  remind.py morning                                morning 那則的內容（今天的判斷＋今日報網址）
  remind.py ensure-todo <id> "文字"                沒有就新增待辦、已完成就換文字改回未完成、未完成就不動；印 added／reopened／open（服務失敗通知用）
  remind.py page                                   重寫管理頁 ~/castle/www/remind/index.html
"""
import fcntl
import json
import re
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from castle import bark
from castle.site import ORIGIN, TIMEZONE

TZ = ZoneInfo(TIMEZONE)
DIR = Path.home() / "castle/state/remind"
LIST = DIR / "reminders.json"      # 設定清單（欄位）
STATUS = DIR / "status.json"       # 發過哪些時間點、訊息編號、完成時間
LOCK = DIR / ".lock"
LOGF = Path.home() / "castle/log/remind.log"
CATCH_UP = 60                      # 排程沒跑到（重開機等）時，往回補發幾分鐘內的
RUN_TIMEOUT = 420                  # content 是指令時最多等幾秒
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
FMT = "%Y-%m-%d %H:%M"
DUE_AT = "09:00"                   # 有日期的待辦沒給時間時，當天幾點推
LEVELS = ("normal", "quiet", "urgent")
PAGE_URL = ORIGIN + "/remind/"  # 點 Bark 通知開管理頁按完成


def log(msg: str) -> None:
    LOGF.parent.mkdir(parents=True, exist_ok=True)
    with LOGF.open("a", encoding="utf-8") as f:
        f.write(f"{datetime.now(TZ):%Y-%m-%d %H:%M:%S} {msg}\n")


def out(text: str) -> None:
    sys.stdout.buffer.write((text + "\n").encode("utf-8"))


@contextmanager
def locked():
    DIR.mkdir(parents=True, exist_ok=True)
    with LOCK.open("w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def _read(path: Path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def _write(path: Path, data) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tmp.replace(path)


def load_list() -> list:
    return _read(LIST, [])


def load_status() -> dict:
    s = _read(STATUS, {})
    s.setdefault("items", {})
    return s


def item_status(s: dict, rid: str) -> dict:
    return s["items"].setdefault(rid, {"done": None, "sent": []})


def parse_time(text: str) -> datetime:
    try:
        return datetime.strptime(text.strip(), FMT).replace(tzinfo=TZ)
    except ValueError:
        raise ValueError(f"時間格式要是 YYYY-MM-DD HH:MM：{text}") from None


# ---- cron（分 時 日 月 週；週 0 與 7 都是星期日）----

def _field(spec: str, lo: int, hi: int) -> set:
    vals = set()
    for part in spec.split(","):
        step = 1
        if "/" in part:
            part, s = part.split("/")
            step = int(s)
        if part == "*":
            a, b = lo, hi
        elif "-" in part:
            a, b = map(int, part.split("-"))
        else:
            a = b = int(part)
        if a < lo or b > hi or a > b:
            raise ValueError(f"cron 欄位超出範圍：{spec}")
        vals.update(range(a, b + 1, step))
    return vals


def cron_parse(expr: str):
    f = expr.split()
    if len(f) != 5:
        raise ValueError(f"cron 要 5 個欄位：{expr}")
    dow = {0 if d == 7 else d for d in _field(f[4], 0, 7)}
    return (_field(f[0], 0, 59), _field(f[1], 0, 23), _field(f[2], 1, 31), _field(f[3], 1, 12), dow,
            f[2] != "*", f[4] != "*")


def cron_match(c, t: datetime) -> bool:
    mi, hr, dom, mon, dow, dom_set, dow_set = c
    if t.minute not in mi or t.hour not in hr or t.month not in mon:
        return False
    d_ok, w_ok = t.day in dom, (t.isoweekday() % 7) in dow
    if dom_set and dow_set:  # 標準 cron：兩個都指定時任一符合
        return d_ok or w_ok
    return d_ok and w_ok


def matches(r: dict, t: datetime) -> bool:
    for w in r["when"]:
        if w.startswith("cron "):
            if cron_match(cron_parse(w[5:]), t):
                return True
        elif parse_time(w) == t:
            return True
    return False


def active(r: dict, st: dict, t: datetime) -> bool:
    if r.get("until") and t > parse_time(r["until"]):
        return False
    if r.get("skip_if") == "done" and st.get("done"):
        return False
    if is_rep(r) and occ_state(st, t.strftime(FMT)):
        return False  # 重複任務這一次已完成或記成沒做
    return True


# ---- 重複任務：skip_if occurrence，每一次（時間點）各自記狀態 ----
OCC = "occurrence"
OCC_KEEP = 60


def is_rep(r: dict) -> bool:
    return r.get("skip_if") == OCC


def occ_state(st: dict, key: str):
    """那一次的狀態：done／missed／None。"""
    return ((st.get("occ") or {}).get(key) or {}).get("state")


def _day_slots(r: dict, day) -> list:
    return [datetime.combine(day, datetime.strptime(h, "%H:%M").time()).replace(tzinfo=TZ) for h in _slots_on(r, day)]


def last_slot(r: dict, now: datetime):
    """now 以前（含）最近的一次；早於 since（開始追蹤）就算沒有。最多往回 35 天。"""
    since = parse_time(r["since"]) if r.get("since") else None
    for i in range(36):
        past = [t for t in _day_slots(r, (now - timedelta(days=i)).date()) if t <= now]
        if past:
            t = max(past)
            return t if not since or t >= since else None
    return None


def next_slot(r: dict, now: datetime, days: int = 7):
    """now 之後最近的一次（不管完成與否），days 天內沒有就 None。"""
    for i in range(days + 1):
        later = [t for t in _day_slots(r, (now + timedelta(days=i)).date()) if t > now]
        if later:
            return min(later)
    return None


def pending_slot(r: dict, st: dict, now: datetime):
    """指令沒給時間點時用：逾期沒處理的那次，沒有就下一次。"""
    t = last_slot(r, now)
    if t and not occ_state(st, t.strftime(FMT)):
        return t
    return next_slot(r, now, 40)


def set_occ(rid: str, slot, state, by: str = "指令") -> str:
    """重複任務某一次記 done／missed，None＝改回。回傳那一次的時間點。"""
    r = next((x for x in load_list() if x["id"] == rid), None)
    if not r:
        raise ValueError(f"沒有這則提醒：{rid}")
    if not is_rep(r):
        raise ValueError(f"{rid} 不是重複任務")
    now = datetime.now(TZ)
    with locked():
        s = load_status()
        st = item_status(s, rid)
        occ = st.setdefault("occ", {})
        if slot:
            t = parse_time(str(slot).replace("T", " ")[:16])
        elif state is None:
            keys = sorted(occ)
            if not keys:
                raise ValueError(f"{rid} 沒有已處理的一次可以改回")
            t = parse_time(keys[-1])
        else:
            t = pending_slot(r, st, now)
            if not t:
                raise ValueError(f"{rid} 找不到要處理的那一次")
        if not matches(r, t):
            raise ValueError(f"{t.strftime(FMT)} 不是 {rid} 的時間點")
        key = t.strftime(FMT)
        if state is None:
            occ.pop(key, None)
        else:
            occ[key] = {"state": state, "at": now.isoformat(timespec="seconds")}
            for k in sorted(occ)[:-OCC_KEEP]:
                occ.pop(k)
        _write(STATUS, s)
    log(f"{ {'done': '完成', 'missed': '這次沒做', None: '改回'}[state] } {rid} {key}（{by}）")
    return key


def next_time(r: dict, st: dict, after: datetime):
    fixed = [parse_time(w) for w in r["when"] if not w.startswith("cron ")]
    cands = [t for t in fixed if t > after and active(r, st, t)]
    if any(w.startswith("cron ") for w in r["when"]):
        t = after.replace(second=0, microsecond=0)
        for _ in range(8 * 24 * 60):
            t += timedelta(minutes=1)
            if cands and t >= min(cands):
                break
            if matches(r, t) and active(r, st, t):
                cands.append(t)
                break
    return min(cands) if cands else None


def validate(r: dict) -> None:
    if not ID_RE.match(r.get("id", "")):
        raise ValueError("id 只能用小寫英數與 -，40 字以內")
    if not r.get("when") and r.get("skip_if") != "done":
        raise ValueError("when 至少要一個時間點或 cron（沒時間的待辦要 skip_if done）")
    if r.get("due"):
        try:
            datetime.strptime(r["due"], "%Y-%m-%d")
        except ValueError:
            raise ValueError(f"due 格式要是 YYYY-MM-DD：{r['due']}") from None
        if r.get("skip_if") != "done":
            raise ValueError("有日期的待辦要能按完成（skip_if done）")
    for w in r["when"]:
        cron_parse(w[5:]) if w.startswith("cron ") else parse_time(w)
    if r.get("until"):
        parse_time(r["until"])
    if r.get("skip_if") not in (None, "done", OCC):
        raise ValueError("skip_if 只有 done、occurrence（重複任務）")
    if is_rep(r):
        if not any(w.startswith("cron ") for w in r["when"]) or any(not w.startswith("cron ") for w in r["when"]):
            raise ValueError("重複任務的 when 只能是 cron")
        if r.get("due"):
            raise ValueError("重複任務不能有 due")
        if r.get("since"):
            parse_time(r["since"])
    if r.get("level", "normal") not in LEVELS:
        raise ValueError("level 只有 normal（時效性、不響）、quiet（安靜送達）、urgent（重要警示、會響）")
    c = r.get("content")
    if not (isinstance(c, str) and c.strip()) and not (isinstance(c, dict) and c.get("run")):
        raise ValueError("content 要是文字，或 {\"run\": \"指令\"}")


# ---- 發送 ----

def build_text(r: dict, slot: datetime | None, now: datetime) -> str:
    c = r["content"]
    if isinstance(c, dict):
        p = subprocess.run(["bash", "-lc", c["run"]], capture_output=True, text=True, timeout=RUN_TIMEOUT)
        body = p.stdout.strip()
        if p.returncode != 0 or not body:
            raise RuntimeError(f"內容指令失敗（exit {p.returncode}）：{(p.stderr or p.stdout).strip()[:300]}")
        return body[:3800]
    lines = [f"⏰ {c}"]
    info = []
    fixed = sorted(parse_time(w) for w in r["when"] if not w.startswith("cron "))
    if slot is None:
        info.append("測試")
    elif slot in fixed and len(fixed) > 1:
        info.append(f"第 {fixed.index(slot) + 1}／{len(fixed)} 次")
    if r.get("until"):
        u = parse_time(r["until"])
        info.append(f"截止 {u.month}/{u.day} {u:%H:%M}")
    if slot is not None and (now - slot) > timedelta(minutes=2):
        info.append(f"原定 {slot:%H:%M}，晚了 {int((now - slot).total_seconds() // 60)} 分鐘")
    if info:
        lines.append("（" + "，".join(info) + "）")
    return "\n".join(lines)


def deliver(r: dict, text: str) -> None:
    """推到 iPhone；第一行當標題，點通知開管理頁。發不出去丟例外（呼叫端不記成發過，下一分鐘重試）。"""
    first, _, rest = text.partition("\n")
    bark.push(first.removeprefix("⏰ ").strip() or "提醒", rest.strip() or "⏰", r.get("level", "normal"),
              url=PAGE_URL, group="remind")


def fire(r: dict, slot: datetime | None, now: datetime) -> None:
    key = slot.strftime(FMT) if slot else None
    try:
        text = build_text(r, slot, now)
    except Exception as e:
        text = f"⏰ 提醒「{r['id']}」的內容產生失敗：{e}"
        log(f"{r['id']} 內容失敗：{e}")
    with locked():  # 產內容時使用者可能剛按完成：發之前再看一次
        s = load_status()
        st = item_status(s, r["id"])
        if slot and (key in st["sent"] or not active(r, st, slot)):
            return
        try:
            deliver(r, text)
        except Exception:
            if key and key not in st.setdefault("failed", []):
                st["failed"].append(key)  # 沒發出去：記下來，下一分鐘 tick 重試（CATCH_UP 分鐘內）
                _write(STATUS, s)
            raise
        if key:
            st["sent"] = (st["sent"] + [key])[-50:]
            if key in st.get("failed", []):
                st["failed"].remove(key)
        _write(STATUS, s)
    log(f"發送 {r['id']} {key or '測試'}")


def tick(now: datetime | None = None) -> None:
    simulated = now is not None  # 測試用：指定「現在」
    now = (now or datetime.now(TZ)).replace(second=0, microsecond=0)
    with locked():
        s = load_status()
        last = datetime.fromisoformat(s["last_tick"]) if s.get("last_tick") else now - timedelta(minutes=1)
        s["last_tick"] = now.isoformat()
        _write(STATUS, s)
    start = max(last + timedelta(minutes=1), now - timedelta(minutes=CATCH_UP))
    due = []
    for r in load_list():
        st = item_status(s, r["id"])
        t = start
        while t <= now:
            if matches(r, t) and t.strftime(FMT) not in st["sent"] and active(r, st, t):
                due.append((r, t))
            t += timedelta(minutes=1)
        for k in st.get("failed", []):  # 之前發不出去的，CATCH_UP 分鐘內重試
            ft = parse_time(k)
            if ft < start and now - ft <= timedelta(minutes=CATCH_UP) and k not in st["sent"] and active(r, st, ft):
                due.append((r, ft))
    for r, t in due:
        try:
            fire(r, t, now if simulated else datetime.now(TZ))
        except Exception as e:  # 單則失敗不擋其他則；沒記成發過，下一分鐘會重試
            log(f"{r['id']} 發送失敗：{e}")


def mark_done(rid: str, by: str) -> None:
    """標成 done，後面排的不再發。"""
    with locked():
        s = load_status()
        st = item_status(s, rid)
        if not st.get("done"):
            st["done"] = datetime.now(TZ).isoformat(timespec="seconds")
        _write(STATUS, s)
    log(f"完成 {rid}（{by}）")


# ---- morning 的內容：今日報產生的今天判斷＋今日報網址 ----

def morning() -> None:
    today = datetime.now(TZ).date().isoformat()
    path = Path.home() / f"castle/state/today/brief-{today}.txt"
    for _ in range(30):  # 早上鏈還沒跑完就等，最多 5 分鐘
        if path.exists():
            break
        time.sleep(10)
    url = (Path.home() / ".config/castle/today_url")
    url = url.read_text().strip() if url.exists() else "（今日報網址尚未設定）"
    body = path.read_text(encoding="utf-8").strip() if path.exists() else \
        "今天的判斷還沒產生（早上排程可能出錯，看 journalctl --user -u castle-morning）。"
    out(f"{body}\n\n今日報：{url}")


# ---- 操作（CLI 與管理頁共用；錯誤丟 ValueError）----

def add_item(r: dict, replace: bool = False, by: str = "指令") -> None:
    r.setdefault("level", "normal")
    validate(r)
    with locked():
        rs = load_list()
        if any(x["id"] == r["id"] for x in rs):
            if not replace:
                raise ValueError(f"已經有 {r['id']}，換一個 id（指令要覆蓋加 --replace）")
            rs = [x for x in rs if x["id"] != r["id"]]
        rs.append(r)
        _write(LIST, rs)
    log(f"新增 {r['id']}（{by}）：{json.dumps(r, ensure_ascii=False)}")


def ensure_todo(rid: str, text: str, by: str = "指令") -> str:
    """確保有一則沒完成的待辦（服務失敗「只通知一次」靠它）：
    沒有 → 新增沒有時間的待辦，回 added；有但已完成 → 換成新文字、改回未完成，回 reopened；有且未完成 → 不動，回 open。"""
    r = next((x for x in load_list() if x["id"] == rid), None)
    if r and not item_status(load_status(), rid).get("done"):
        return "open"
    add_item({"id": rid, "when": [], "skip_if": "done", "content": text}, replace=bool(r), by=by)
    if r:
        set_done(rid, False, by)
    return "reopened" if r else "added"


def set_done(rid: str, done: bool, by: str = "指令", slot=None) -> None:
    r = next((x for x in load_list() if x["id"] == rid), None)
    if not r:
        raise ValueError(f"沒有這則提醒：{rid}")
    if is_rep(r):
        set_occ(rid, slot, "done" if done else None, by)
        return
    if done:
        mark_done(rid, by)
        return
    with locked():
        s = load_status()
        item_status(s, rid)["done"] = None
        _write(STATUS, s)
    log(f"取消完成 {rid}（{by}）")


def remove(rid: str, by: str = "指令") -> None:
    with locked():
        rs = load_list()
        if not any(x["id"] == rid for x in rs):
            raise ValueError(f"沒有這則提醒：{rid}")
        _write(LIST, [x for x in rs if x["id"] != rid])
    log(f"刪除 {rid}（{by}）")


def reschedule(rid: str, day: str, by: str = "指令") -> None:
    """一次性待辦改到某天：due 換成那天、when 換成那天 DUE_AT、拿掉 until、改回未完成。"""
    try:
        d = datetime.strptime(str(day)[:10], "%Y-%m-%d").date()
    except ValueError:
        raise ValueError(f"日期格式要 YYYY-MM-DD：{day}")
    if d < datetime.now(TZ).date():
        raise ValueError("不能改到今天以前")
    with locked():
        rs = load_list()
        r = next((x for x in rs if x["id"] == rid), None)
        if not r:
            raise ValueError(f"沒有這則提醒：{rid}")
        if r.get("skip_if") != "done" or any(w.startswith("cron ") for w in r["when"]):
            raise ValueError("只有一次性的待辦能改日期")
        r["due"] = d.isoformat()
        r["when"] = [f"{d.isoformat()} {DUE_AT}"]
        r.pop("until", None)
        _write(LIST, rs)
        s = load_status()
        item_status(s, rid)["done"] = None
        _write(STATUS, s)
    log(f"改日期 {rid} → {d.isoformat()}（{by}）")


def snapshot() -> dict:
    """管理頁與 list 用：每則設定＋狀態＋下一次。"""
    s = load_status()
    now = datetime.now(TZ)
    items = []
    for r in load_list():
        st = item_status(s, r["id"])
        nxt = next_time(r, st, now)
        c = r["content"]
        items.append({**r, "content": c if isinstance(c, str) else None,
                      "run": None if isinstance(c, str) else c["run"],
                      "done": st.get("done"), "occ": st.get("occ") or {}, "sent": st["sent"], "next": nxt.strftime(FMT) if nxt else None})
    return {"now": now.strftime(FMT), "last_tick": s.get("last_tick"), "items": items}


# ---- 管理頁：web.py 把 /remind 開頭的交給 http()；頁面 page.html → ~/castle/www/remind/ ----

PAGE_SRC = Path(__file__).with_name("page.html")
PAGE_OUT = Path.home() / "castle/www/remind/index.html"


def web_add(b: dict) -> None:
    """網頁新增只收固定文字，不收指令（tailnet 內誰都打得到這支 API）。"""
    if not isinstance(b.get("content"), str):
        raise ValueError("網頁只能新增固定文字的提醒；要跑指令用 castle remind add --run")
    text = b["content"].strip()
    if not text:
        raise ValueError("內容要填")
    rid = str(b.get("id") or "").strip().lower() or "r-" + datetime.now(TZ).strftime("%m%d-%H%M%S")
    when = [str(w).strip().replace("T", " ") for w in b.get("when") or [] if str(w).strip()]
    when = [w if w.startswith("cron ") else w[:16] for w in when]
    r = {"id": rid, "when": when, "content": text, "level": b.get("level") if b.get("level") in LEVELS else "normal"}
    if b.get("due"):
        r["due"] = str(b["due"])[:10]
        r["skip_if"] = "done"
        if not when:
            r["when"] = [f"{r['due']} {DUE_AT}"]
    if b.get("until"):
        r["until"] = str(b["until"]).replace("T", " ")[:16]
    if b.get("skip_if_done"):
        r["skip_if"] = "done"
    old = next((x for x in load_list() if x["id"] == r["id"]), None)
    if old and old.get("content") == r["content"] and old.get("when") == r["when"]:
        return  # 管理頁排隊重送：同 id、同內容已經加過，當成功
    add_item(r, by="管理頁")


def refresh_today() -> None:
    """網頁改了待辦就在背景重產今日報，不等它跑完；同時多次由 castle today 的 flock 排隊。"""
    try:
        subprocess.Popen(["bash", "-lc", "castle today refresh"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except Exception as e:
        log(f"今日報 refresh 叫不起來：{e}")


def http(h, method: str):
    path = h.path.split("?")[0].rstrip("/")
    try:
        if method == "GET" and path == "/remind/list":
            return h._send(200, snapshot())
        if method == "POST" and path in ("/remind/add", "/remind/done", "/remind/undone", "/remind/rm", "/remind/reschedule", "/remind/missed"):
            n = min(int(h.headers.get("Content-Length") or 0), 20000)
            b = json.loads(h.rfile.read(n) or b"{}")
            by = "今日報" if b.get("from") == "today" else "管理頁"
            if path == "/remind/add":
                web_add(b)
            elif path == "/remind/rm":
                remove(str(b.get("id")), by=by)
            elif path == "/remind/reschedule":
                reschedule(str(b.get("id")), str(b.get("due")), by=by)
            elif path == "/remind/missed":
                set_occ(str(b.get("id")), b.get("slot") or None, "missed", by=by)
            else:
                set_done(str(b.get("id")), path == "/remind/done", by=by, slot=b.get("slot") or None)
            refresh_today()
            return h._send(200, snapshot())
        return h._send(404, {"error": "沒有這個功能"})
    except ValueError as e:
        return h._send(400, {"error": str(e)})
    except Exception as e:
        log(f"管理頁 {path} 失敗：{type(e).__name__}: {e}")
        return h._send(500, {"error": "中控出錯了，等一下再試，或用 castle remind"})


# ---- 今日報與早上判斷用的待辦----

def _slots_on(r: dict, day) -> list:
    """這則在 day 這天的發送時間點（HH:MM）。"""
    out_ = []
    for w in r["when"]:
        if not w.startswith("cron "):
            t = parse_time(w)
            if t.date() == day:
                out_.append(t.strftime("%H:%M"))
    crons = [cron_parse(w[5:]) for w in r["when"] if w.startswith("cron ")]
    if crons:
        t = datetime.combine(day, datetime.min.time()).replace(tzinfo=TZ)
        for _ in range(24 * 60):
            if any(cron_match(c, t) for c in crons):
                out_.append(t.strftime("%H:%M"))
            t += timedelta(minutes=1)
    return sorted(set(out_))


def agenda(today=None, days: int = 7) -> dict:
    """今天的（有時間點在今天、或今天到期）、逾期沒完成的、沒時間的待辦，與之後 days 天每天幾則。
    跑指令產生內容的（morning）不列。每則：id、title、time（HH:MM 或 None）、due（日期或 None）、
    kind（today／overdue／todo；todo＝沒時間或到期日還沒到）、task（能按完成）、done、level。
    upcoming：之後 days 天每則每天第一個時間點（id、title、date、time、task、level），早上判斷用。"""
    real = datetime.now(TZ)
    today = today or real.date()
    ref = real if today == real.date() else datetime.combine(today, datetime.max.time()).replace(tzinfo=TZ, microsecond=0)
    s = load_status()
    items, counts, upcoming, routine = [], {}, [], []
    for r in load_list():
        if not isinstance(r["content"], str):
            continue
        st = item_status(s, r["id"])
        task = r.get("skip_if") == "done"
        title = r["content"].strip().splitlines()[0]
        base = {"id": r["id"], "title": title, "task": task, "done": st.get("done"), "level": r.get("level", "normal")}
        if is_rep(r):  # 重複任務：最近一次過了沒處理＝逾期；下一次（7 天內，含已先完成）＝routine
            base["task"] = True
            last = last_slot(r, ref)
            if last and not occ_state(st, last.strftime(FMT)):
                items.append({**base, "kind": "overdue", "rep": True, "slot": last.strftime(FMT),
                              "time": last.strftime("%H:%M"), "due": last.date().isoformat()})
            nxt = next_slot(r, ref, days)
            if nxt:
                routine.append({"id": r["id"], "title": title, "slot": nxt.strftime(FMT), "date": nxt.date().isoformat(),
                                "time": nxt.strftime("%H:%M"), "done": occ_state(st, nxt.strftime(FMT)) == "done",
                                "level": base["level"]})
            due = None
        elif task and st.get("done"):
            continue  # 完成的不列
        else:
            slots = [t for t in _slots_on(r, today)
                     if active(r, st, datetime.combine(today, datetime.strptime(t, "%H:%M").time()).replace(tzinfo=TZ))]
            due = r.get("due")
            if slots or due == today.isoformat():
                items.append({**base, "kind": "today", "time": slots[0] if slots else None, "due": today.isoformat()})
            elif task and (not r["when"] or (due and due > today.isoformat())):
                # 手上的事：沒時間的，與到期日還沒到的；due 給今日報算倒數
                items.append({**base, "kind": "todo", "time": None, "due": due})
            elif task and next_time(r, st, datetime.combine(today, datetime.max.time()).replace(tzinfo=TZ)) is None:
                past = [parse_time(w) for w in r["when"] if not w.startswith("cron ")]
                last = due or (max(past).date().isoformat() if past else None)
                if last and last < today.isoformat():
                    items.append({**base, "kind": "overdue", "time": None, "due": last})
        for i in range(1, days + 1):
            d = today + timedelta(days=i)
            n = len([t for t in _slots_on(r, d)
                     if active(r, st, datetime.combine(d, datetime.strptime(t, "%H:%M").time()).replace(tzinfo=TZ))])
            if n or due == d.isoformat():
                counts[d.isoformat()] = counts.get(d.isoformat(), 0) + 1
                first = _slots_on(r, d)
                upcoming.append({"id": r["id"], "title": title, "date": d.isoformat(), "time": first[0] if first else None,
                                 "task": task, "level": base["level"]})
    upcoming.sort(key=lambda x: (x["date"], x["time"] or ""))
    routine.sort(key=lambda x: x["slot"])
    return {"today": today.isoformat(), "items": items, "counts": counts, "upcoming": upcoming, "routine": routine}


def write_page() -> None:
    html = PAGE_SRC.read_text(encoding="utf-8")
    PAGE_OUT.parent.mkdir(parents=True, exist_ok=True)
    tmp = PAGE_OUT.with_suffix(".tmp")
    tmp.write_text(html, encoding="utf-8")
    tmp.replace(PAGE_OUT)


# ---- CLI ----

def cmd_list() -> None:
    snap = snapshot()
    if not snap["items"]:
        out("（沒有提醒）")
    for r in snap["items"]:
        out(f"{r['id']}")
        out(f"  when    {', '.join(r['when'])}")
        if r.get("until"):
            out(f"  until   {r['until']}")
        if r.get("skip_if"):
            out(f"  skip_if {r['skip_if']}")
        out(f"  level   {r.get('level', 'normal')}")
        out(f"  content {r['content'] if r['content'] is not None else 'run: ' + r['run']}")
        state = f"已完成 {r['done']}" if r["done"] else "未完成" if r.get("skip_if") == "done" else ""
        if r.get("due"):
            out(f"  due     {r['due']}")
        nxt = r["next"] or ("（待辦，不推播）" if not r["when"] else "沒有了")
        out(f"  狀態    {state}{'，' if state else ''}已發 {len(r['sent'])} 次，下一次 {nxt}")


def cmd_add(args: list) -> None:
    if not args or args[0].startswith("--"):
        sys.exit("用法：remind.py add <id> --at …|--cron … (--text …|--run …)")
    r = {"id": args[0], "when": []}
    replace = False
    i = 1
    while i < len(args):
        a = args[i]
        val = args[i + 1] if i + 1 < len(args) else None
        if a == "--at":
            r["when"].append(val); i += 2
        elif a == "--cron":
            r["when"].append("cron " + val); i += 2
        elif a == "--until":
            r["until"] = val; i += 2
        elif a == "--skip-if-done":
            r["skip_if"] = "done"; i += 1
        elif a == "--level":
            r["level"] = val; i += 2
        elif a == "--text":
            r["content"] = val; i += 2
        elif a == "--run":
            r["content"] = {"run": val}; i += 2
        elif a == "--replace":
            replace = True; i += 1
        elif a == "--each":
            r["skip_if"] = OCC; i += 1
        elif a == "--todo":
            r["skip_if"] = "done"; i += 1
        elif a == "--due":
            r["due"] = val; r["skip_if"] = "done"; i += 2
        else:
            sys.exit(f"不認得的參數：{a}")
    if r.get("due") and not r["when"]:
        r["when"] = [f"{r['due']} {DUE_AT}"]
    if is_rep(r):
        r.setdefault("since", datetime.now(TZ).strftime(FMT))
    try:
        add_item(r, replace)
    except ValueError as e:
        sys.exit(f"格式不對：{e}")
    out(f"已加入 {r['id']}")


def main() -> None:
    a = sys.argv[1:]
    cmd = a[0] if a else "list"
    try:
        if cmd == "list":
            cmd_list()
        elif cmd == "add":
            cmd_add(a[1:])
        elif cmd in ("done", "undone") and len(a) in (2, 3):
            set_done(a[1], cmd == "done", slot=a[2] if len(a) == 3 else None)
            out(f"{a[1]}{' ' + a[2] if len(a) == 3 else ''}：{'已完成' if cmd == 'done' else '改回未完成'}")
        elif cmd == "missed" and len(a) in (2, 3):
            key = set_occ(a[1], a[2] if len(a) == 3 else None, "missed")
            out(f"{a[1]} {key}：這次沒做")
        elif cmd == "reschedule" and len(a) == 3:
            reschedule(a[1], a[2])
            out(f"{a[1]}：改到 {a[2]}")
        elif cmd == "rm" and len(a) == 2:
            remove(a[1])
            out(f"已刪除 {a[1]}")
        elif cmd == "send" and len(a) == 2:
            r = next((x for x in load_list() if x["id"] == a[1]), None)
            if not r:
                sys.exit(f"沒有這則提醒：{a[1]}")
            fire(r, None, datetime.now(TZ))
            out(f"已發送 {a[1]}")
        elif cmd == "run":
            tick()
        elif cmd == "morning":
            morning()
        elif cmd == "agenda" and len(a) <= 2:
            from datetime import date as _d
            out(json.dumps(agenda(_d.fromisoformat(a[1]) if len(a) == 2 else None), ensure_ascii=False, indent=1))
        elif cmd == "ensure-todo" and len(a) == 3:
            out(ensure_todo(a[1], a[2]))
        elif cmd == "page":
            write_page()
            out(f"已寫 {PAGE_OUT}")
        else:
            out(__doc__)
            sys.exit(2)
    except ValueError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
