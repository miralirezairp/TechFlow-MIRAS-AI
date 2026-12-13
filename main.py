import base64, json, os, sys, time
from datetime import datetime, timezone
import requests
from google import genai
from google.genai import types
from techflow.news_engine import select_article
from techflow.telegram_bot import send_preview, publish, answer_callback, get_updates, send_status

REPO=os.getenv("GITHUB_REPOSITORY","miralirezairp/TechFlow-MIRAS-AI")
BRANCH=os.getenv("GITHUB_REF_NAME","main")

def gh(method,path,payload=None):
    headers={"Authorization":f"Bearer {os.environ['GITHUB_TOKEN']}","Accept":"application/vnd.github+json"}
    r=requests.request(method,f"https://api.github.com/repos/{REPO}/contents/{path}",headers=headers,json=payload,timeout=30)
    if r.status_code==404: return None
    r.raise_for_status()
    return r.json()

def read_state():
    result=gh("GET","state.json")
    if not result: return {"pending":None,"last_published_url":None,"update_offset":0,"processed_callbacks":[]}
    state=json.loads(base64.b64decode(result["content"]).decode())
    state["_sha"]=result["sha"]
    return state

def write_file(path,data,message,sha=None):
    payload={"message":message,"content":base64.b64encode(data).decode(),"branch":BRANCH}
    if sha: payload["sha"]=sha
    return gh("PUT",path,payload)

def save_state(state):
    sha=state.pop("_sha",None)
    result=write_file("state.json",(json.dumps(state,ensure_ascii=False,indent=2)+"\n").encode(),"Update TechFlow state",sha)
    state["_sha"]=result["content"]["sha"]
    return state

def make_image(prompt,path):
    client=genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    response=client.models.generate_content(
        model=os.getenv("GEMINI_IMAGE_MODEL","gemini-3.1-flash-lite-image"),
        contents=prompt+" Generate a realistic editorial technology image, landscape 16:9, no text, no logo, no watermark.",
        config=types.GenerateContentConfig(response_modalities=["TEXT","IMAGE"]))
    for part in response.parts:
        if part.inline_data:
            part.as_image().save(path)
            return
    raise RuntimeError("Gemini returned no image.")

def daily():
    state=read_state()
    if state.get("pending"):
        if state.get("pending_preview_sent"):
            print("An article is already awaiting a decision; preview was already sent.")
            return
        article=state["pending"]
        print("Retrying delivery of the pending Telegram preview.")
        send_preview(os.environ["TELEGRAM_BOT_TOKEN"],os.environ["ADMIN_USER_ID"],article,state.get("pending_image_url"))
        state["pending_preview_sent"]=True
        save_state(state)
        print("Telegram preview sent.")
        return
    article=select_article(state.get("last_published_url"))
    if not article:
        print("No suitable article found.")
        return
    state["pending"]=article
    state["pending_image_url"]=article.get("source_image_url") or None
    state["pending_created_at"]=datetime.now(timezone.utc).isoformat()
    state["pending_preview_sent"]=False
    save_state(state)
    send_preview(os.environ["TELEGRAM_BOT_TOKEN"],os.environ["ADMIN_USER_ID"],article,article.get("source_image_url"))
    state["pending_preview_sent"]=True
    save_state(state)
    print("Telegram preview sent.")

def poll():
    token=os.environ["TELEGRAM_BOT_TOKEN"]
    admin=str(os.environ["ADMIN_USER_ID"])
    channel=os.environ["TELEGRAM_CHANNEL_ID"]
    state=read_state()
    offset=int(state.get("update_offset",0))
    deadline=time.monotonic()+260
    print("Telegram listener started; long-polling for up to 260 seconds.")
    while time.monotonic()<deadline:
        updates=get_updates(token,offset,timeout=40)
        if not updates:
            continue
        print(f"Received {len(updates)} Telegram update(s).")
        for update in updates:
            offset=max(offset,int(update["update_id"])+1)
            cb=update.get("callback_query")
            if not cb:
                continue
            cid=cb["id"]
            if cid in state.get("processed_callbacks",[]):
                answer_callback(token,cid,"این درخواست قبلاً پردازش شده است.")
                continue
            pending=state.get("pending")
            if str(cb.get("from",{}).get("id")) != admin:
                answer_callback(token,cid,"اجازه دسترسی ندارید.")
            elif not pending:
                answer_callback(token,cid,"خبر در انتظار تأیید وجود ندارد.")
            elif cb.get("data")=="approve":
                # Stop Telegram's loading indicator immediately, before publishing.
                answer_callback(token,cid,"در حال انتشار خبر...")
                try:
                    publish(token,channel,pending,state.get("pending_image_url"))
                    state["last_published_url"]=pending["source_url"]
                    state["pending"]=None
                    state["pending_image_url"]=None
                    state["pending_preview_sent"]=False
                    print("Article published successfully.")
                    try:
                        send_status(token,admin,"✅ خبر با موفقیت در کانال منتشر شد.")
                    except Exception as notify_exc:
                        print("Admin success notification failed:",repr(notify_exc))
                except Exception as exc:
                    print("Publish failed:",repr(exc))
                    try:
                        send_status(token,admin,f"❌ انتشار ناموفق بود. خبر همچنان در انتظار تأیید است.\nخطا: {str(exc)[:700]}")
                    except Exception as notify_exc:
                        print("Admin error notification failed:",repr(notify_exc))
            elif cb.get("data")=="reject":
                answer_callback(token,cid,"خبر رد شد.")
                state["pending"]=None
                state["pending_image_url"]=None
                state["pending_preview_sent"]=False
                try:
                    send_status(token,admin,"خبر رد شد و از صف انتظار خارج شد.")
                except Exception as notify_exc:
                    print("Admin rejection notification failed:",repr(notify_exc))
            else:
                answer_callback(token,cid,"درخواست نامعتبر است.")
            state["update_offset"]=offset
            state.setdefault("processed_callbacks",[]).append(cid)
            state["processed_callbacks"]=state["processed_callbacks"][-100:]
            save_state(state)
    print("Telegram listener window finished.")

if __name__=="__main__":
    if len(sys.argv)!=2 or sys.argv[1] not in ("daily","poll"): raise SystemExit("Use: python main.py daily|poll")
    daily() if sys.argv[1]=="daily" else poll()
