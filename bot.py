"""Telegram remote control + job queue. Run this file: python bot.py"""
import asyncio
import json
import logging
import re
from pathlib import Path

import httpx

import config
from agent import Agent
from browser import Browser
from llm import LLM
from profile_store import Profile
from tracker import Tracker

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("muse")
URL_RE = re.compile(r"https?://\S+")

HELP = """🤖 Personal agent
Send a job link → I apply in the background.
Send any request in words → I do it as a task, e.g.
  cheapest flight Dammam to Lahore on 20 Jan, 1 adult
  find a 2-bedroom flat in Khobar under SAR 40,000/year
Send your CV as a PDF → I use it for uploads.
I never pay or type card/ID numbers: at payment I send you the live view.

/task <request> – start a task (also works while I wait for an answer)
/tasks – last 10 tasks
/status – what I'm doing now
/jobs – last 10 applications
/export – tracker as CSV
/add <link> – queue a job link while I'm waiting for your answer
/stop – stop the current job
/clear – empty the queue
/missing – profile fields still to fill
/set <field> <value> – e.g. /set personal.email you@gmail.com
/profile – see your profile
/model <id> – change the AI model
/live – live view link
/cost – AI spend so far"""


def _kb(buttons):
    return {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in buttons]}


class Telegram:
    def __init__(self, token):
        self.token = token
        self.base = f"https://api.telegram.org/bot{token}"
        self.http = httpx.AsyncClient(timeout=70)

    async def call(self, method, **params):
        r = await self.http.post(f"{self.base}/{method}", json=params)
        return r.json()

    async def send(self, chat, text, buttons=None):
        p = {"chat_id": chat, "text": text[:4000], "disable_web_page_preview": True}
        if buttons:
            p["reply_markup"] = _kb(buttons)
        return await self.call("sendMessage", **p)

    async def photo(self, chat, data, caption, buttons=None):
        form = {"chat_id": chat, "caption": caption[:1000]}
        if buttons:
            form["reply_markup"] = json.dumps(_kb(buttons))
        r = await self.http.post(f"{self.base}/sendPhoto", data=form,
                                 files={"photo": ("page.jpg", data, "image/jpeg")})
        return r.json()

    async def document(self, chat, name, data, caption=""):
        r = await self.http.post(f"{self.base}/sendDocument", data={"chat_id": chat, "caption": caption},
                                 files={"document": (name, data)})
        return r.json()

    async def download(self, file_id) -> bytes:
        info = await self.call("getFile", file_id=file_id)
        path = info["result"]["file_path"]
        r = await self.http.get(f"https://api.telegram.org/file/bot{self.token}/{path}")
        return r.content


