#!/usr/bin/env python3
"""작업 현황 대시보드. http://localhost:8765  (3초 자동 갱신, 읽기 전용)
한 화면: 지금 하는 작업(Claude 세션) + 업로드 대기열(마크다운 표) + 달성률(goals). 화면은 /all 을 읽는다.
설정: config.json (없으면 config.example.json). 다른 설정 파일은 DASHBOARD_CONFIG, 다른 포트는 DASHBOARD_PORT 환경변수로 준다.
목표(goal)마다 <goals_dir>/<이름>.json 파일 하나. 파일을 고치거나 새로 만들면 페이지에 바로 반영된다(재시작 불필요).

항목(step) 종류:
  {"name":..., "weight":숫자, "type":"manual", "pct":0~100}
  {"name":..., "weight":숫자, "type":"file", "path":"경로"}                      # 있으면 100
  {"name":..., "weight":숫자, "type":"count", "dir":"경로", "pattern":"*.mp4", "target":30, "exclude":"\\.f\\d+\\."}
  {"name":..., "weight":숫자, "type":"size_gb", "dir":"경로", "target":50}
  {"name":..., "weight":숫자, "type":"command", "cmd":"0~100 숫자를 출력하는 쉘 명령"}   # 설정에 "allow_commands": true 가 있어야 실행
  {"name":..., "weight":숫자, "type":"checklist", "items":[{"text":"..","done":true}]}
목표 파일 최상위: title, subtitle(선택), steps[], stats[](선택: {"label","type":"size_gb|count|command|text", ...}),
                 log(선택: {"path":"경로","match":"정규식"} → 마지막으로 맞는 줄을 '현재 상황'으로 표시), running(선택: pgrep 패턴)
경로는 ~ 사용 가능. 상대경로는 이 파일이 있는 폴더 기준."""
import fnmatch, glob, hashlib, json, os, re, subprocess, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

HERE = os.path.dirname(os.path.abspath(__file__))
P = lambda s: os.path.join(HERE, os.path.expanduser(s))   # 상대경로는 이 폴더 기준

def load_config():
    """설정 파일을 읽는다. 경로 값의 ~ 를 풀고, 상대경로는 설정 파일이 있는 폴더 기준으로 바꾼다."""
    path = os.environ.get("DASHBOARD_CONFIG") or os.path.join(HERE, "config.json")
    if not os.environ.get("DASHBOARD_CONFIG") and not os.path.exists(path):
        path = os.path.join(HERE, "config.example.json")
    path = os.path.abspath(os.path.expanduser(path))
    with open(path, encoding="utf-8") as f:
        c = json.load(f)
    for k in ("queue_file", "video_dir", "goals_dir", "claude_app_sessions_dir", "claude_home"):
        c[k] = os.path.join(os.path.dirname(path), os.path.expanduser(c[k]))
    return c

CONFIG = load_config()
GOALS = CONFIG["goals_dir"]
ALLOW_COMMANDS = CONFIG.get("allow_commands") is True   # 목표 파일의 쉘 명령은 켰을 때만 실행한다

def files(d, pattern, exclude=None):
    out = []
    for root, _, fs in os.walk(P(d)):
        for f in fs:
            if fnmatch.fnmatch(f, pattern) and not (exclude and re.search(exclude, f)):
                out.append(os.path.join(root, f))
    return out

def size_gb(d):
    try:
        return int(subprocess.run(["du", "-sk", P(d)], capture_output=True, text=True).stdout.split()[0]) / 1048576
    except Exception:
        return 0.0

def cmd_num(cmd):
    if not ALLOW_COMMANDS:
        return None
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=5)
        return float(r.stdout.strip().split()[0])
    except Exception:
        return None

def step_pct(s):
    t = s.get("type", "manual")
    detail = ""
    if t == "manual":
        p = float(s.get("pct", 0))
    elif t == "file":
        p = 100.0 if os.path.exists(P(s["path"])) else 0.0
    elif t == "count":
        n = len(files(s["dir"], s.get("pattern", "*"), s.get("exclude")))
        p = 100.0 * n / max(1, s["target"]); detail = f'{n}/{s["target"]}'
    elif t == "size_gb":
        g = size_gb(s["dir"]); p = 100.0 * g / max(0.001, s["target"]); detail = f'{g:.2f}/{s["target"]} GB'
    elif t == "command":
        v = cmd_num(s["cmd"]); p = 0.0 if v is None else v
    elif t == "checklist":
        it = s.get("items", []); d = sum(1 for i in it if i.get("done"))
        p = 100.0 * d / max(1, len(it)); detail = f"{d}/{len(it)}"
    else:
        p = 0.0
    return max(0.0, min(100.0, p)), detail

