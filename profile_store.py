"""Your applicant profile. The agent also saves new answers here, so it learns."""
import json

import config


class Profile:
    def __init__(self):
        self.path = config.PROFILE_PATH
        if not self.path.exists():
            self.path.write_text((config.BASE / "profile.example.json").read_text(encoding="utf-8"), encoding="utf-8")
        self.data = json.loads(self.path.read_text(encoding="utf-8"))

    def save(self):
        self.path.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")

    def remember(self, question: str, answer: str):
        self.data.setdefault("learned_answers", {})[question[:200]] = answer
        self.save()

    @property
    def cv_path(self) -> str:
        return self.data.get("cv_path") or str(config.DATA_DIR / "cv.pdf")

    def for_prompt(self) -> str:
        d = {k: v for k, v in self.data.items() if k != "cv_path"}
        return json.dumps(d, ensure_ascii=False, separators=(",", ":"))
