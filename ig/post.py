#!/usr/bin/env python3
"""Posts the reels listed in ig/schedule.json to Instagram when they fall due. Run by .github/workflows/ig-post.yml.

A reel is due from its time (UTC) until three hours after; a run that starts up to 45 minutes early waits for it. Before posting, the run claims the reel by committing
ig/<stamp>/claim.json and pushing; if someone else got there first the push fails and this run leaves it alone. After
posting it commits ig/<stamp>/posted.json. So the Mac and this workflow can both be set for the same reel and it still
goes out once. The key is the repository secret IG_ACCESS_TOKEN; nothing secret is in this file or the schedule.

    python3 ig/post.py            post whatever is due
    DRY=<stamp> python3 ig/post.py    have Instagram take and process that reel, without publishing
"""
import datetime, json, os, pathlib, subprocess, sys, time, urllib.error, urllib.parse, urllib.request

API = "https://graph.instagram.com"; SITE = "https://ibzo1.github.io/asma-site"
TOKEN = os.environ.get("IG_ACCESS_TOKEN", ""); WHO = os.environ.get("POSTER", "github")
ROOT = pathlib.Path(__file__).resolve().parent.parent
EARLY = datetime.timedelta(minutes=45)   # GitHub once took 38 minutes to start a run (30 Dec 2026), so a run may start early and wait here

def call(method, path, **params):
    url = f"{API}/{path.lstrip('/')}"; data = None
    if method == "GET": url += "?" + urllib.parse.urlencode(params)
    else: data = json.dumps(params).encode()
    req = urllib.request.Request(url, data=data, method=method, headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r: return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{method} {path} -> HTTP {e.code}: {e.read().decode(errors='replace')[:600]}") from None

def git(*a, check=True):
    return subprocess.run(["git", "-C", str(ROOT), *a], check=check, capture_output=True, text=True)

def live(url, size):
    for _ in range(40):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, method="HEAD"), timeout=20) as r:
                if int(r.headers.get("Content-Length") or 0) == size: return True
        except urllib.error.URLError: pass
        time.sleep(15)
    return False

def send(stamp, trial, dry, ai=False):
    d = ROOT / "ig" / stamp
    caption = (d / "caption.txt").read_text().strip()
    for name in ("reel.mp4", "cover.jpg"):
        if not live(f"{SITE}/ig/{stamp}/{name}", (d / name).stat().st_size): raise RuntimeError(f"{name} is not live on the site")
    me = call("GET", "me", fields="user_id,username")
    p = dict(media_type="REELS", video_url=f"{SITE}/ig/{stamp}/reel.mp4", cover_url=f"{SITE}/ig/{stamp}/cover.jpg", caption=caption)
    if trial: p["trial_params"] = {"graduation_strategy": "MANUAL"}
    if ai: p["is_ai_generated"] = True   # Instagram's AI label; it can only be set here, when the post is made
    c = call("POST", f"{me['user_id']}/media", **p)["id"]
    for _ in range(40):
        s = call("GET", c, fields="status_code,status")
        if s.get("status_code") == "FINISHED": break
        if s.get("status_code") in ("ERROR", "EXPIRED"): raise RuntimeError(f"Instagram could not process it: {s}")
        time.sleep(15)
    else: raise RuntimeError("still processing after ten minutes")
    if dry:
        print(f"dry run for @{me['username']}: {stamp} {'(trial) ' if trial else ''}was taken and processed; not published; AI label {'on' if ai else 'off'}"); return None
    m = call("POST", f"{me['user_id']}/media_publish", creation_id=c)["id"]
    try: link = call("GET", m, fields="permalink").get("permalink")
    except RuntimeError: link = None
    return {"media_id": m, "permalink": link, "trial": bool(trial), "by": WHO, "posted_at_utc": datetime.datetime.utcnow().isoformat(timespec="seconds")}

def main():
    sched = json.loads((ROOT / "ig" / "schedule.json").read_text())
    if os.environ.get("DRY"):
        e = next(x for x in sched if x["stamp"] == os.environ["DRY"]); send(e["stamp"], e.get("trial"), True, e.get("ai")); return
    now = datetime.datetime.utcnow(); failed = False
    for e in sorted(sched, key=lambda x: x["when_utc"]):
        due = datetime.datetime.fromisoformat(e["when_utc"]); d = ROOT / "ig" / e["stamp"]
        if not (due - EARLY <= now < due + datetime.timedelta(hours=3)): continue
        if e.get("dry"): continue   # a rehearsal entry for the timer; never posted
        if (d / "posted.json").exists() or (d / "claim.json").exists(): continue
        wait = (due - datetime.datetime.utcnow()).total_seconds()
        if wait > 0: print(f"{e['stamp']}: waiting {wait / 60:.0f} min for its time", flush=True); time.sleep(wait)
        git("pull", "--ff-only", check=False)
        if e not in json.loads((ROOT / "ig" / "schedule.json").read_text()): print(f"{e['stamp']}: the schedule changed; left alone"); continue
        if (d / "posted.json").exists() or (d / "claim.json").exists():
            print(f"{e['stamp']}: already posted or being posted; left alone"); continue
        (d / "claim.json").write_text(json.dumps({"by": WHO, "at_utc": now.isoformat(timespec="seconds")}) + "\n")
        git("add", str(d / "claim.json")); git("commit", "-m", f"Claim {e['stamp']} ({WHO})")
        if git("push", check=False).returncode != 0:
            git("reset", "--hard", "HEAD~1"); print(f"{e['stamp']}: someone else claimed it first; left alone"); continue
        try:
            done = send(e["stamp"], e.get("trial"), False, e.get("ai"))
            (d / "posted.json").write_text(json.dumps(done, indent=1) + "\n"); print(f"{e['stamp']}: posted {done.get('permalink') or done['media_id']}")
            git("add", str(d / "posted.json")); git("commit", "-m", f"Posted {e['stamp']} ({WHO})")
        except Exception as ex:
            failed = True; print(f"{e['stamp']}: NOT posted: {ex}")
            git("rm", "-q", str(d / "claim.json")); git("commit", "-m", f"Release the claim on {e['stamp']}: not posted")
        for _ in range(3):
            if git("push", check=False).returncode == 0: break
            git("pull", "--rebase", check=False)
    sys.exit(1 if failed else 0)

if __name__ == "__main__":
    main()
