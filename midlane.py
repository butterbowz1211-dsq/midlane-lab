# -*- coding: utf-8 -*-
"""Dota 2 中路前 N 分钟对线分析（战斗日志）

用法:
    python midlane.py 1234567890
    python midlane.py 1234567890 --minutes 6 --fast
    python midlane.py 1234567890 --mid npc_dota_hero_invoker,npc_dota_hero_qop

输出: Markdown 报告(打印到终端并写入 reports/), 可选 JSON。
数据: OpenDota 比赛元数据 + 录像 .dem 的战斗日志(gem 解析)。
"""
from __future__ import annotations

import argparse
import bz2
import gzip
import json
import os
import re
import shutil
import sys
import time
import urllib.request
import uuid
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))


def _data_root() -> str:
    r"""数据目录：环境变量 > 打包后 %LOCALAPPDATA%\DotaMidlane > 源码目录。"""
    env = os.environ.get("MIDLANE_DATA")
    if env:
        return os.path.abspath(os.path.expandvars(os.path.expanduser(env)))
    if getattr(sys, "frozen", False):
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, "DotaMidlane")
    return HERE


ROOT = _data_root()
CACHE = os.path.join(ROOT, "cache")
REPLAY = os.path.join(ROOT, "replay")
REPORTS = os.path.join(ROOT, "reports")
for d in (CACHE, REPLAY, REPORTS):
    os.makedirs(d, exist_ok=True)

API = "https://api.opendota.com/api"
UA = {"User-Agent": "midlane-report/0.2 (dota2 replay combat log)"}

REGEN = {
    "item_clarity": {"cn": "清晰"},
    "item_flask": {"cn": "治疗药膏"},
    "item_tango": {"cn": "吃树"},
    "item_tango_single": {"cn": "吃树(单)"},
    "item_bottle": {"cn": "魔瓶"},
}
MODIFIERS = {
    'modifier_clarity_potion': 'item_clarity',
    'modifier_flask_healing': 'item_flask',
    'modifier_tango_heal': 'item_tango',
    'modifier_bottle_regeneration': 'item_bottle',
}
EVENT_SCHEMA = 2


def atomic_write(path: str, text: str) -> None:
    tmp = path + '.' + uuid.uuid4().hex + '.part'
    try:
        with open(tmp, 'w', encoding='utf-8') as f:
            f.write(text)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def read_json(path: str):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def http_json(url: str, timeout: int = 40, tries: int = 4):
    last = None
    for i in range(tries):
        req = urllib.request.Request(url, headers=UA)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:  # noqa: BLE001  网络抖动/SSL EOF 时重试
            last = e
            time.sleep(1.0 + i)
    raise last


def cached_json(name: str, url: str):
    path = os.path.join(CACHE, name)
    cached = read_json(path)
    if isinstance(cached, dict):
        return cached
    data = http_json(url)
    if not isinstance(data, dict) or data.get('error'):
        raise RuntimeError(f'数据接口返回无效内容: {url}')
    atomic_write(path, json.dumps(data, ensure_ascii=False))
    return data


def heroes_table():
    data = cached_json("heroes.json", f"{API}/constants/heroes")
    out = {}
    for hid, h in data.items():
        out[int(hid)] = {"npc": h["name"], "cn": h.get("localized_name", h["name"])}
    return out


def match_data(mid: int, refresh: bool = False):
    path = os.path.join(CACHE, f"match_{mid}.json")
    cached = read_json(path)
    if not refresh and isinstance(cached, dict) and cached.get('players'):
        return cached
    data = http_json(f"{API}/matches/{mid}")
    if not isinstance(data, dict) or not data.get('players'):
        raise RuntimeError('未找到比赛数据，请检查比赛编号或稍后重试。')
    atomic_write(path, json.dumps(data, ensure_ascii=False))
    return data


def download(url: str, dest: str):
    tmp = dest + ".part"
    req = urllib.request.Request(url, headers=UA)
    try:
        with urllib.request.urlopen(req, timeout=120) as r, open(tmp, "wb") as f:
            shutil.copyfileobj(r, f, 1 << 20)
            expected = r.headers.get('Content-Length')
            if expected is not None and f.tell() != int(expected):
                raise RuntimeError('录像下载不完整，请重试。')
        os.replace(tmp, dest)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def valid_dem(path: str) -> bool:
    try:
        with open(path, 'rb') as f:
            return f.read(8) == b'PBDEMS2\0' and os.path.getsize(path) > 16
    except OSError:
        return False


