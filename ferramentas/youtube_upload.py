import json, sys
sys.path.insert(0, "/MoneyPrinterTurbo")
from app.config import config
from app.services.upload_post import UploadPostService
svc = UploadPostService(account={"upload_post_api_key": config.app["upload_post_api_key"],
    "upload_post_username": "default", "upload_post_enabled": True})
for v in json.load(open(sys.argv[1])):
    r = svc.upload_video(f"/MoneyPrinterTurbo/storage/tasks/{v['id']}/final-1.mp4", title=v["title"],
        platforms=["youtube"], youtube_extra={"youtube_title": v["title"][:100], "youtube_description": v["desc"],
        "tags": v["tags"], "privacyStatus": "public", "selfDeclaredMadeForKids": False})
    yt = (r.get("results") or {}).get("youtube") or {}
    print(json.dumps({"id": v["id"][:8], "ok": r.get("success"), "url": yt.get("url"), "dur": (yt.get("prevalidation_metadata") or {}).get("duration"), "err": r.get("error") or yt.get("error")}, ensure_ascii=False), flush=True)
