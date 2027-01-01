# Muse-style Job Agent

A personal AI agent that runs 24/7 on your own server. Send it a job link on Telegram.
It opens the page in a real Chrome on the server, fills the application from your profile,
uploads your CV, then asks your approval before submitting. It keeps working while your phone
and laptop are off.

```
📱 Telegram  →  ☁️ Server (Chrome + AI)  →  🌐 Job site  →  ✅ Result back on Telegram
```

## What you need (cheapest setup)

| Item | Option | Cost |
|---|---|---|
| Server | Oracle Cloud Always Free (Ubuntu, ARM), or any 4 GB Ubuntu VPS | $0 / ~$5–10 a month |
| AI model | DeepSeek V4.1 Flash API (main) | ~$0.03–0.05 per form |
| Backup model | Claude Haiku 5.5 (optional, only when stuck) | a few cents |
| Free testing | Gemini free tier (see `.env.example`) | $0 |
| Remote control | Telegram bot | free |

## Install (about 15 minutes)

1. **Make a Telegram bot:** in Telegram, open @BotFather → `/newbot` → copy the token.
2. **Get an API key:** sign up at DeepSeek's API platform and add a few dollars of credit
   (or use a free Gemini key from Google AI Studio for testing).
3. **Copy this folder to the server** and run:
   ```bash
   unzip muse-agent.zip && cd muse-agent
   sudo bash setup.sh
   ```
4. **Fill in settings:** `sudo nano /opt/muse-agent/.env` (token, API key, live view URL).
5. **Fill in your data:** `sudo nano /opt/muse-agent/profile.json`. Replace every `FILL_ME`.
6. `sudo systemctl restart muse-agent`, send `/start` to your bot, copy the chat ID it replies
   with into `.env` as `ALLOWED_CHAT_ID`, and restart again. Now only you can control it.
7. **Send your CV PDF** to the bot.

## Using it

- Send one or many job links → they're queued and done one by one.
- ❓ If a required field isn't in your profile, it asks you. Your answer is saved to
  `learned_answers`, so it won't ask again.
- 🔐 If a login, code or CAPTCHA appears, it sends the live view link. Open it on your phone,
  do that step, tap **Done**.
- 📝 Before submitting, it sends a screenshot and summary. Tap **Submit** or **Skip**.
- ✅ Applied jobs are logged. `/jobs` shows recent ones, `/export` sends a CSV.

### General tasks (flights, research, bookings, forms)

Send any request in plain words (3+ words), or use `/task`:

- `cheapest flight Dammam to Lahore on 20 Jan, 1 adult, under SAR 1,500`
- `find 3 hotels in Riyadh near KAFD for 2 nights from 10 Jan, under SAR 500/night`
- `compare prices for a Fluke 87V multimeter on Amazon.sa and Noon`
- `book a car service appointment at <site link> next Saturday morning`

How it behaves:
- Sends you up to 5 options to choose from. Reply with the number.
- Fills your details from `profile.json`.
- **Never pays, never types card, passport or ID numbers.** At payment it sends the live view,
  you pay yourself, then tap Done and it checks the confirmation.
- Asks approval before any final Book / Pay / Send / Confirm button.
- `/tasks` shows recent tasks and results.

**Tip:** sign in to LinkedIn, Bayt, GulfTalent and so on once through the live view.
The server's Chrome remembers the logins.

## Files

| File | What it does |
|---|---|
| `bot.py` | Telegram control, job queue (start here) |
| `agent.py` | The agent loop and the AI instructions |
| `browser.py` | Controls Chrome: reads forms, types, clicks, uploads |
| `llm.py` | Calls the AI model, switches to the backup when stuck, tracks cost |
| `profile.json` | Your applicant data |
| `tracker.py` | SQLite log of applied jobs |
| `setup.sh` | Server installer and 24/7 services |

## Test on your laptop first (optional)

```bash
pip install -r requirements.txt
python -m playwright install chromium
cp .env.example .env    # fill in token and key
python bot.py           # Chrome opens on your screen so you can watch it work
```

## Good to know

- The live view uses plain HTTP with a password. For more safety, put it behind a
  Cloudflare Tunnel or open it through an SSH tunnel.
- Some sites block server IP addresses or ask for verification more often. Use the live view,
  or add a residential proxy later.
- LinkedIn's terms don't allow automated applying. Keeping your approval before Submit lowers
  the risk, but doesn't remove it.
- Logs: `sudo journalctl -u muse-agent -f`
