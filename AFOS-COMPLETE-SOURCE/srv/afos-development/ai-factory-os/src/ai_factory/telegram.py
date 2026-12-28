"""Optional durable Telegram channel for a single explicitly authorized private user."""
import http.client
import json
import re
import ssl
from .config import read_secret
from .telegram_commands import read_command, menu

class Telegram:
    def __init__(self,cfg,store):
        self.cfg,self.store=cfg,store
        self.token=read_secret(cfg.telegram_token_file)
        if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+",self.token):
            raise ValueError("invalid_telegram_token")

    def _request(self,method,data):
        conn=http.client.HTTPSConnection("api.telegram.org",timeout=10,context=ssl.create_default_context())
        try:
            body=json.dumps(data,ensure_ascii=False).encode()
            conn.request("POST","/bot"+self.token+"/"+method,body=body,headers={"Content-Type":"application/json"})
            r=conn.getresponse()
            if r.status!=200: return None
            raw=r.read(262145)
            if len(raw)>262144:return None
            response=json.loads(raw)
            return response.get("result") if response.get("ok") else None
        except (OSError,ValueError,http.client.HTTPException,AttributeError): return None
        finally: conn.close()

    def _send(self,text):
        return self._request("sendMessage",{"chat_id":self.cfg.owner_id,"text":text[:1000]}) is not None

    def _consume(self,update):
        uid=update.get("update_id")
        if type(uid) is not int or not 0<=uid<2**63-1: return
        with self.store.tx() as c:
            if uid<int(self.store.value(c,"telegram_offset","0")): return
            self.store.put(c,"telegram_offset",uid+1)
            msg=update.get("message")
            if not isinstance(msg,dict): return
            sender,chat=msg.get("from"),msg.get("chat")
            if (not isinstance(sender,dict) or not isinstance(chat,dict)
                or sender.get("id")!=self.cfg.owner_id or chat.get("id")!=self.cfg.owner_id
                or chat.get("type")!="private"):
                return
            text=msg.get("text")
            if not isinstance(text,str):return

            from .telegram_task_control import (
                handle_task_control,
            )

            if handle_task_control(
                self.store, c, self.cfg, text
            ):
                return

            if text.strip() == "/safety":
                from .telegram_safety import safety_report

                self.store.event(
                    c, None, "telegram_reply",
                    safety_report(self.store, c),
                    True,
                )
                return

            if text.strip() == "/api_check":
                from .recovery_requests import (
                    request_check, MESSAGES,
                )

                outcome = request_check(
                    self.store, c, self.cfg
                )

                self.store.event(
                    c, None, "telegram_reply",
                    MESSAGES[outcome], True
                )
                return

            from .telegram_budget import budget_report

            if text.strip() == "/budget":
                report = budget_report(
                    self.store, c, self.cfg
                )
                if report is not None:
                    self.store.event(
                        c, None, "telegram_reply",
                        report, True
                    )
                    return

            from .telegram_intake import handle_intake

            if handle_intake(self.store,c,self.cfg,text):
                return

            if len(text)>150:return
            words=text.split()
            if not words:return
            command=words[0]
            if len(words)>2 or (len(words)==2 and not re.fullmatch(r"[1-9][0-9]{0,17}",words[1])): return
            id=int(words[1]) if len(words)==2 else None
            pages = read_command(self.store,c,command,id)
            if pages is not None:
                for page in pages:
                    self.store.event(c,id,"telegram_reply",page,True)
                return
            reply=""
            if command=="/status":
                if id:
                    t=c.execute("SELECT id,status,attempts,allowance,rotations,reason FROM tasks WHERE id=?",(id,)).fetchone()
                    reply="Không tìm thấy" if not t else f"#{id} {t['status']} | attempt {t['attempts']}/{t['allowance']} | sessions {t['rotations']} | {t['reason']}"
                else:
                    rows=c.execute("SELECT id,status,attempts,reason FROM tasks ORDER BY id DESC LIMIT 6").fetchall()
                    reply=("Queue: "+("paused" if self.store.value(c,"paused")=="1" else "open")
                           +"\n"+ "\n".join(f"#{t['id']} {t['status']} attempt={t['attempts']} {t['reason']}" for t in rows))
            elif command=="/logs" and id:
                rows=c.execute("SELECT kind,message FROM events WHERE task_id=? ORDER BY id DESC LIMIT 5",(id,)).fetchall()
                reply="\n".join(r["kind"]+" "+r["message"][:100] for r in rows) or "Không có sự kiện"
            elif command in ("/pause","/resume","/cancel","/stopall"):
                if command=="/stopall" and id is not None: return
                try: self.store.control_in_tx(c,command[1:],id);reply="Đã tiếp nhận lệnh."
                except ValueError: reply="Không thể thực hiện với trạng thái hiện tại."
            elif command in ("/start","/help"):
                reply="/status [id], /logs id, /pause [id], /resume [id], /cancel id, /stopall"
            else: return
            # Command effect, acknowledgement and update offset are committed together.
            self.store.event(c,id,"telegram_reply",reply,True)

    def register_commands(self):
        return self._request(
            "setMyCommands", {"commands":menu()}
        ) is True

    def poll(self):
        offset=int(self.store.setting("telegram_offset","0"))
        rows=self._request("getUpdates",{"offset":offset,"limit":20,"timeout":0,"allowed_updates":["message"]})
        if not isinstance(rows,list): return
        for update in sorted((u for u in rows if isinstance(u,dict) and type(u.get("update_id")) is int),
                             key=lambda u:u["update_id"]):
            self._consume(update)

    def flush(self,limit=3):
        for row in self.store.read("""SELECT o.*, e.task_id,e.kind,e.message FROM outbox o JOIN events e ON e.id=o.event_id
                          WHERE o.sent IS NULL AND o.dead=0 AND o.due<=? ORDER BY o.id LIMIT ?""",(self.store.clock(),limit)):
            # Persist a delivery attempt first. Telegram delivers at least once.
            with self.store.tx() as c:
                changed=c.execute("UPDATE outbox SET attempts=attempts+1,due=? WHERE id=? AND attempts=? AND sent IS NULL AND dead=0",
                                  (self.store.clock()+60,row["id"],row["attempts"])).rowcount
            if not changed: continue
            from .safe_notification import safe_notification

            if row["kind"] == "telegram_reply":
                text = (
                    "AI-Factory OS | Phản hồi #"
                    + str(row["event_id"])
                    + "\n" + row["message"]
                )
            else:
                text = safe_notification(dict(row), store=self.store)
            if self._send(text):
                with self.store.tx() as c: c.execute("UPDATE outbox SET sent=? WHERE id=?",(self.store.clock(),row["id"]))
            elif row["attempts"]+1>=5:
                with self.store.tx() as c: c.execute("UPDATE outbox SET dead=1 WHERE id=?",(row["id"],))
