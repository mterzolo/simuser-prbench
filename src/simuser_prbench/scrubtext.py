"""Text rules for the scrub arm, using only the standard library.

The same file runs on the host (through `scrub.Scrubber`) and inside the task
images (through `templates/scrub/scrub_git.py`, which rewrites git history), so
threads and commit messages are scrubbed by identical rules
(docs/design/0001-scrub-arm.md).

* **Handles.** Known handles map to `user-<6 hex>`: `@mentions` outside code,
  and bare whole-word occurrences anywhere.
* **Issue/PR numbers** of the RFC's repository map to new numbers that are
  not any original number: `#N` (N >= 100) and `owner/repo#N` outside code,
  and GitHub issue/PR URLs, whose fragments are dropped.
* **Commit SHAs** (7-40 hex characters with at least one digit and one
  letter, and commit URLs) map to rewritten SHAs when the commit is known
  (`shas`), otherwise to a deterministic stand-in of the same length.
"""

from __future__ import annotations

import hashlib
import re

MIN_REF_NUMBER = 100
_CODE = re.compile(r"(```.*?(?:```|\Z)|~~~.*?(?:~~~|\Z)|`[^`\n]*`)", re.DOTALL)
_MENTION = re.compile(r"(?<![\w.@/-])@([A-Za-z0-9](?:[A-Za-z0-9-]{0,38})(?:\[bot\])?)")
_HASHREF = re.compile(r"(?<![\w&/#])#(\d+)\b")
_SHA = re.compile(r"(?<![\w/#.-])([0-9a-f]{7,40})(?![\w-])")
_COMMIT_PATH = re.compile(r"(/commits?/)([0-9a-f]{7,40})(?![\w-])")


def split_code(text: str) -> list[tuple[bool, str]]:
    """[(is_code, chunk), ...] covering `text`; code is fenced blocks and inline spans."""
    out, pos = [], 0
    for m in _CODE.finditer(text):
        if m.start() > pos:
            out.append((False, text[pos : m.start()]))
        out.append((True, m.group(0)))
        pos = m.end()
    if pos < len(text):
        out.append((False, text[pos:]))
    return out


def digest(*parts: str) -> int:
    return int.from_bytes(hashlib.sha256(":".join(parts).encode()).digest()[:8], "big")


def mentions(text: str) -> set[str]:
    out: set[str] = set()
    for is_code, chunk in split_code(text or ""):
        if not is_code:
            out.update(_MENTION.findall(chunk))
    return out


def _looks_like_sha(s: str) -> bool:
    return any(c.isdigit() for c in s) and any(c.isalpha() for c in s)