def stat_val(s):
    t = s.get("type", "text")
    if t == "size_gb":
        v = f'{size_gb(s["dir"]):.2f} GB' + (f' / {s["limit"]} GB' if s.get("limit") else "")
        pct = 100 * size_gb(s["dir"]) / s["limit"] if s.get("limit") else None
        return v, pct
    if t == "count":
        return str(len(files(s["dir"], s.get("pattern", "*"), s.get("exclude")))), None
    if t == "command":
        if not ALLOW_COMMANDS:
            return "명령 실행 꺼짐", None
        try:
            return subprocess.run(s["cmd"], shell=True, capture_output=True, text=True, timeout=5).stdout.strip()[:80], None
        except Exception:
            return "?", None
    return str(s.get("value", "")), None

def goal_status(path):
    with open(path, encoding="utf-8") as f:
        g = json.load(f)
    steps, tw, acc = [], 0.0, 0.0
    for s in g.get("steps", []):
        w = float(s.get("weight", 1)); p, d = step_pct(s)
        off = " (명령 실행 꺼짐)" if s.get("type") == "command" and not ALLOW_COMMANDS else ""
        steps.append({"name": s["name"] + off, "weight": w, "pct": round(p, 1), "detail": d})
        tw += w; acc += w * p
    cur = ""
    lg = g.get("log")
    if lg:
        try:
            lines = open(P(lg["path"]), encoding="utf-8", errors="ignore").read().splitlines()
            hit = [l for l in lines if re.search(lg.get("match", "."), l)]
            cur = hit[-1][:140] if hit else ""
        except Exception:
            pass
    run = None
    if g.get("running"):
        run = subprocess.run(["pgrep", "-f", g["running"]], capture_output=True).returncode == 0
    stats = []
    for s in g.get("stats", []):
        v, pct = stat_val(s); stats.append({"label": s["label"], "value": v, "pct": pct})
    return {"id": os.path.basename(path)[:-5], "title": g.get("title", "목표"), "subtitle": g.get("subtitle", ""),
            "overall": round(acc / tw, 1) if tw else 0.0, "steps": steps, "stats": stats, "current": cur, "running": run}

def finished_long_ago(path, age=3600):
    try:
        return time.time() - os.path.getmtime(path) > age and goal_status(path)["overall"] >= 100
    except Exception:
        return False

def all_status(sel):
    ids = sorted(f for f in os.listdir(GOALS) if f.endswith(".json"))
    goals = [os.path.join(GOALS, f) for f in ids]
    # 100% 끝난 지 1시간 지난 목표는 목록에서 뺀다 (파일은 남음).
    goals = [p for p in goals if not finished_long_ago(p)]
    names = []
    for p in goals:
        try:
            names.append({"id": os.path.basename(p)[:-5], "title": json.load(open(p, encoding="utf-8")).get("title", "")})
        except Exception:
            names.append({"id": os.path.basename(p)[:-5], "title": "(읽기 오류)"})
    if not goals:
        return {"goals": [], "goal": None, "time": time.strftime("%H:%M:%S")}
    pick = next((p for p in goals if os.path.basename(p)[:-5] == sel), max(goals, key=os.path.getmtime))
    try:
        g = goal_status(pick)
    except Exception as e:
        g = {"id": "error", "title": "목표 파일 오류", "subtitle": str(e), "overall": 0, "steps": [], "stats": [], "current": "", "running": None}
    return {"goals": names, "goal": g, "time": time.strftime("%H:%M:%S")}

def all_goals():
    out = []
    for f in sorted(f for f in os.listdir(GOALS) if f.endswith(".json")):
        p = os.path.join(GOALS, f)
        try:
            g = goal_status(p)
            if g["overall"] >= 100 and time.time() - os.path.getmtime(p) > 3600:  # finished_long_ago 와 같은 규칙
                continue
        except FileNotFoundError:
            continue
        except Exception:
            g = {"id": f[:-5], "title": f[:-5] + " (읽기 오류)", "subtitle": "", "overall": 0, "steps": [], "stats": [], "current": "", "running": None}
        out.append(g)
    return out

# ── 지금 하는 작업 ─────────────────────────────────────────
# 제목·마지막 활동: Claude 앱의 세션 정보 파일. 작업 중 여부: ~/.claude/sessions/<pid>.json 의 status (프로세스가 살아 있을 때만 믿는다).
# 대화 기록(.jsonl)은 열지 않는다. 그 수정 시각은 앱을 다시 켤 때 한꺼번에 바뀌어서 활동 시각으로 쓰지 않는다.
# 모두 Claude 의 비공개 내부 형식이라 업데이트로 바뀔 수 있다.
SESSIONS = CONFIG["claude_app_sessions_dir"]
LIVE = os.path.join(CONFIG["claude_home"], "sessions")
PROJECTS = os.path.join(CONFIG["claude_home"], "projects")
RECENT = 24 * 3600
_meta = {}

