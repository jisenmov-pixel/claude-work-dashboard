#!/usr/bin/env python3
"""진행률 갱신: set.py <목표> <단계번호(1부터)> <필드> <값>
예) set.py sample-video 2 pct 60   /   set.py sample-video - subtitle "렌더 중"
목표 폴더는 server.py 와 같은 설정(goals_dir)을 쓴다."""
import json, os, sys
from server import GOALS
goal, idx, key, val = sys.argv[1:5]
p = os.path.join(GOALS, goal + ".json")
g = json.load(open(p, encoding="utf-8"))
try: val = float(val)
except ValueError: pass
(g if idx == "-" else g["steps"][int(idx) - 1])[key] = val
tmp = p + ".tmp"
json.dump(g, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
os.replace(tmp, p)
