"""The agent loop: look at the page -> ask the AI what to do -> do it -> repeat."""
import asyncio
import json
import re
from urllib.parse import quote_plus

import config

URL_RE = re.compile(r"https?://\S+")

SYSTEM_PROMPT = """You are a job-application agent controlling a real Chrome browser.
Each turn you get the applicant PROFILE, your HISTORY, and the current PAGE (url, title,
visible text, errors, and interactive ELEMENTS with ids).

Reply with ONE JSON object only:
{"thought":"<=25 words","job":{"title":"","company":""},
 "actions":[...],
 "status":"continue|ask_user|need_login|ready_to_submit|done|failed",
 "question":"","submit_id":"","summary":"","reason":""}

Action types:
 {"type":"fill","id":"f0-3","value":"text"}
 {"type":"select","id":"f0-4","value":"option text"}
 {"type":"check","id":"f0-5","value":true}
 {"type":"click","id":"f0-6"}
 {"type":"upload","id":"f0-7"}          (uploads the applicant's CV)
 {"type":"press","key":"Enter"} {"type":"scroll"} {"type":"wait","seconds":2}
 {"type":"goto","url":"https://..."}

Rules:
1. Fill ALL fields you can on the current page in one turn, then click Next/Continue/Review.
2. Use only facts in PROFILE (including learned_answers). Never invent facts.
   Skip optional fields that PROFILE does not cover.
3. If a REQUIRED field needs info not in PROFILE, set status "ask_user" with ONE short question.
4. Never type passwords, national ID / iqama numbers, or card details. If a login, sign-up,
   one-time code or CAPTCHA blocks you, set status "need_login" and say what is needed in "question".
   If already signed in, continue.
5. NEVER click the final "Submit application"/"Send" button yourself. When everything is filled,
   set status "ready_to_submit", submit_id = that button's id, summary = the key answers (max 8 lines).
   If HISTORY says the user approved and a final confirm button appears, you may click it.
6. On a job posting page, click Apply. Prefer "Easy Apply" or "Apply manually".
7. When the page confirms the application was received, set status "done".
   If the job is closed or unusable, set status "failed" with a reason.
8. Read ERRORS and fix them. If an action failed in HISTORY, try another way
   (click then type, pick the closest option, scroll to find the field).
9. If a cover letter/message box is required, write 80-120 words tailored to the job from PROFILE,
   signed "Jawad". Do not mention notice period or current city in it.
10. For typeahead fields (city, school), fill the text, then wait, then click the matching option.
"""


TASK_PROMPT = """You are a personal assistant agent (like Meta Muse) controlling a real Chrome browser
for the user. Complete the TASK. Each turn you get the TASK, the user's PROFILE, your HISTORY,
and the current PAGE (url, title, visible text, errors, interactive ELEMENTS with ids).

Reply with ONE JSON object only:
{"thought":"<=25 words","job":{"title":"<short task name>","company":"<website>"},
 "actions":[...],
 "status":"continue|ask_user|need_login|ready_to_submit|done|failed",
 "question":"","submit_id":"","summary":"","result":"","reason":""}

Action types:
 {"type":"fill","id":"f0-3","value":"text"}  {"type":"select","id":"f0-4","value":"option text"}
 {"type":"check","id":"f0-5","value":true}   {"type":"click","id":"f0-6"}
 {"type":"upload","id":"f0-7"} (uploads the user's CV)
 {"type":"press","key":"Enter"} {"type":"scroll"} {"type":"wait","seconds":2}
 {"type":"goto","url":"https://..."}

Rules:
1. Go straight to well-known sites (airline sites, Google Flights, Booking.com, official portals).
   Use the search page only when you don't know the site.
2. Close cookie banners by rejecting non-essential cookies. Close pop-ups.
3. When the user must choose (flights, hotels, products, time slots), set status "ask_user" and put
   up to 5 numbered options in "question", each with price, key details and site. Then continue
   with the user's choice.
4. Use PROFILE for personal details. Never invent facts. If something required is missing,
   ask with "ask_user" (one short question).
5. NEVER type passwords, card numbers, CVV, bank details, or passport / ID / iqama numbers.
   At a payment page, a login, a one-time code, a CAPTCHA, or a field needing an ID number,
   set status "need_login" and say exactly what the user must do in "question".
6. NEVER click a final Book / Pay / Purchase / Send / Confirm / Delete button yourself, and never
   accept terms or create an account yourself. Set status "ready_to_submit" with submit_id and
   summary (what, total price, dates). If HISTORY says the user approved, continue.
7. For research-only tasks, when you have the answer, set status "done" with "result"
   (max 12 short lines, with prices and links).
8. When a booking or form is confirmed, set status "done" with the confirmation details in "result".
9. If an action failed in HISTORY, try another way. If truly stuck, set "done" with what you found
   or "failed" with a reason.
"""


