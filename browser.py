"""Controls the real Chrome on the server (Playwright). Logins are kept between runs."""
import asyncio
from pathlib import Path

from playwright.async_api import async_playwright

import config

# Runs inside every frame of the page. Tags each form element with an id the AI can use.
SNAPSHOT_JS = r"""
(prefix) => {
  document.querySelectorAll('[data-agent-id^="' + prefix + '-"]').forEach(e => e.removeAttribute('data-agent-id'));
  const out = []; let n = 0;
  const txt = s => (s || '').replace(/\s+/g, ' ').trim().slice(0, 120);
  const vis = el => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const labelOf = el => {
    let t = '';
    if (el.id) { const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]'); if (l) t = l.innerText; }
    if (!t && el.getAttribute('aria-labelledby'))
      t = el.getAttribute('aria-labelledby').split(' ').map(i => (document.getElementById(i) || {}).innerText || '').join(' ');
    if (!t) t = el.getAttribute('aria-label') || '';
    if (!t) { const l = el.closest('label'); if (l) t = l.innerText; }
    if (!t) t = el.placeholder || '';
    if (!t) { const p = el.closest('fieldset,li,td,div'); if (p) t = p.innerText; }
    if (!t) t = el.name || el.title || '';
    return txt(t);
  };
  const sel = 'input,textarea,select,button,a[href],[role=button],[role=checkbox],[role=radio],' +
              '[role=combobox],[role=option],[role=switch],[contenteditable=true]';
  document.querySelectorAll(sel).forEach(el => {
    if (out.length >= 160) return;
    const type = (el.type || '').toLowerCase();
    const tag = el.tagName.toLowerCase();
    if (type === 'hidden') return;
    if (type !== 'file' && !vis(el)) return;
    if (tag === 'a' && !/apply|next|continue|submit|sign|log ?in|review|easy/i.test(el.innerText || '')) return;
    const id = prefix + '-' + (n++);
    el.setAttribute('data-agent-id', id);
    const e = { id, tag };
    if (type && tag === 'input') e.type = type;
    const role = el.getAttribute('role'); if (role) e.role = role;
    if (tag === 'button' || tag === 'a' || role === 'button' || role === 'option') e.text = txt(el.innerText || el.value);
    else e.label = labelOf(el);
    if (tag === 'select') {
      e.options = [...el.options].slice(0, 40).map(o => txt(o.text));
      e.value = txt(el.selectedOptions[0] && el.selectedOptions[0].text);
    } else if (type === 'checkbox' || type === 'radio') {
      e.checked = el.checked; if (el.value && el.value !== 'on') e.optValue = txt(el.value);
    } else if ((tag === 'input' || tag === 'textarea') && el.value) e.value = txt(el.value);
    if (el.required || el.getAttribute('aria-required') === 'true') e.required = true;
    if (el.disabled) e.disabled = true;
    out.push(e);
  });
  const errors = [...document.querySelectorAll('[role=alert],.error,.invalid-feedback,[aria-invalid=true]')]
    .map(e => txt(e.innerText || e.getAttribute('aria-label'))).filter(Boolean).slice(0, 10);
  return { elements: out, errors };
}
"""


class Browser:
    def __init__(self):
        self.pw = None
        self.ctx = None
        self.frames = []

    async def start(self):
        self.pw = await async_playwright().start()
        self.ctx = await self.pw.chromium.launch_persistent_context(
            str(config.BROWSER_DIR),
            headless=config.HEADLESS,
            viewport={"width": 1280, "height": 860},
            args=["--disable-blink-features=AutomationControlled", "--disable-dev-shm-usage"],
        )

    async def close(self):
        try:
            await self.ctx.close()
            await self.pw.stop()
        except Exception:
            pass

    async def restart(self):
        await self.close()
        await self.start()

    async def new_page(self, url):
        page = await self.ctx.new_page()
        await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        await self._settle(page)
        return page

    async def _settle(self, page):
        try:
            await page.wait_for_load_state("networkidle", timeout=5000)
        except Exception:
            pass
        await asyncio.sleep(0.7)

    async def snapshot(self, page) -> dict:
        self.frames = list(page.frames)
        elements, errors = [], []
        for i, f in enumerate(self.frames):
            try:
                r = await f.evaluate(SNAPSHOT_JS, f"f{i}")
                elements += r["elements"]
                errors += r["errors"]
            except Exception:
                continue
        try:
            text = await page.evaluate("() => document.body ? document.body.innerText.slice(0, 2500) : ''")
        except Exception:
            text = ""
        return {"url": page.url, "title": await page.title(), "text": text,
                "elements": elements[:160], "errors": errors[:10]}

    def _loc(self, eid):
        try:
            fi = int(eid.split("-")[0][1:])
            return self.frames[fi].locator(f'[data-agent-id="{eid}"]').first
        except Exception:
            return None

    async def act(self, page, a: dict) -> str:
        t = a.get("type")
        eid = str(a.get("id", ""))
        try:
            if t in ("fill", "select", "check", "click", "upload"):
                loc = self._loc(eid)
                if loc is None:
                    return "unknown id"
                if t == "fill":
                    v = str(a.get("value", ""))
                    try:
                        await loc.fill(v, timeout=5000)
                    except Exception:
                        await loc.click(timeout=5000)
                        await page.keyboard.press("Control+A")
                        await page.keyboard.type(v, delay=20)
                elif t == "select":
                    v = str(a.get("value", ""))
                    tag = await loc.evaluate("e => e.tagName.toLowerCase()")
                    if tag == "select":
                        idx = await loc.evaluate(
                            """(e, v) => { v = v.toLowerCase(); const o = [...e.options];
                               let i = o.findIndex(x => x.text.trim().toLowerCase() === v);
                               if (i < 0) i = o.findIndex(x => x.text.toLowerCase().includes(v));
                               return i; }""", v)
                        if idx < 0:
                            return "option not found"
                        await loc.select_option(index=idx, timeout=5000)
                    else:  # custom dropdown: open it, then pick the option
                        await loc.click(timeout=5000)
                        await asyncio.sleep(0.6)
                        opt = page.get_by_role("option", name=v)
                        if await opt.count() == 0:
                            opt = page.get_by_text(v, exact=False)
                        await opt.first.click(timeout=5000)
                elif t == "check":
                    want = a.get("value", True) not in (False, "false", "no", "No", 0)
                    try:
                        await loc.set_checked(want, timeout=5000)
                    except Exception:
                        await loc.click(timeout=5000, force=True)
                elif t == "click":
                    await loc.click(timeout=8000)
                    await self._settle(page)
                elif t == "upload":
                    path = a.get("file", "")
                    if not Path(path).exists():
                        return "CV file missing - send your CV PDF to the bot"
                    await loc.set_input_files(path, timeout=10000)
                    await asyncio.sleep(1.5)
            elif t == "press":
                await page.keyboard.press(a.get("key", "Enter"))
                await self._settle(page)
            elif t == "scroll":
                await page.mouse.wheel(0, 800)
                await asyncio.sleep(0.5)
            elif t == "wait":
                await asyncio.sleep(min(float(a.get("seconds", 2)), 10))
            elif t == "goto":
                await page.goto(a["url"], wait_until="domcontentloaded", timeout=60000)
                await self._settle(page)
            else:
                return f"unknown action {t}"
            return "ok"
        except Exception as e:
            return "error: " + str(e).splitlines()[0][:150]

    async def screenshot(self, page) -> bytes:
        return await page.screenshot(type="jpeg", quality=60)
