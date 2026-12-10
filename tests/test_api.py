"""API 冒煙測試：用 curl / python 呼叫本機服務，驗證解析、錯誤、MP4/MP3/M4A。
執行前請先啟動：bash backend/run.sh（http://127.0.0.1:8000）
"""
import json, subprocess, sys, time, urllib.request

BASE = "http://127.0.0.1:8000"

def post(path, obj):
    req = urllib.request.Request(BASE + path, data=json.dumps(obj).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")

def get(path):
    try:
        with urllib.request.urlopen(BASE + path, timeout=30) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()

def wait_job(job_id, timeout=600):
    start = time.time()
    while time.time() - start < timeout:
        s, body = get(f"/api/jobs/{job_id}")
        j = json.loads(body)
        print(f"  [{j.get('status')}] {j.get('stage')} {j.get('progress')}")
        if j.get("status") in ("done", "failed"):
            return j
        time.sleep(3)
    raise TimeoutError("job timeout")

def download_file(job_id, out):
    req = urllib.request.Request(BASE + f"/api/files/{job_id}")
    with urllib.request.urlopen(req, timeout=120) as r:
        data = r.read()
    open(out, "wb").write(data)
    print(f"  saved {out} {len(data)} bytes")
    return out

def probe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
        "stream=codec_type,codec_name,width,height", "-show_entries", "format=duration",
        "-of", "json", path], capture_output=True, text=True)
    print(r.stdout)
    return json.loads(r.stdout) if r.stdout else {}

if __name__ == "__main__":
    print("== parse YouTube ==")
    s, j = post("/api/parse", {"url": "https://youtu.be/aqz-KE-bpKQ"})
    print(s, j.get("title"), j.get("platform"), j.get("duration"))
    assert s == 200 and j["platform"] == "YouTube"

    print("== parse invalid ==")
    s, j = post("/api/parse", {"url": "not-a-url"})
    print(s, j); assert s == 400
    s, j = post("/api/parse", {"url": "http://127.0.0.1:8000/"})
    print(s, j); assert s == 400

    print("== download MP4 720p ==")
    s, j = post("/api/download", {"url": "https://www.youtube.com/watch?v=aqz-KE-bpKQ", "mode": "video", "format": "mp4", "quality": "720"})
    print(s, j); job = wait_job(j["job_id"])
    assert job["status"] == "done", job
    p = download_file(j["job_id"], "/tmp/test_720p.mp4")
    info = probe(p)
    streams = info.get("streams", [])
    assert any(s.get("height") == 720 for s in streams), info
    assert any(s.get("codec_type") == "audio" for s in streams), info
    print("MP4 720p + audio OK")

    print("== download MP3 ==")
    s, j = post("/api/download", {"url": "https://www.youtube.com/watch?v=aqz-KE-bpKQ", "mode": "audio", "format": "mp3", "quality": "192"})
    job = wait_job(j["job_id"]); assert job["status"] == "done", job
    p = download_file(j["job_id"], "/tmp/test_192.mp3")
    info = probe(p)
    assert all(s.get("codec_type") == "audio" for s in info.get("streams", [])), info
    print("MP3 OK")

    print("== download M4A ==")
    s, j = post("/api/download", {"url": "https://www.youtube.com/watch?v=aqz-KE-bpKQ", "mode": "audio", "format": "m4a", "quality": "192"})
    job = wait_job(j["job_id"]); assert job["status"] == "done", job
    p = download_file(j["job_id"], "/tmp/test_192.m4a")
    info = probe(p)
    assert all(s.get("codec_type") == "audio" for s in info.get("streams", [])), info
    print("M4A OK")
    print("ALL TESTS PASSED")
