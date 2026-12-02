import sys, json, collections
L = open(sys.argv[1], encoding='utf-8', errors='replace').read().split('\n')
t0 = None; evs = []; last_task = None; tasks = []
for l in L:
    s = l.strip()
    if s.startswith('[EVENT]'):
        try: d = json.loads(s[8:])
        except Exception: continue
        evs.append(d)
    elif s.startswith('搬運次數'):
        tasks.append(int(s.split('：')[1]))
    elif s.startswith('警報'):
        pass
c = collections.Counter(d['ev'] for d in evs)
print("事件統計:", dict(c))
print("搬運次數(最後):", tasks[-1] if tasks else None, " 最大:", max(tasks) if tasks else None)
print("--順序(略過 STATE/NET/CAL)")
for d in evs:
    if d['ev'] in ('STATE','NET_ONLINE','OFFLINE_FLUSH','CAL_OK'): continue
    print(d.get('time'), d['ev'], d.get('lvl'), {k: v for k, v in d.items() if k in ('lat_ms','reason','dur_ms','value','move')})