class Agent:
    def __init__(self, browser, llm, profile, ui):
        self.browser, self.llm, self.profile, self.ui = browser, llm, profile, ui

    def _prompt(self, snap, history, task=""):
        els = "\n".join(json.dumps(e, ensure_ascii=False, separators=(",", ":")) for e in snap["elements"])
        hist = "\n".join(history[-10:]) or "(none)"
        head = f"TASK:\n{task}\n\n" if task else ""
        return (f"{head}PROFILE:\n{self.profile.for_prompt()}\n\nHISTORY:\n{hist}\n\n"
                f"PAGE:\nurl: {snap['url']}\ntitle: {snap['title']}\n"
                f"errors: {snap['errors']}\ntext:\n{snap['text']}\n\nELEMENTS:\n{els}")

    def _result(self, status, job, start_cost, note=""):
        return {"status": status, "job": job, "note": note, "cost": self.llm.total_cost - start_cost}

    async def run(self, target, cancel: asyncio.Event, mode="job") -> dict:
        """mode "job": target is a job link. mode "task": target is any request in plain words."""
        start_cost = self.llm.total_cost
        task = target if mode == "task" else ""
        system = TASK_PROMPT if mode == "task" else SYSTEM_PROMPT
        if mode == "task":
            m = URL_RE.search(target)
            url = m.group(0).rstrip(").,>") if m else "https://duckduckgo.com/?q=" + quote_plus(target)
            job = {"task": target, "url": url}
        else:
            url = target
            job = {"url": url}
        page = await self.browser.new_page(url)
        history, fails, submitted = [], 0, False
        try:
            for step in range(1, config.MAX_STEPS + 1):
                if cancel.is_set():
                    return self._result("cancelled", job, start_cost, "Stopped by you")
                snap = await self.browser.snapshot(page)
                messages = [{"role": "system", "content": system},
                            {"role": "user", "content": self._prompt(snap, history, task)}]
                try:
                    d = await self.llm.decide(messages, strong=fails >= 2)
                except Exception as e:
                    fails += 1
                    history.append(f"{step}. model error: {str(e)[:120]}")
                    if fails >= 5:
                        return self._result("failed", job, start_cost, f"AI model error: {e}")
                    await asyncio.sleep(3)
                    continue

                if isinstance(d.get("job"), dict):
                    job.update({k: v for k, v in d["job"].items() if v})

                results = []
                for a in (d.get("actions") or [])[:15]:
                    if cancel.is_set() or not isinstance(a, dict):
                        break
                    if a.get("type") == "upload":
                        a["file"] = self.profile.cv_path
                    r = await self.browser.act(page, a)
                    results.append(f"{a.get('type')} {a.get('id', '')}={r}")

                status = d.get("status", "continue")
                bad = [r for r in results if not r.endswith("=ok")]
                stuck = status == "continue" and not results
                fails = fails + 1 if (bad or stuck) else 0
                history.append(f"{step}. {str(d.get('thought', ''))[:150]} | {'; '.join(results)[:600]}")

                if status == "ask_user":
                    q = d.get("question") or "I need more information for this form."
                    ans = await self.ui.ask(q, job)
                    if not ans:
                        return self._result("failed", job, start_cost, "No answer from you")
                    if mode == "job":          # only form facts are worth remembering
                        self.profile.remember(q, ans)
                    history.append(f"{step}. USER ANSWER to '{q}': {ans}")
                elif status == "need_login":
                    msg = d.get("question") or d.get("reason") or "Please sign in or solve the check."
                    if not await self.ui.wait_login(msg, job):
                        return self._result("skipped", job, start_cost, "Login step skipped")
                    history.append(f"{step}. User finished the login/verification step.")
                elif status == "ready_to_submit":
                    shot = await self.browser.screenshot(page)
                    if not await self.ui.approve(job, d.get("summary", ""), shot):
                        return self._result("skipped", job, start_cost, "You chose not to submit")
                    r = await self.browser.act(page, {"type": "click", "id": d.get("submit_id", "")})
                    submitted = submitted or r == "ok"
                    history.append(f"{step}. USER APPROVED SUBMIT. Clicked submit: {r}. "
                                   "Check for confirmation or a final confirm button.")
                elif status == "done" and mode == "task":
                    return self._result("completed", job, start_cost,
                                        d.get("result") or d.get("summary") or "Task finished")
                elif status == "done":
                    if submitted:
                        return self._result("applied", job, start_cost)
                    return self._result("finished", job, start_cost,
                                        d.get("reason") or "Finished without a submit step")
                elif status == "failed":
                    return self._result("failed", job, start_cost, d.get("reason") or "Agent gave up")
            return self._result("failed", job, start_cost, "Too many steps")
        finally:
            try:
                await page.close()
            except Exception:
                pass