def session_meta(path):
    """바뀐 파일만 다시 읽는다. 필요한 칸만 기억한다."""
    m = os.stat(path).st_mtime_ns
    if path not in _meta or _meta[path][0] != m:
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
        except ValueError:  # 쓰는 도중에 읽은 경우: 앞서 읽은 값을 쓴다
            return _meta[path][1] if path in _meta else {}
        _meta[path] = (m, {"id": d.get("cliSessionId"), "title": d.get("title") or "",
                           "last": (d.get("lastActivityAt") or 0) / 1000, "archived": bool(d.get("isArchived"))})
    return _meta[path][1]

def live_sessions():
    """살아 있는 세션 프로세스만 {세션 id: 정보}. pid 재사용에 속지 않게 시작 시각까지 맞춰 본다."""
    recs = []
    for p in glob.glob(os.path.join(LIVE, "*.json")):
        try:
            with open(p, encoding="utf-8") as f:
                recs.append(json.load(f))
        except (OSError, ValueError):
            pass
    pids = [str(d["pid"]) for d in recs if d.get("pid")]
    if not pids:
        return {}
    r = subprocess.run(["ps", "-o", "pid=,lstart=", "-p", ",".join(pids)], capture_output=True, text=True,
                       env={"PATH": "/usr/bin:/bin", "TZ": "UTC", "LC_ALL": "C"})
    alive = {l.split()[0]: " ".join(l.split()[1:]) for l in r.stdout.splitlines() if l.strip()}
    return {d["sessionId"]: d for d in recs
            if d.get("sessionId") and " ".join(str(d.get("procStart", "")).split()) == alive.get(str(d.get("pid")))}

def work_status():
    now, live, rows = time.time(), live_sessions(), {}
    for p in glob.glob(os.path.join(SESSIONS, "*", "*", "local_*.json")):
        try:
            m = session_meta(p)
        except OSError:
            continue
        if m.get("id"):
            rows[m["id"]] = dict(m)
    for sid, d in live.items():  # 앱 밖(터미널)에서 연 세션
        if sid not in rows and d.get("name"):
            rows[sid] = {"id": sid, "title": d["name"], "last": (d.get("statusUpdatedAt") or 0) / 1000, "archived": False}
    # 맡긴 하위 작업은 줄로 보이지 않고, 그 세션의 활동 시각에만 반영한다
    for p in glob.glob(os.path.join(PROJECTS, "*", "*", "subagents", "*.jsonl")):
        sid = p.split(os.sep)[-3]
        if sid in rows:
            try:
                rows[sid]["last"] = max(rows[sid]["last"], os.path.getmtime(p))
            except OSError:
                pass
    out = []
    for sid, m in rows.items():
        busy = live.get(sid, {}).get("status") == "busy"
        if busy or (not m["archived"] and now - m["last"] < RECENT):
            out.append({"title": m["title"].strip() or "(제목 없음)", "busy": busy, "ago": max(0, int(now - m["last"]))})
    return sorted(out, key=lambda x: (not x["busy"], x["ago"]))

# ── 업로드 대기열 ─────────────────────────────────────────
QUEUE = CONFIG["queue_file"]
VIDEOS = os.path.realpath(CONFIG["video_dir"])

VIDEO = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime"}

def video_file(cell):
    """'영상 파일' 칸 → 실제 경로. video_dir 기준. 그 폴더 밖이거나(../, 절대경로, 심볼릭 링크 포함) 있는 영상 파일이 아니면 None."""
    m = re.search(r"`([^`]+)`", cell)
    if not m:
        return None
    p = os.path.realpath(os.path.join(VIDEOS, os.path.expanduser(m.group(1).strip())))
    if os.path.commonpath([VIDEOS, p]) != VIDEOS:
        return None
    return p if os.path.splitext(p)[1].lower() in VIDEO and os.path.isfile(p) else None

def queue_status():
    return read_queue()[0]