def ensure_dem(mid: int, replay_url: str | None) -> str:
    dem = os.path.join(REPLAY, f"{mid}.dem")
    if valid_dem(dem):
        return dem
    bz = os.path.join(REPLAY, f"{mid}.dem.bz2")
    if not os.path.exists(bz):
        if not replay_url:
            raise RuntimeError('没有本地录像，也没有可用的 replay_url；录像可能已过期或尚未入库。')
        urls = [replay_url]
        m = re.match(r"http://replay\d+\.valve\.net/(.+)", replay_url)
        if m:
            urls.append("http://replay415.dota2.com.cn/" + m.group(1))
        last = None
        for u in urls:
            try:
                print(f"[下载] {u}", file=sys.stderr)
                download(u, bz)
                last = None
                break
            except Exception as e:  # noqa: BLE001
                last = e
                print(f"  下载失败: {e}", file=sys.stderr)
        if last is not None:
            raise RuntimeError(f"录像下载失败: {last}") from last
    print(f"[解压] {os.path.getsize(bz)/1e6:.1f} MB", file=sys.stderr)
    tmp = dem + '.part'
    try:
        with open(bz, 'rb') as fi, open(tmp, 'wb') as fo:
            magic = fi.read(4)
            fi.seek(0)
            if magic.startswith(b'BZh'):
                with bz2.BZ2File(fi) as stream:
                    shutil.copyfileobj(stream, fo)
            elif magic.startswith(b'\x1f\x8b'):
                with gzip.GzipFile(fileobj=fi) as stream:
                    shutil.copyfileobj(stream, fo)
            elif magic == b'\x28\xb5\x2f\xfd':
                import zstandard as zstd
                decoder = zstd.ZstdDecompressor().decompressobj()
                while chunk := fi.read(1 << 20):
                    fo.write(decoder.decompress(chunk))
                if not decoder.eof:
                    raise ValueError('zstd 数据被截断')
            else:
                raise ValueError('不是支持的录像压缩格式')
        if not valid_dem(tmp):
            raise ValueError('录像头无效')
        os.replace(tmp, dem)
    except OSError:
        raise  # 权限/磁盘错误不能被误判为压缩包损坏。
    except Exception as exc:
        # 已确认损坏的压缩缓存不能继续复用，下次允许重新下载。
        os.remove(bz)
        raise RuntimeError(f'录像解压失败，请重试下载: {exc}') from exc
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return dem


class _StopParse(Exception):
    pass


def _pack(e) -> dict:
    return {
        "t": e.game_time_s,
        "type": str(e.log_type),
        "a": e.attacker_name,
        "src": e.damage_source_name,
        "tg": e.target_name,
        "inf": e.inflictor_name,
        "v": e.value,
        "ah": bool(e.attacker_is_hero),
        "th": bool(e.target_is_hero),
        "ai": bool(e.attacker_is_illusion),
        "ti": bool(e.target_is_illusion),
        "dt": e.damage_type,
        "wr": bool(getattr(e, "will_reincarnate", False)),
        "ts": getattr(e, 'timestamp_s', None),
        "duration": getattr(e, 'modifier_duration_s', None),
        "elapsed": getattr(e, 'modifier_elapsed_duration_s', None),
    }


def cached_events(mid: int, tmax: int, fast: bool):
    data = read_json(os.path.join(CACHE, f'events_{mid}.json'))
    if not isinstance(data, dict) or data.get('schema') != EVENT_SCHEMA or not isinstance(data.get('events'), list):
        return None
    if data.get('complete') or (fast and data.get('parsed_until', -1) >= tmax + 60):
        return data
    return None