class TextScrubber:
    def __init__(self, rfc_id: str, repo: str, handles=None, numbers=None, shas=None):
        self.rfc_id = rfc_id
        self.repo = repo
        self.handles: dict[str, str] = dict(handles or {})  # lower(original) -> alias
        self.numbers: dict[int, int] = dict(numbers or {})  # original -> new
        self.shas: dict[str, str] = dict(shas or {})  # original full SHA -> rewritten full SHA
        self._compile()

    # ---------------------------------------------------------------- serialisation
    def to_json(self) -> dict:
        return {
            "rfc_id": self.rfc_id,
            "repo": self.repo,
            "handles": dict(sorted(self.handles.items())),
            "numbers": {str(k): v for k, v in sorted(self.numbers.items())},
        }

    @classmethod
    def from_json(cls, data: dict) -> TextScrubber:
        numbers = {int(k): v for k, v in data["numbers"].items()}
        return cls(data["rfc_id"], data["repo"], data["handles"], numbers)

    # ---------------------------------------------------------------- assignment
    def add_handles(self, logins) -> None:
        owner, name = (p.lower() for p in self.repo.split("/"))
        for login in sorted(logins, key=str.lower):
            key = login.lower()
            if key in (owner, name) or key in self.handles:
                continue
            taken = set(self.handles.values())
            for salt in range(100):
                alias = f"user-{digest(self.rfc_id, key, str(salt)) % 16**6:06x}"
                if alias not in taken:
                    self.handles[key] = alias
                    break
            else:
                raise RuntimeError(f"no free alias for {login}")
        self._compile()

    def add_numbers(self, refs) -> None:
        """Map each new reference to a number that is neither an original nor already used."""
        refs = set(refs) - set(self.numbers)
        hi = max([*refs, *self.numbers, 9999])
        used = refs | set(self.numbers) | set(self.numbers.values())
        for n in sorted(refs):
            for salt in range(1000):
                new = 1000 + digest(self.rfc_id, str(n), str(salt)) % (hi - 1000 + 1)
                if new not in used:
                    used.add(new)
                    self.numbers[n] = new
                    break
            else:
                raise RuntimeError(f"no free number for #{n}")

    def refs_in(self, text: str) -> set[int]:
        out: set[int] = set()
        for is_code, chunk in split_code(text or ""):
            if is_code:
                continue
            out.update(int(m.group(2)) for m in self._url_re.finditer(chunk))
            out.update(int(n) for n in self._repo_ref_re.findall(chunk))
            out.update(int(n) for n in _HASHREF.findall(chunk) if int(n) >= MIN_REF_NUMBER)
        return out

    # ---------------------------------------------------------------- patterns
    def _compile(self) -> None:
        repo = re.escape(self.repo)
        self._url_re = re.compile(rf"https?://github\.com/{repo}/(issues|pull)/(\d+)[^\s)\]>\"'`]*", re.IGNORECASE)
        self._repo_ref_re = re.compile(rf"(?<![\w/.-]){repo}#(\d+)\b", re.IGNORECASE)
        names = sorted((h for h in self.handles if len(h) >= 3), key=len, reverse=True)
        self._bare_re = (
            re.compile(r"(?<![\w-])(" + "|".join(re.escape(h) for h in names) + r")(?![\w-])", re.IGNORECASE)
            if names
            else None
        )

    # ---------------------------------------------------------------- mapping
    def handle(self, login):
        if login is None:
            return None
        return self.handles.get(login.lower(), login)

    def number(self, n: int) -> int:
        return self.numbers.get(n, n)

    def sha(self, s: str) -> str:
        low = s.lower()
        if low in self.shas:
            return self.shas[low][: len(s)]
        known = [new for old, new in self.shas.items() if old.startswith(low)]
        if len(known) == 1:
            return known[0][: len(s)]
        return hashlib.sha256(f"{self.rfc_id}:sha:{low}".encode()).hexdigest()[: len(s)]

    def text(self, text):
        if not text:
            return text
        out = []
        for is_code, chunk in split_code(text):
            if not is_code:
                chunk = self._url_re.sub(
                    lambda m: f"https://github.com/{self.repo}/{m.group(1)}/{self.number(int(m.group(2)))}", chunk
                )
                chunk = self._repo_ref_re.sub(lambda m: f"{self.repo}#{self.number(int(m.group(1)))}", chunk)
                chunk = _HASHREF.sub(
                    lambda m: f"#{self.number(int(m.group(1)))}" if int(m.group(1)) >= MIN_REF_NUMBER else m.group(0),
                    chunk,
                )
                chunk = _MENTION.sub(lambda m: "@" + self.handle(m.group(1)), chunk)
            chunk = _COMMIT_PATH.sub(lambda m: m.group(1) + self.sha(m.group(2)), chunk)
            chunk = _SHA.sub(lambda m: self.sha(m.group(1)) if _looks_like_sha(m.group(1)) else m.group(0), chunk)
            if self._bare_re is not None:
                chunk = self._bare_re.sub(lambda m: self.handles[m.group(1).lower()], chunk)
            out.append(chunk)
        return "".join(out)

    # ---------------------------------------------------------------- audit
    def residue(self, text: str) -> list[str]:
        """Original handles or issue/PR references still present in `text`."""
        found = []
        if self._bare_re is not None:
            found += [f"handle {m.group(1)}" for m in self._bare_re.finditer(text)]
        originals = set(self.numbers)
        for is_code, chunk in split_code(text):
            if is_code:
                continue
            nums = [int(m.group(2)) for m in self._url_re.finditer(chunk)]
            nums += [int(n) for n in self._repo_ref_re.findall(chunk)]
            nums += [int(n) for n in _HASHREF.findall(chunk)]
            found += [f"#{n}" for n in nums if n in originals]
        return found