def read_queue():
    """(화면에 줄 대기열, {편 식별자: 영상 경로}). 경로는 화면으로 보내지 않는다.
    재생 중에 게시되어도 끊기지 않게 이미 게시한 편의 영상도 목록에 남긴다."""
    videos = {}
    with open(QUEUE, encoding="utf-8") as f:
        lines = f.read().splitlines()
    head, rows, posted = None, [], 0
    for l in lines:
        if not l.startswith("|"):
            continue
        l = re.sub(r"\[\[[^\]]*\]\]", lambda m: m.group().replace("|", "/"), l)
        c = [x.strip() for x in l.split("|")[1:]] + [""] * 8
        if "편" in c and "게시일" in c:
            head = {k: c.index(k) for k in ("편", "게시 승인", "게시일")}
            vi = next((i for i, x in enumerate(c) if x.startswith("영상 파일")), None)
            continue
        if not head or set("".join(c)) <= set("-: "):
            continue
        name, ok, date = (c[head[k]] for k in ("편", "게시 승인", "게시일"))
        cell = c[vi] if vi is not None else ""
        vid = hashlib.sha256(f"{name}\n{cell}".encode()).hexdigest()[:16]
        path = video_file(cell)
        if path:
            videos[vid] = path
        if date:
            posted += 1
            continue
        plain = ok.replace("*", "").strip()
        if "(보류)" in name or plain.startswith("보류"):
            st = "보류"
        elif not plain:
            st = "승인 전"
        elif plain.startswith("자동 통과"):   # 자동 검사만 통과. 게시 승인은 사람이 한다
            st = "자동 통과"
        else:
            st = "승인됨"
        rows.append({"name": name.replace("(보류)", "").strip(), "state": st, "id": vid, "video": bool(path)})
    if head is None:
        raise ValueError("표 없음")
    return {"rows": rows, "posted": posted}, videos

def everything():
    out = {"time": time.strftime("%H:%M")}
    for k, fn in (("work", work_status), ("queue", queue_status), ("goals", all_goals)):
        try:
            out[k] = fn()
        except Exception:
            out[k] = None   # 화면에는 '읽지 못함'
    return out

class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"   # 206 응답용. 연결은 요청마다 닫는다

    def video(self, vid):
        """대기열 표에 적힌 영상만 보낸다. 주소에는 편 식별자만 온다."""
        try:
            path = read_queue()[1].get(vid)
            f = open(path, "rb") if path else None
        except (OSError, ValueError):
            f = None
        if not f:
            self.send_error(404); return
        with f:
            size = os.fstat(f.fileno()).st_size
            a, b, code = 0, size - 1, 200
            m = re.fullmatch(r"bytes=([0-9]*)-([0-9]*)", (self.headers.get("Range") or "").strip())
            if m and (m[1] or m[2]) and not (m[1] and m[2] and int(m[1]) > int(m[2])):
                if m[1]:
                    a, b = int(m[1]), min(int(m[2]), size - 1) if m[2] else size - 1
                else:
                    a = max(0, size - int(m[2])) if int(m[2]) else size
                if a >= size:
                    self.send_response(416); self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0"); self.send_header("Connection", "close"); self.end_headers(); return
                code = 206
            self.send_response(code)
            self.send_header("Content-Type", VIDEO[os.path.splitext(path)[1].lower()])
            self.send_header("Accept-Ranges", "bytes"); self.send_header("Content-Length", str(b - a + 1))
            if code == 206:
                self.send_header("Content-Range", f"bytes {a}-{b}/{size}")
            self.send_header("Cache-Control", "no-store"); self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin"); self.send_header("Connection", "close")
            self.end_headers()
            f.seek(a); left = b - a + 1
            try:
                while left > 0:
                    d = f.read(min(262144, left))
                    if not d:
                        break
                    self.wfile.write(d); left -= len(d)
            except (BrokenPipeError, ConnectionResetError):   # 창을 닫거나 다른 곳으로 탐색함
                pass

    def do_GET(self):
        # 다른 사이트가 주소를 속여 세션 제목을 읽지 못하게 이 맥의 주소로 온 요청만 받는다
        if (self.headers.get("Host") or "").rsplit(":", 1)[0] not in ("localhost", "127.0.0.1"):
            self.send_error(403); return
        if self.path.startswith("/video/"):
            self.video(self.path[len("/video/"):]); return
        if self.path.startswith("/all"):
            body = json.dumps(everything(), ensure_ascii=False).encode(); ct = "application/json; charset=utf-8"
        elif self.path.startswith("/status"):
            q = unquote(self.path.split("goal=")[1]) if "goal=" in self.path else ""
            body = json.dumps(all_status(q), ensure_ascii=False).encode(); ct = "application/json; charset=utf-8"
        else:
            body = open(os.path.join(HERE, "page.html"), "rb").read(); ct = "text/html; charset=utf-8"
        self.send_response(200); self.send_header("Content-Type", ct); self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body))); self.send_header("Connection", "close")
        self.end_headers(); self.wfile.write(body)
    def log_message(self, *a): pass

if __name__ == "__main__":
    port = int(os.environ.get("DASHBOARD_PORT") or CONFIG.get("port", 8765))
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)   # 이 컴퓨터에서만 열린다
    print(f"http://localhost:{port}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