def build_events(mid: int, dem: str, tmax: int, fast: bool, reparse: bool = False) -> dict:
    """解析战斗日志并缓存为 JSON。fast=True 时到 tmax+60s 提前停止。"""
    cache = os.path.join(CACHE, f"events_{mid}.json")
    previous = None if reparse else cached_events(mid, tmax, fast)
    if previous is not None:
        return previous
    import gem
    from gem.parser import ReplayParser

    events: list[dict] = []
    t0 = time.time()
    complete = True
    if fast:
        parser = ReplayParser(dem)
        limit = tmax + 60

        def cb(e):
            gt = e.game_time_s
            if gt is None or gt < 0:
                return
            if gt > limit:
                raise _StopParse
            events.append(_pack(e))

        parser.on_combat_log_entry(cb)
        print(f"[解析] {dem} (快速模式: 到 {limit}s 停止)", file=sys.stderr)
        try:
            parser.parse()
        except _StopParse:
            complete = False
    else:
        print(f"[解析] {dem} (完整)", file=sys.stderr)
        m = gem.parse(dem)
        for e in m.combat_log:
            if e.game_time_s is None or e.game_time_s < 0:
                continue
            events.append(_pack(e))
    print(f"[解析] {len(events)} 条事件, {time.time()-t0:.1f}s", file=sys.stderr)
    if not events:
        raise RuntimeError('录像未解析出战斗日志，可能损坏或不兼容。')
    data = {"schema": EVENT_SCHEMA, "match_id": mid, "events": events,
            "complete": complete, "parsed_until": None if complete else tmax + 60}
    atomic_write(cache, json.dumps(data, ensure_ascii=False))
    return data


def unit_kind(name: str) -> str:
    n = (name or "").lower()
    if n.startswith("npc_dota_creep_badguys") or n.startswith("npc_dota_creep_goodguys"):
        return "线上小兵"
    if "npc_dota_neutral" in n:
        return "野怪"
    if "tower" in n:
        return "防御塔"
    if "npc_dota_hero" in n:
        return "英雄"
    if "npc_dota_ward" in n:
        return "守卫"
    return "其他"


def is_hero_unit(name: str) -> bool:
    return (name or "").startswith("npc_dota_hero")


def fmt_t(sec: float) -> str:
    sec = int(round(sec))
    return f"{sec//60}:{sec%60:02d}"


def detect_mids(match: dict, heroes: dict, override: str | None):
    players = match.get("players") or []
    if override:
        want = [w.strip().lower() for w in override.split(",")]
        chosen = []
        for w in want:
            hit = None
            for p in players:
                h = heroes.get(p["hero_id"], {})
                if w in (h.get("npc", "").lower(), h.get("cn", "").lower(),
                         h.get("npc", "").replace("npc_dota_hero_", "").lower()):
                    hit = p
                    break
            if not hit:
                raise ValueError(f"找不到指定的中单英雄: {w}")
            chosen.append(hit)
        if len(chosen) != 2:
            raise ValueError("需要两名中单英雄, 逗号分隔")
        if (chosen[0]['player_slot'] < 128) == (chosen[1]['player_slot'] < 128):
            raise ValueError('请选择天辉和夜魇各一名中单。')
        return sorted(chosen, key=lambda p: p['player_slot'])
    mids = [p for p in players if p.get("lane_role") == 2]
    rad = [p for p in mids if p["player_slot"] < 128]
    dire = [p for p in mids if p["player_slot"] >= 128]
    if not rad or not dire:
        raise ValueError("OpenDota 没给出双方中单（未解析或换线），请在高级选项选择两名中单后重试。命令行可用 --mid。")
    def tiebreak(p):
        g = p.get("gold_t") or []
        return g[10] if len(g) > 10 else 0
    rad.sort(key=tiebreak, reverse=True)
    dire.sort(key=tiebreak, reverse=True)
    return [rad[0], dire[0]]