class App:
    def __init__(self):
        self.tg = Telegram(config.TELEGRAM_TOKEN)
        self.chat = config.ALLOWED_CHAT_ID
        self.queue = asyncio.Queue()
        self.browser = Browser()
        self.llm = LLM()
        self.profile = Profile()
        self.tracker = Tracker()
        self.agent = Agent(self.browser, self.llm, self.profile, self)
        self.current = None
        self.cancel = asyncio.Event()
        self.waiting = {}

    async def say(self, text, buttons=None):
        if self.chat:
            await self.tg.send(self.chat, text, buttons)

    # ---------- things the agent asks you ----------
    async def _wait(self, kind, timeout):
        fut = asyncio.get_running_loop().create_future()
        self.waiting[kind] = fut
        try:
            return await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            return None
        finally:
            self.waiting.pop(kind, None)

    def _resolve(self, kind, value):
        fut = self.waiting.get(kind)
        if fut and not fut.done():
            fut.set_result(value)
            return True
        return False

    @staticmethod
    def _jobline(job):
        if job.get("task"):
            return "Task: " + job["task"][:120]
        t = " at ".join(x for x in (job.get("title"), job.get("company")) if x)
        return t or job.get("url", "")

    async def ask(self, question, job):
        await self.say(f"❓ {self._jobline(job)}\n\n{question}\n\nReply with your answer.")
        return await self._wait("answer", config.ANSWER_TIMEOUT)

    async def wait_login(self, msg, job):
        await self.say(f"🔐 {self._jobline(job)}\n\n{msg}\n\nOpen live view, do this step yourself, "
                       f"then tap Done:\n{config.LIVE_VIEW_URL}",
                       [[("✅ Done", "login_done"), ("❌ Skip job", "login_skip")]])
        return await self._wait("login", config.APPROVAL_TIMEOUT) is True

    async def approve(self, job, summary, shot):
        caption = f"📝 Ready to submit:\n{self._jobline(job)}\n\n{summary}"
        await self.tg.photo(self.chat, shot, caption, [[("✅ Submit", "approve"), ("❌ Skip", "reject")]])
        return await self._wait("approve", config.APPROVAL_TIMEOUT) is True

    # ---------- background worker ----------
    async def worker(self):
        await self.browser.start()
        while True:
            kind, value = await self.queue.get()
            self.current, self.cancel = value, asyncio.Event()
            await self.say(f"▶️ Working on {kind}:\n{value}")
            try:
                res = await self.agent.run(value, self.cancel, mode=kind)
            except Exception as e:
                log.exception("run crashed")
                job = {"task": value} if kind == "task" else {"url": value}
                res = {"status": "failed", "note": str(e)[:300], "job": job, "cost": 0.0}
                try:
                    await self.browser.restart()
                except Exception:
                    log.exception("browser restart failed")
            self.current = None
            job = res["job"]
            if kind == "task":
                self.tracker.add_task(value, res["status"], res.get("note", ""), res["cost"])
                icon = "✅" if res["status"] == "completed" else "⚠️"
                msg = f"{icon} {res['status'].title()}: {value[:120]}\n\n{res.get('note', '')}"
            elif res["status"] == "applied":
                self.tracker.add(url, job.get("title"), job.get("company"), res["cost"])
                msg = f"✅ Applied: {self._jobline(job)}"
            else:
                msg = f"⚠️ {res['status'].title()}: {self._jobline(job)}\n{res.get('note', '')}"
            await self.say(f"{msg}\nAI cost: ${res['cost']:.4f} · Left in queue: {self.queue.qsize()}")

    # ---------- Telegram updates ----------
    async def poll(self):
        offset = 0
        while True:
            try:
                r = await self.tg.call("getUpdates", offset=offset, timeout=50,
                                       allowed_updates=["message", "callback_query"])
                for u in r.get("result", []):
                    offset = u["update_id"] + 1
                    try:
                        await self.handle(u)
                    except Exception:
                        log.exception("update failed")
            except Exception as e:
                log.warning("poll error: %s", e)
                await asyncio.sleep(5)

    async def handle(self, u):
        if "callback_query" in u:
            cq = u["callback_query"]
            if str(cq["message"]["chat"]["id"]) != self.chat:
                return
            await self.tg.call("answerCallbackQuery", callback_query_id=cq["id"])
            mapping = {"approve": ("approve", True), "reject": ("approve", False),
                       "login_done": ("login", True), "login_skip": ("login", False)}
            if cq.get("data") in mapping:
                kind, val = mapping[cq["data"]]
                if not self._resolve(kind, val):
                    await self.say("That request has expired.")
            return

        m = u.get("message")
        if not m:
            return
        chat = str(m["chat"]["id"])
        if not self.chat:   # first person to message the bot becomes its only owner
            self.chat = chat
            config.save_env("ALLOWED_CHAT_ID", chat)
            await self.tg.send(chat, "🔒 You're now the owner. The bot ignores everyone else.\n\n" + HELP)
            return
        if chat != self.chat:
            return  # ignore strangers

        if "document" in m:
            doc = m["document"]
            ext = Path(doc.get("file_name", "cv.pdf")).suffix.lower() or ".pdf"
            if ext not in (".pdf", ".doc", ".docx"):
                await self.say("Please send your CV as PDF or Word.")
                return
            path = config.DATA_DIR / f"cv{ext}"
            path.write_bytes(await self.tg.download(doc["file_id"]))
            self.profile.data["cv_path"] = str(path)
            self.profile.save()
            await self.say(f"📄 CV saved ({doc.get('file_name')}). I'll upload it on forms.")
            return

        text = (m.get("text") or "").strip()
        if text.startswith("/"):
            await self.command(text)
        elif "answer" in self.waiting:
            self._resolve("answer", text)
            await self.say("👍 Got it, continuing.")
        elif URL_RE.search(text) and not URL_RE.sub("", text).strip():
            await self.enqueue(URL_RE.findall(text))          # only links -> job applications
        elif len(text.split()) >= 3:
            await self.enqueue_task(text)                    # anything else -> general task
        else:
            await self.say(HELP)

    async def enqueue(self, urls):
        for x in urls:
            await self.queue.put(("job", x.rstrip(").,>")))
        await self.say(f"📥 Queued {len(urls)} job(s). In queue: {self.queue.qsize()}")

    async def enqueue_task(self, text):
        await self.queue.put(("task", text))
        await self.say(f"📥 Task queued. In queue: {self.queue.qsize()}")

    async def command(self, text):
        cmd, _, arg = text.partition(" ")
        cmd = cmd.split("@")[0].lower()
        if cmd in ("/start", "/help"):
            await self.say(HELP)
        elif cmd == "/status":
            now = self.current or "idle"
            waiting = ", ".join(self.waiting) or "nothing"
            await self.say(f"Now: {now}\nWaiting for you: {waiting}\nQueue: {self.queue.qsize()}")
        elif cmd == "/jobs":
            rows = self.tracker.recent()
            lines = [f"{r[0]} · {r[1] or '?'} · {r[2] or '?'}" for r in rows]
            await self.say("\n".join(lines) or "No applications yet.")
        elif cmd == "/task":
            if arg.strip():
                await self.enqueue_task(arg.strip())
            else:
                await self.say("Usage: /task <what you want done>")
        elif cmd == "/tasks":
            rows = self.tracker.recent_tasks()
            await self.say("\n".join(f"{r[0]} · {r[1]} · {r[2][:60]}" for r in rows) or "No tasks yet.")
        elif cmd == "/export":
            await self.tg.document(self.chat, "applications.csv", self.tracker.csv_bytes())
        elif cmd == "/add":
            urls = URL_RE.findall(arg)
            if urls:
                await self.enqueue(urls)
            else:
                await self.say("Usage: /add <link>")
        elif cmd == "/stop":
            self.cancel.set()
            for kind in list(self.waiting):
                self._resolve(kind, None)
            await self.say("⏹ Stopping current job.")
        elif cmd == "/clear":
            n = 0
            while not self.queue.empty():
                self.queue.get_nowait()
                n += 1
            await self.say(f"Cleared {n} queued job(s).")
        elif cmd == "/profile":
            await self.tg.document(self.chat, "profile.json",
                                   json.dumps(self.profile.data, indent=2, ensure_ascii=False).encode(),
                                   "Change a value with /set, e.g. /set personal.email you@gmail.com")
        elif cmd == "/set":
            path, _, value = arg.strip().partition(" ")
            if not path or not value:
                await self.say("Usage: /set personal.email you@gmail.com")
                return
            node, keys = self.profile.data, path.split(".")
            for k in keys[:-1]:
                node = node.setdefault(k, {})
                if not isinstance(node, dict):
                    await self.say("That path isn't a section.")
                    return
            node[keys[-1]] = value
            self.profile.save()
            await self.say(f"✅ {path} = {value}")
        elif cmd == "/missing":
            todo = []

            def walk(d, pre=""):
                for k, v in d.items():
                    if isinstance(v, dict):
                        walk(v, f"{pre}{k}.")
                    elif "FILL_ME" in str(v):
                        todo.append(f"{pre}{k}")
            walk(self.profile.data)
            await self.say("Still to fill (use /set):\n" + "\n".join(todo) if todo else "Profile complete ✅")
        elif cmd == "/model":
            if arg.strip():
                config.LLM_MODEL = arg.strip()
                config.save_env("LLM_MODEL", config.LLM_MODEL)
                await self.say(f"Main model is now {config.LLM_MODEL}")
            else:
                await self.say(f"Main model: {config.LLM_MODEL}\nChange with /model <model-id>")
        elif cmd == "/live":
            await self.say(f"Live view: {config.LIVE_VIEW_URL}")
        elif cmd == "/cost":
            count, cost = self.tracker.stats()
            await self.say(f"This session: ${self.llm.total_cost:.4f}\n"
                           f"All applications: {count}, ${cost:.4f} total")
        else:
            await self.say(HELP)


async def main():
    if not config.TELEGRAM_TOKEN:
        raise SystemExit("Set TELEGRAM_TOKEN in .env")
    if not config.LLM_API_KEY:
        log.warning("LLM_API_KEY is empty - the agent can't think until you set it")
    app = App()
    await app.say("🤖 Agent online. Send me a job link.")
    await asyncio.gather(app.poll(), app.worker())


if __name__ == "__main__":
    asyncio.run(main())
