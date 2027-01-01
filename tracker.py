"""Logs applied jobs in a small SQLite database."""
import csv
import io
import sqlite3
import time

import config


class Tracker:
    def __init__(self):
        self.db = sqlite3.connect(config.DB_PATH)
        self.db.execute("""CREATE TABLE IF NOT EXISTS applications(
            id INTEGER PRIMARY KEY, applied_at TEXT, title TEXT, company TEXT,
            url TEXT, cost REAL, status TEXT DEFAULT 'Applied')""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS tasks(
            id INTEGER PRIMARY KEY, done_at TEXT, task TEXT, status TEXT, result TEXT, cost REAL)""")
        self.db.commit()

    def add_task(self, task, status, result, cost):
        self.db.execute("INSERT INTO tasks(done_at,task,status,result,cost) VALUES(?,?,?,?,?)",
                        (time.strftime("%Y-%m-%d %H:%M"), task, status, result, round(cost, 5)))
        self.db.commit()

    def recent_tasks(self, n=10):
        return self.db.execute(
            "SELECT done_at,status,task FROM tasks ORDER BY id DESC LIMIT ?", (n,)).fetchall()

    def add(self, url, title, company, cost):
        self.db.execute(
            "INSERT INTO applications(applied_at,title,company,url,cost) VALUES(?,?,?,?,?)",
            (time.strftime("%Y-%m-%d %H:%M"), title or "", company or "", url, round(cost, 5)))
        self.db.commit()

    def recent(self, n=10):
        return self.db.execute(
            "SELECT applied_at,title,company,url FROM applications ORDER BY id DESC LIMIT ?",
            (n,)).fetchall()

    def stats(self):
        count, cost = self.db.execute(
            "SELECT COUNT(*), COALESCE(SUM(cost),0) FROM applications").fetchone()
        return count, cost

    def csv_bytes(self) -> bytes:
        rows = self.db.execute(
            "SELECT applied_at,title,company,url,status,cost FROM applications ORDER BY id").fetchall()
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["Applied at", "Title", "Company", "URL", "Status", "AI cost USD"])
        w.writerows(rows)
        return buf.getvalue().encode("utf-8")
