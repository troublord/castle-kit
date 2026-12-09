"""提醒中心離線測試：狀態寫到暫存資料夾、發送改成記在清單，不真的推播。"""
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import remind as R

tmp = Path(tempfile.mkdtemp())
R.DIR, R.LIST, R.STATUS, R.LOCK, R.LOGF = tmp, tmp / "l.json", tmp / "s.json", tmp / ".lock", tmp / "log"
sent = []
R.deliver = lambda r, text: (sent.append((r["id"], text)), len(sent))[1]

R._write(R.LIST, [
    {"id": "weekend-article", "when": ["2026-11-21 09:00", "2026-11-22 12:00", "2026-11-22 20:00"],
     "skip_if": "done", "until": "2026-11-22 23:59", "content": "週末寫一篇文章", "level": "normal"},
    {"id": "m", "when": ["cron 40 6 * * 1-5", "cron 40 7 * * 6,0"], "content": "早", "level": "normal"},
    {"id": "late", "when": ["2026-11-23 10:00"], "until": "2026-11-23 09:00", "content": "過期", "level": "quiet"},
])
for r in R.load_list():
    R.validate(r)


def at(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=R.TZ)


def run(start, end):
    t = at(start)
    while t <= at(end):
        R.tick(t)
        t += timedelta(minutes=1)


def ids():
    return [i for i, _ in sent]


# 週五 06:39 → 週六 09:01：週五 06:40 的 m、週六 07:40 的 m、09:00 weekend-article 第 1 次
R._write(R.STATUS, {"items": {}, "last_tick": at("2026-11-20 06:38").isoformat()})
run("2026-11-20 06:39", "2026-11-20 06:41")
assert ids() == ["m"], ids()
R._write(R.STATUS, {**R.load_status(), "last_tick": at("2026-11-21 07:38").isoformat()})
run("2026-11-21 07:39", "2026-11-21 09:01")
assert ids() == ["m", "m", "weekend-article"], ids()
assert "第 1／3 次" in sent[-1][1] and "截止 11/22 23:59" in sent[-1][1], sent[-1][1]
print(sent[-1][1])

# 重跑同一分鐘不重發
R._write(R.STATUS, {**R.load_status(), "last_tick": at("2026-11-21 08:59").isoformat()})
R.tick(at("2026-11-21 09:00"))
assert ids().count("weekend-article") == 1

# 漏跑（中控停 30 分鐘）：12:30 那次 tick 補發 12:00，標「晚了」
R._write(R.STATUS, {**R.load_status(), "last_tick": at("2026-11-22 11:59").isoformat()})
R.tick(at("2026-11-22 12:30"))
assert ids()[-1] == "weekend-article" and "晚了 30 分鐘" in sent[-1][1], sent[-1][1]
assert "第 2／3 次" in sent[-1][1]

# 按完成 → 20:00 不發
R.mark_done("weekend-article", "測試")
R._write(R.STATUS, {**R.load_status(), "last_tick": at("2026-11-22 19:58").isoformat()})
run("2026-11-22 19:59", "2026-11-22 20:01")
assert ids().count("weekend-article") == 2, ids()
assert R.next_time(R.load_list()[0], R.item_status(R.load_status(), "weekend-article"), at("2026-11-22 13:00")) is None

# until 過了不發
R._write(R.STATUS, {**R.load_status(), "last_tick": at("2026-11-23 09:58").isoformat()})
run("2026-11-23 09:59", "2026-11-23 10:01")
assert "late" not in ids()

# 超過 60 分鐘的不補
before = len(sent)
R._write(R.STATUS, {**R.load_status(), "last_tick": at("2026-11-24 05:00").isoformat()})
R.tick(at("2026-11-24 07:45"))  # 06:40 已超過 60 分鐘
assert len(sent) == before, ids()[before:]

# cron 與下一次
c = R.cron_parse("*/15 9-10 * * 1-5")
assert R.cron_match(c, at("2026-11-23 09:45")) and not R.cron_match(c, at("2026-11-22 09:45"))
assert R.next_time(R.load_list()[1], {"done": None}, at("2026-11-21 08:00")) == at("2026-11-22 07:40")

# 格式錯誤會被擋
for bad in [{"id": "A", "when": ["2026-11-21 09:00"], "content": "x"},
            {"id": "a", "when": ["cron 1 2 3"], "content": "x"},
            {"id": "a", "when": ["2026-11-21 9點"], "content": "x"},
            {"id": "a", "when": ["2026-11-21 09:00"], "content": "x", "level": "loud"}]:
    try:
        R.validate(bad)
        raise SystemExit(f"should fail: {bad}")
    except ValueError:
        pass