def analyze(match: dict, heroes: dict, mids: list, data: dict, minutes: int):
    T = minutes * 60
    observed = sorted((e for e in data['events'] if e.get('t') is not None and e['t'] >= 0), key=lambda e: e['t'])
    ev = [e for e in observed if e['t'] < T and not e.get('ti')]
    mids_info = []
    for p in mids:
        h = heroes[p["hero_id"]]
        mids_info.append({
            "npc": h["npc"], "name": h["cn"], "slot": p["player_slot"],
            "team": "天辉" if p["player_slot"] < 128 else "夜魇",
        })
    npc2name = {m["npc"]: m["name"] for m in mids_info}
    mid_npcs = set(npc2name)

    def hero_label(n: str) -> str:
        if not n:
            return "?"
        return npc2name.get(n) or re.sub(r"^npc_dota_hero_", "", n)

    # ---- 双方中单互打 ----
    aa = defaultdict(lambda: {"hits": 0, "dmg": 0, "vals": [], "first": None, "last": None})
    skill = defaultdict(lambda: {"hits": 0, "dmg": 0})
    for e in ev:
        if e["type"] != "DAMAGE" or e.get('ai'):
            continue
        a, tg = e["a"], e["tg"]
        if a not in mid_npcs or tg not in mid_npcs or a == tg:
            continue
        inf = (e["inf"] or "").lower()
        key = (a, tg)
        if (not inf or inf == "dota_unknown") and e["dt"] == "physical" and not e["ai"]:
            d = aa[key]
            d["hits"] += 1
            d["dmg"] += e["v"]
            d["vals"].append(e["v"])
            d["first"] = e["t"] if d["first"] is None else d["first"]
            d["last"] = e["t"]
        else:
            k = (a, tg, e["inf"] or "(无)")
            skill[k]["hits"] += 1
            skill[k]["dmg"] += e["v"]

    # ---- 中单挨的非英雄伤害 ----
    creep = defaultdict(lambda: {"hits": 0, "dmg": 0, "kinds": Counter(), "src": Counter(), "first": None})
    for e in ev:
        if e["type"] != "DAMAGE" or e["tg"] not in mid_npcs or e["ah"]:
            continue
        k = e["tg"]
        kind = unit_kind(e["a"])
        d = creep[k]
        d["hits"] += 1
        d["dmg"] += e["v"]
        d["kinds"][kind] += 1
        d["src"][re.sub(r"^npc_dota_", "", e["a"] or "?")] += 1
        d["first"] = e["t"] if d["first"] is None else d["first"]

    # ---- 恢复道具：用实际 buff 的目标、时长和移除事件，不猜固定版本规则 ----
    dmg_to = defaultdict(list)
    for e in observed:
        if e["type"] == "DAMAGE" and e["tg"] in mid_npcs and e["a"] != e["tg"] and e['v'] > 0 and not e.get('ti'):
            dmg_to[e["tg"]].append(e)
    regen = []
    for index, e in enumerate(observed):
        if e['t'] >= T or e['type'] != 'MODIFIER_ADD' or e['tg'] not in mid_npcs or e.get('ti'):
            continue
        item = MODIFIERS.get(e['inf'])
        if not item:
            continue
        duration = e.get('duration')
        duration = duration if isinstance(duration, (int, float)) and duration > 0 else None
        removal = None
        for later in observed[index + 1:]:
            if later['tg'] == e['tg'] and later['inf'] == e['inf']:
                if later['type'] == 'MODIFIER_ADD':
                    break  # 刷新 buff：不能把下一次移除归给这一次。
                if later['type'] == 'MODIFIER_REMOVE':
                    removal = later
                    break
        elapsed = None
        if removal:
            elapsed = removal.get('elapsed')
            if elapsed is None:
                if e.get('ts') is not None and removal.get('ts') is not None:
                    elapsed = removal['ts'] - e['ts']
                else:
                    elapsed = removal['t'] - e['t']
        status = 'unknown'
        hit = None
        if item == 'item_tango':
            status = 'not_interruptible'
        elif duration is not None and elapsed is not None:
            if elapsed >= duration - 0.1:
                status = 'complete'
            else:
                status = 'ended_early'
                candidates = [d for d in dmg_to[e['tg']] if e['t'] <= d['t'] and abs(d['t'] - removal['t']) <= 1]
                if candidates:
                    hit = min(candidates, key=lambda d: abs(d['t'] - removal['t']))
                    status = 'interrupted'  # 提前消失且附近有伤害，是推断而非引擎因果标志。
        regen.append({
            "t": e["t"], "hero": npc2name[e["tg"]], "item": item,
            "status": status, "boundary": False,
            "cn": REGEN[item]["cn"], "window": duration,
            "interrupted": status == 'interrupted',
            "delay": None if hit is None else hit["t"] - e["t"],
            "by": None if hit is None else (
                npc2name.get(hit["a"]) or (hero_label(hit["a"]) if is_hero_unit(hit["a"]) else unit_kind(hit["a"]))
            ),
            "by_name": None if hit is None else hit["a"],
            "dmg": None if hit is None else hit["v"],
        })

    # ---- 每分钟平A ----
    per_min = {m["name"]: [0] * minutes for m in mids_info}
    for e in ev:
        if e["type"] != "DAMAGE":
            continue
        if e["a"] in mid_npcs and e["tg"] in mid_npcs and e["a"] != e["tg"]:
            inf = (e["inf"] or "").lower()
            if (not inf or inf == "dota_unknown") and e["dt"] == "physical" and not e["ai"]:
                per_min[npc2name[e["a"]]][int(e["t"] // 60)] += 1

    # ---- 被其他英雄（游走/支援）打 ----
    gank = defaultdict(lambda: {"hits": 0, "dmg": 0, "by": Counter()})
    for e in ev:
        if e["type"] != "DAMAGE" or e["tg"] not in mid_npcs:
            continue
        if not e["ah"] or e["a"] in mid_npcs or e["a"] == e["tg"]:
            continue
        d = gank[e["tg"]]
        d["hits"] += 1
        d["dmg"] += e["v"]
        d["by"][hero_label(e["a"])] += 1

    # ---- 击杀/死亡（只算英雄；战斗日志里 DEATH: attacker=击杀者, target=被杀者）----
    kills = []
    for e in ev:
        if e["type"] != "DEATH" or e.get("wr") or e.get('ti'):
            continue
        victim = e["tg"]
        killer = e["a"] or e["src"]
        if not is_hero_unit(victim):
            continue
        if victim not in mid_npcs and killer not in mid_npcs:
            continue
        kills.append({
            "t": e["t"],
            "victim": hero_label(victim),
            "killer": hero_label(killer) if is_hero_unit(killer) else (unit_kind(killer) if killer else "?"),
            "victim_is_mid": victim in mid_npcs,
            "killer_is_mid": killer in mid_npcs,
        })

    return {
        "tmax": T, "mids": mids_info, "aa": aa, "skill": skill,
        "creep": creep, "gank": gank, "regen": regen, "per_min": per_min,
        "kills": kills, "npc2name": npc2name,
    }


def render(mid: int, match: dict, res: dict, minutes: int) -> str:
    L = []
    A = L.append
    mids = res["mids"]
    nm = {m["slot"]: m for m in mids}
    A(f"# {mid} — 中路前 {minutes} 分钟对线报告")
    A("")
    dur = match.get("duration")
    A(f"- 比赛时长: {fmt_t(dur) if dur else '?'} | 胜方: {'天辉' if match.get('radiant_win') else '夜魇'}")
    for m in mids:
        A(f"- {m['team']}中单: **{m['name']}** (slot {m['slot']})")
    A("")
    A(f"统计窗口: 0:00 – {minutes}:00（{minutes*60} 秒）")
    A("")
    A("口径: 平A = 战斗日志里无技能/物品来源的物理伤害（即右键命中）；伤害已过护甲/魔抗；未命中/闪避/被挡不产生日志。")
    A("")
    aa0 = res["aa"]
    parts = []
    for a in mids:
        for b in mids:
            if a["npc"] == b["npc"]:
                continue
            d = aa0.get((a["npc"], b["npc"]))
            if d and d["hits"]:
                parts.append(f"{a['name']} 打 {b['name']} {d['hits']} 下 / {d['dmg']} 伤害")
    if parts:
        A("**一句话结论**: " + "；".join(parts) + "。")
        A("")

    A("## 1. 双方中单互拼（平A）")
    A("")
    A("| 方向 | 命中次数 | 总伤害 | 平均 | 最大单次 | 首次 | 末次 |")
    A("|---|---:|---:|---:|---:|---|---|")
    aa = res["aa"]
    for a in mids:
        for b in mids:
            if a["npc"] == b["npc"]:
                continue
            d = aa.get((a["npc"], b["npc"]))
            if not d or not d["hits"]:
                A(f"| {a['name']} → {b['name']} | 0 | 0 | - | - | - | - |")
            else:
                A(f"| {a['name']} → {b['name']} | {d['hits']} | {d['dmg']} | {d['dmg']/d['hits']:.0f} | {max(d['vals'])} | {fmt_t(d['first'])} | {fmt_t(d['last'])} |")
    A("")

    A("## 2. 每分钟平A命中次数")
    A("")
    A("| 英雄 | " + " | ".join(f"{i}-{i+1}min" for i in range(minutes)) + " |")
    A("|---|" + "---:|" * minutes)
    for m in mids:
        A(f"| {m['name']} | " + " | ".join(str(x) for x in res["per_min"][m["name"]]) + " |")
    A("")

    if res["skill"]:
        A("## 3. 技能/法球伤害（两名中单之间）")
        A("")
        A("| 施法者 → 目标 | 来源 | 命中 | 伤害 |")
        A("|---|---|---:|---:|")
        for (a, tg, inf), d in sorted(res["skill"].items(), key=lambda kv: -kv[1]["dmg"]):
            A(f"| {res['npc2name'][a]} → {res['npc2name'][tg]} | {inf} | {d['hits']} | {d['dmg']} |")
        A("")

    A("## 4. 被小兵/野怪/塔打到")
    A("")
    A("| 英雄 | 次数 | 总伤害 | 来源细分 | 首次挨打 |")
    A("|---|---:|---:|---|---|")
    for m in mids:
        d = res["creep"].get(m["npc"])
        if not d:
            A(f"| {m['name']} | 0 | 0 | - | - |")
            continue
        kinds = ", ".join(f"{k} {v}" for k, v in d["kinds"].most_common())
        A(f"| {m['name']} | {d['hits']} | {d['dmg']} | {kinds} | {fmt_t(d['first'])} |")
    A("")

    A("## 5. 被其他英雄（游走/支援）打到")
    A("")
    any_gank = False
    rows = []
    for m in mids:
        d = res["gank"].get(m["npc"])
        if d and d["hits"]:
            any_gank = True
            by = ", ".join(f"{k} {v}" for k, v in d["by"].most_common())
            rows.append(f"| {m['name']} | {d['hits']} | {d['dmg']} | {by} |")
        else:
            rows.append(f"| {m['name']} | 0 | 0 | - |")
    if any_gank:
        A("| 英雄 | 命中次数 | 总伤害 | 来源 |")
        A("|---|---:|---:|---|")
        A("\n".join(rows))
    else:
        A("（前 %d 分钟没有其他英雄对中单造成伤害，纯 1v1）" % minutes)
    A("")

    A("## 6. 恢复道具与是否被打断")
    A("")
    if not res["regen"]:
        A("（前 %d 分钟双方中单没有使用可统计的恢复道具）" % minutes)
    else:
        A("| 时间 | 英雄 | 道具 | 结果 | 打断延迟 | 打断来源 | 那一击伤害 |")
        A("|---|---|---|---|---:|---|---:|")
        for r in res["regen"]:
            if r["interrupted"]:
                A(f"| {fmt_t(r['t'])} | {r['hero']} | {r['cn']} | 疑似伤害打断 | {r['delay']:.0f}s | {r['by']} | {r['dmg']} |")
            else:
                note = {'complete': '✅ 持续时间完整', 'not_interruptible': '吃树（不因伤害中断）',
                        'ended_early': '提前结束（原因未确认）', 'unknown': '证据不足，无法确认'}.get(r.get('status'), '未知')
                A(f"| {fmt_t(r['t'])} | {r['hero']} | {r['cn']} | {note} | - | - | - |")
        A("")
        for m in mids:
            uses = [r for r in res["regen"] if r["hero"] == m["name"]]
            if uses:
                bad = sum(1 for r in uses if r["interrupted"])
                A("")
                A(f"- {m['name']}: 使用 {len(uses)} 次，被打断 {bad} 次")
    A("")

    if res["kills"]:
        A("## 7. 前 %d 分钟内与中单相关的英雄击杀" % minutes)
        A("")
        for k in res["kills"]:
            tag = []
            if k["victim_is_mid"]:
                tag.append("中单阵亡")
            if k["killer_is_mid"]:
                tag.append("中单击杀")
            A(f"- {fmt_t(k['t'])} {k['killer']} 击杀 {k['victim']}（{'/'.join(tag)}）")
        A("")

    A("---")
    A("数据源: .dem 战斗日志 (gem) + OpenDota。平A 只统计命中，未命中/闪避不记录；"
      "恢复时长和目标取自录像 buff；提前移除且附近有伤害标为疑似伤害打断，不能排除驱散等原因；缺少证据不判完整。")
    return "\n".join(L)


def build_payload(match, res, mid, minutes):
    """报告 JSON（前端与离线复用同一个结构）。"""
    aa = {}
    for (a, b), d in res["aa"].items():
        aa[f"{res['npc2name'].get(a, a)}->{res['npc2name'].get(b, b)}"] = {
            "hits": d["hits"], "damage": d["dmg"],
            "avg": round(d["dmg"] / d["hits"], 1) if d["hits"] else 0,
            "max": max(d["vals"]) if d["vals"] else 0,
            "first": d["first"], "last": d["last"],
        }
    return {
        "match_id": mid, "minutes": minutes, "duration": match.get("duration"),
        "start_time": match.get("start_time"),
        "radiant_win": match.get("radiant_win"),
        "mids": [{"team": m["team"], "hero": m["name"], "npc": m["npc"], "slot": m["slot"]} for m in res["mids"]],
        "right_click": aa,
        "per_minute_hits": res["per_min"],
        "skills": {f"{res['npc2name'].get(a, a)}->{res['npc2name'].get(b, b)}:{inf}": v
                   for (a, b, inf), v in res["skill"].items()},
        "damage_from_units": {res["npc2name"].get(k, k): {"hits": v["hits"], "damage": v["dmg"], "kinds": dict(v["kinds"])}
                             for k, v in res["creep"].items()},
        "damage_from_other_heroes": {res["npc2name"].get(k, k): {"hits": v["hits"], "damage": v["dmg"], "by": dict(v["by"])}
                                    for k, v in res["gank"].items()},
        "regen": res["regen"],
        "hero_kills": res["kills"],
    }


def run(mid: int, minutes: int = 6, fast: bool = False, override: str | None = None,
        reparse: bool = False) -> dict:
    """跑完一次完整分析并落盘，返回 {match, res, md, md_path, json_path, payload}。

    进度信息走 stderr（CLI 直接看；GUI 用 redirect_stderr 捕获）。
    """
    if type(mid) is not int or not 100000 <= mid < 10**12:
        raise ValueError('比赛编号必须是 6–12 位整数。')
    if type(minutes) is not int or not 1 <= minutes <= 30:
        raise ValueError('统计窗口必须为 1–30 分钟。')
    heroes = heroes_table()
    match = match_data(mid)
    if not override and len({p['player_slot'] < 128 for p in match['players'] if p.get('lane_role') == 2}) < 2:
        match = match_data(mid, refresh=True)
    mids = detect_mids(match, heroes, override)
    data = None if reparse else cached_events(mid, minutes * 60, fast)
    if data is None:
        dem = ensure_dem(mid, match.get('replay_url'))
        data = build_events(mid, dem, minutes * 60, fast, reparse)
    res = analyze(match, heroes, mids, data, minutes)
    md = render(mid, match, res, minutes)
    md_path = os.path.join(REPORTS, f"mid_{mid}.md")
    atomic_write(md_path, md)
    payload = build_payload(match, res, mid, minutes)
    json_path = os.path.join(REPORTS, f"mid_{mid}.json")
    atomic_write(json_path, json.dumps(payload, ensure_ascii=False, indent=2))
    return {"match": match, "res": res, "md": md, "md_path": md_path,
            "json_path": json_path, "payload": payload}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("match_id", type=int)
    ap.add_argument("--minutes", type=int, default=6)
    ap.add_argument("--mid", default=None, help="手动指定两名中单, 逗号分隔")
    ap.add_argument("--fast", action="store_true", help="解析到 N 分钟后提前停止")
    ap.add_argument("--reparse", action="store_true")
    ap.add_argument("--json", action="store_true", help="（兼容旧参数，JSON 现在总是输出）")
    args = ap.parse_args()

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

    r = run(args.match_id, args.minutes, args.fast, args.mid, args.reparse)
    print(r["md"])
    print(f"\n[已保存] {r['md_path']}", file=sys.stderr)
    print(f"[已保存] {r['json_path']}", file=sys.stderr)


if __name__ == "__main__":
    main()