# 待辦：沒時間的不推播；有日期的當天 09:00；agenda 給今日報
from datetime import date
assert R.validate({"id": "t", "when": [], "skip_if": "done", "content": "買遊戲"}) is None
for bad in [{"id": "t", "when": [], "content": "x"},                                   # 沒時間又不能完成
            {"id": "t", "when": ["2026-11-28 09:00"], "due": "2026-11-28", "content": "x"},  # 有日期但不能完成
            {"id": "t", "when": [], "skip_if": "done", "due": "11/28", "content": "x"}]:
    try:
        R.validate(bad)
        raise SystemExit(f"should fail: {bad}")
    except ValueError:
        pass
R._write(R.LIST, [
    {"id": "todo", "when": [], "skip_if": "done", "content": "買仁王3", "level": "normal"},
    {"id": "prep", "when": ["2026-11-28 09:00"], "due": "2026-11-28", "skip_if": "done", "content": "健檢行前準備" + chr(10) + "細節", "level": "normal"},
    {"id": "later", "when": ["2026-12-10 09:00"], "due": "2026-12-10", "skip_if": "done", "content": "交資料", "level": "normal"},
    {"id": "go", "when": ["2026-12-03 07:30"], "content": "出門", "level": "urgent"},
    {"id": "monthly", "when": ["cron 0 9 5 * *"], "content": "月初報", "level": "normal"},
    {"id": "m", "when": ["cron 40 6 * * 1-5"], "content": {"run": "echo hi"}, "level": "normal"},
])
R._write(R.STATUS, {"items": {}, "last_tick": at("2026-11-28 08:58").isoformat()})
before = len(sent)
run("2026-11-28 08:59", "2026-11-28 09:01")
assert ids()[before:] == ["prep"], ids()[before:]
a = R.agenda(date(2026, 11, 28))
kinds = {i["id"]: (i["kind"], i["time"], i["due"]) for i in a["items"]}
assert kinds == {"todo": ("todo", None, None), "prep": ("today", "09:00", "2026-11-28"), "later": ("todo", None, "2026-12-10")}, kinds
assert a["items"][1]["title"] == "健檢行前準備"
assert a["counts"] == {"2026-12-03": 1, "2026-12-05": 1}, a["counts"]  # 七天內：12/3 出門、12/5 月初報；morning 不算
b = R.agenda(date(2026, 11, 30))
assert {i["id"]: i["kind"] for i in b["items"]} == {"todo": "todo", "prep": "overdue", "later": "todo"}
assert b["counts"].get("2026-12-05") == 1                           # 每月 5 號
R.mark_done("prep", "測試")
assert [i["id"] for i in R.agenda(date(2026, 11, 30))["items"]] == ["todo", "later"]
assert R.agenda(date(2026, 12, 5))["items"][-1]["id"] == "monthly"

# 改日期：due、when 換成那天 09:00，until 拿掉，改回未完成；重複的不能改、今天以前不能改
R.add_item({"id": "gym", "when": ["2026-12-03 09:00"], "due": "2026-12-03", "until": "2026-12-03 18:00",
            "skip_if": "done", "content": "出門健身"})
R.mark_done("gym", "測試")
tomorrow = (datetime.now(R.TZ) + timedelta(days=1)).date().isoformat()
R.reschedule("gym", tomorrow)
g = next(x for x in R.load_list() if x["id"] == "gym")
assert g["due"] == tomorrow and g["when"] == [f"{tomorrow} 09:00"] and "until" not in g
assert R.item_status(R.load_status(), "gym")["done"] is None
for bad in (("monthly", tomorrow), ("gym", "2026-01-01"), ("gym", "明天"), ("nope", tomorrow)):
    try:
        R.reschedule(*bad); raise AssertionError(bad)
    except ValueError:
        pass

# 重複任務：每一次各自完成；提早完成那次不發；最近一次過了沒處理＝逾期；更早的不算；since 以前不算
R.add_item({"id": "bal", "when": ["cron 0 9 5 * *"], "skip_if": "occurrence", "since": "2026-11-20 00:00",
            "content": "月初報"})
sent.clear()
R._write(R.STATUS, {**R.load_status(), "last_tick": None})
R.set_occ("bal", "2026-12-05 09:00", "done", "測試")
run("2026-12-05 08:59", "2026-12-05 09:01")
assert "bal" not in ids()                                            # 先完成了，不發
st = R.item_status(R.load_status(), "bal")
assert R.next_time(R.load_list()[-1], st, at("2026-12-05 08:00")) != at("2026-12-05 09:00")  # cron 只往後找 8 天
ag = R.agenda(date(2026, 12, 3))
assert [x for x in ag["routine"] if x["id"] == "bal"][0]["done"] is True       # 接下來・重複：已先完成
assert not [x for x in ag["items"] if x["id"] == "bal"]               # 11/05 在 since 以前，不算逾期
ag = R.agenda(date(2027, 1, 6))
od = [x for x in ag["items"] if x["id"] == "bal"]
assert od and od[0]["slot"] == "2027-01-05 09:00" and od[0]["rep"]   # 1/5 沒做＝逾期
assert [x["id"] for x in ag["items"]].count("bal") == 1
ag = R.agenda(date(2027, 2, 6))
assert [x["slot"] for x in ag["items"] if x["id"] == "bal"] == ["2027-02-05 09:00"]  # 下一次到了，上一次不再掛
R.set_occ("bal", "2027-02-05 09:00", "missed", "測試")
assert not [x for x in R.agenda(date(2027, 2, 6))["items"] if x["id"] == "bal"]
R.set_occ("bal", "2027-02-05 09:00", None, "測試")
assert [x for x in R.agenda(date(2027, 2, 6))["items"] if x["id"] == "bal"]
R.set_done("bal", True, "測試", slot="2027-02-05 09:00")
assert not [x for x in R.agenda(date(2027, 2, 6))["items"] if x["id"] == "bal"]
for bad in (("bal", "2026-12-06 09:00", "done"), ("gym", "2026-12-05 09:00", "done")):
    try:
        R.set_occ(*bad); raise AssertionError(bad)
    except ValueError:
        pass
try:
    R.validate({"id": "x", "when": ["2026-12-05 09:00"], "skip_if": "occurrence", "content": "x"}); raise AssertionError("fixed")
except ValueError:
    pass

# ensure_todo：新增 → 未完成不動 → 完成後重開並換文字
assert R.ensure_todo("fail-x", "修 A") == "added"
assert R.ensure_todo("fail-x", "修 B") == "open"
assert next(x for x in R.load_list() if x["id"] == "fail-x")["content"] == "修 A"
R.set_done("fail-x", True)
assert R.ensure_todo("fail-x", "修 C") == "reopened"
assert not R.item_status(R.load_status(), "fail-x").get("done")
assert next(x for x in R.load_list() if x["id"] == "fail-x")["content"] == "修 C"
assert R.ensure_todo("fail-x", "修 D") == "open"

# 發送走 Bark：第一行當標題、等級照設定、點通知開管理頁；Bark 失敗就不算發過，下一分鐘重試
assert R.validate({"id": "u", "when": ["2026-11-21 09:00"], "content": "x", "level": "urgent"}) is None
import importlib
R2 = importlib.reload(R)
R2.DIR, R2.LIST, R2.STATUS, R2.LOCK, R2.LOGF = tmp / "b", tmp / "b/l.json", tmp / "b/s.json", tmp / "b/.lock", tmp / "log"
calls = []
R2.bark.push = lambda title, body, level="normal", url=None, group="castle": calls.append((title, body, level, url))
R2.deliver({"id": "u", "level": "urgent"}, "⏰ 打電話\n（第 1／2 次）")
assert calls == [("打電話", "（第 1／2 次）", "urgent", R2.PAGE_URL)]
assert R2.bark.STYLE["normal"]["sound"] == "silence" and "sound" not in R2.bark.STYLE["urgent"]
R2.DIR.mkdir()
R2._write(R2.LIST, [{"id": "b1", "when": ["2026-11-21 09:00"], "content": "x", "level": "normal"}])
def boom(*a, **k): raise RuntimeError("down")
R2.bark.push = boom
R2.tick(at("2026-11-21 09:00"))
assert "2026-11-21 09:00" not in R2.item_status(R2.load_status(), "b1")["sent"]  # 沒發出去就不算
assert "發送失敗" in (tmp / "log").read_text(encoding="utf-8")
calls.clear()
R2.bark.push = lambda title, body, level="normal", url=None, group="castle": calls.append(title)
R2.tick(at("2026-11-21 09:01"))  # 下一分鐘補發
assert calls == ["x"] and "2026-11-21 09:00" in R2.item_status(R2.load_status(), "b1")["sent"]
assert R2.item_status(R2.load_status(), "b1").get("failed") == []
R2.tick(at("2026-11-21 09:02"))  # 發過了不再發
assert calls == ["x"]
print("all ok", len(sent), "sends")
