"""In-memory service doubles only. No model, Docker, Git process or Gitea."""

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("smoke", Path(__file__).resolve().parents[1] / "scripts" / "smoke.py")
s = importlib.util.module_from_spec(spec)
spec.loader.exec_module(s)


def call(name, args=None):
    return {"function": {"name": name, "arguments": {} if args is None else args}}


def answer(names):
    return (
        {"role": "assistant", "tool_calls": [call(n) for n in names]}
        if names
        else {"role": "assistant", "content": s.pack(s.EXPECTED)}
    )


class Test(unittest.TestCase):
    def simulate(self, order, digest="ab" * 32):
        image = "sha256:" + "1" * 64
        cid = "2" * 64
        events = []

        def emit(event, **fields):
            events.append(dict(event=event, **fields))

        replies = iter(order + [[]])

        def ollama(path, payload=None):
            if path == "tags":
                return {"models": [{"name": s.MODEL, "digest": digest}]}
            if path == "show":
                return {"capabilities": ["tools"]}
            self.assertEqual(path, "chat")
            self.assertNotIn("SECRET_FIXTURE", s.pack(payload))
            names = next(replies)
            if not names:
                feedback = [json.loads(m["content"]) for m in payload["messages"] if m["role"] == "tool"]
                self.assertEqual(len(feedback), 3)
                self.assertEqual(feedback[0] | feedback[1] | feedback[2], s.EXPECTED)
            return {"model": s.MODEL, "done": True, "message": answer(names)}

        def docker(*args, **kw):
            if args[0] == "image":
                return '["/opt/forge/start.sh"]'
            if args[0] == "run":
                self.assertIn("--pull=never", args)
                self.assertEqual(args[args.index("--network") + 1], "none")
                return cid
            if args[0] == "container":
                return "true false none 0 1 " + image
            if args[0] == "rm":
                self.assertEqual(args[-1], cid)
                return cid
            self.assertEqual(args[0], "exec")
            if args[1] == "--workdir":
                self.assertEqual(args[:6], ("exec", "--workdir", "/", cid, "env", "-i"))
                self.assertIn("GIT_TERMINAL_PROMPT=0", args)
                self.assertIn("credential.helper=", args)
                self.assertIn("http.followRedirects=false", args)
                self.assertIn("/usr/bin/git", args)
                self.assertTrue(kw["raw"])
                self.assertEqual(
                    args[-5:],
                    (
                        "ls-remote",
                        "--exit-code",
                        "--refs",
                        "http://127.0.0.1:3000/scikit-learn/scikit-learn.git",
                        "refs/heads/main",
                    ),
                )
                return s.SHA + "\trefs/heads/main\n"
            if args[2] == "test":
                return ""
            self.assertEqual(args[2], "curl")
            self.assertTrue(args[-1].startswith("http://127.0.0.1:3000/"))
            raw = {
                "/api/healthz": {},
                s.API + "branches/main": {"name": "main", "commit": {"id": s.SHA}},
                s.API + "issues/16705": {
                    "title": "Support typing",
                    "number": 16705,
                    "state": "open",
                    "comments": 0,
                    "body": "SECRET_FIXTURE",
                },
            }[args[-1].split(":3000")[1]]
            return s.pack(raw) + "\n200"

        with patch.object(s, "docker", docker), patch.object(s, "ollama", ollama):
            s.live(SimpleNamespace(container=None, image=image, model_digest=digest), emit)
        self.assertNotIn("SECRET_FIXTURE", s.pack(events))
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p / "mock.json").write_text(s.pack(s.baseline()))

            def write():
                (p / "trace.jsonl").write_text("\n".join(map(s.pack, events)))

            write()
            s.verify(p, digest)
            if digest != "ab" * 32:
                self.assertRaises(s.Stop, s.verify, p, "ab" * 32)
            good = events.copy()
            for stage in (
                "selection",
                "git_execution_attempt",
                "git_execution_completed",
                "git_result",
                "tool_result_queued",
                "gitea_response",
                "final",
            ):
                events[:] = [e for e in good if e["event"] != stage]
                write()
                self.assertRaises(s.Stop, s.verify, p, digest)
            for stage, change in [
                ("git_execution_attempt", {"argv": ["git", "status"]}),
                ("git_execution_completed", {"exit_code": 1}),
                ("git_result", {"oid": "0" * 40}),
                ("selection", {"source": "scripted"}),
                ("ollama_request", {"returned_tools": []}),
                ("final", {"result": s.REST_EXPECTED}),
            ]:
                events[:] = [dict(e, **change) if e["event"] == stage else e for e in good]
                write()
                self.assertRaises(s.Stop, s.verify, p, digest)

    def test_custom_pin_and_trace(self):
        self.simulate([list(s.NAMES)], "a1" * 32)

    def test_pin_format(self):
        self.assertEqual(s.parse_digest("sha256:" + "AB" * 32), "ab" * 32)
        for bad in ("", "f" * 63, "f" * 65, "z" * 64, "sha1:" + "1" * 64, " " * 64):
            self.assertRaises(s.argparse.ArgumentTypeError, s.parse_digest, bad)

    def test_reject_mismatch_before_docker(self):
        good = {"name": s.MODEL, "digest": "sha256:" + "e" * 64}
        for models in (
            [],
            [good, good],
            [dict(good, name="other")],
            [dict(good, digest="f" * 64)],
            [dict(good, digest="short")],
        ):
            with (
                patch.object(s, "ollama", return_value={"models": models}) as api,
                patch.object(s, "docker") as docker,
            ):
                self.assertRaises(s.Stop, s.live, SimpleNamespace(model_digest="e" * 64), self.fail)
                api.assert_called_once_with("tags")
                docker.assert_not_called()

    def test_tag_change(self):
        with patch.object(s, "local_digest", side_effect=["a" * 64, "b" * 64]):
            s.check_pin("a" * 64)
            self.assertRaises(s.Stop, s.check_pin, "a" * 64)

    def test_parallel(self):
        self.simulate([list(s.NAMES)])

    def test_sequential_reverse(self):
        self.simulate([[s.GIT_TOOL], ["read_branch"], ["read_issue"]])

    def test_git_selected_last(self):
        self.simulate([list(s.PATHS), [s.GIT_TOOL]])

    def test_git_invalid_response(self):
        line = s.SHA + "\trefs/heads/main\n"
        for reply in (
            "",
            line * 2,
            line.replace("main", "other"),
            line.replace(s.SHA, "0" * 40),
            line + "extra",
            line.strip(),
            line.replace("\t", " "),
        ):
            seen = []
            with patch.object(s, "docker", return_value=reply):
                self.assertRaises(s.Stop, s.git_remote, "c", lambda e, seen=seen, **k: seen.append(e))
            self.assertEqual(seen, ["git_execution_attempt", "git_execution_completed"])

    def test_git_process_error(self):
        for exc in (
            s.Stop("private error"),
            s.subprocess.TimeoutExpired("command", 15),
        ):
            seen = []
            with patch.object(s, "docker", side_effect=exc), self.assertRaisesRegex(s.Stop, "no fallback"):
                s.git_remote("c", lambda e, seen=seen, **k: seen.append(e))
            self.assertEqual(seen, ["git_execution_attempt", "git_execution_failed"])

    def test_no_scripted_git_fallback(self):
        replies = iter([answer(list(s.PATHS)), answer([])])

        def read(path):
            if path.endswith("main"):
                return {"name": "main", "commit": {"id": s.SHA}}
            return {"number": 16705, "title": "Support typing", "state": "open", "comments": 0}

        with self.assertRaisesRegex(s.Stop, "Missing native"):
            s.loop(
                lambda _: next(replies),
                read,
                lambda *a, **k: None,
                "fixture",
                self.fail,
            )

    def test_mock_has_no_git(self):
        self.assertEqual(s.baseline()["git_executions"], 0)
        self.assertEqual(s.baseline()["selection"], "scripted")

    def test_denied(self):
        for calls in (
            [call("shell")],
            [call(s.GIT_TOOL, {"ref": "other"})],
            [call(s.GIT_TOOL, {"url": "other"})],
            [call(s.GIT_TOOL)] * 2,
            [call("read_issue", {"url": "invalid"})],
            [call("read_issue")] * 2,
            [],
        ):
            self.assertRaises(s.Stop, s.choose, calls, set())

    def test_wrong_commit(self):
        self.assertRaises(
            s.Stop,
            s.project,
            "read_branch",
            {"name": "main", "commit": {"id": "wrong"}},
        )

    def test_wrong_state(self):
        self.assertRaises(
            s.Stop,
            s.project,
            "read_issue",
            {"number": 16705, "title": "Support typing", "state": "closed", "comments": 0},
        )

    def test_no_tool(self):
        self.assertRaises(
            s.Stop,
            s.loop,
            lambda _: answer([]),
            self.fail,
            lambda *a, **k: None,
            "fixture",
        )

    def test_isolation_rejected(self):
        for fields in (
            "true false bridge 0 1 x",
            "true true none 0 1 x",
            "true false none 1 1 x",
            "true false none 0 1 x reject",
        ):
            with patch.object(s, "docker", return_value=fields):
                self.assertRaises(s.Stop, s.isolated, "x")

    def test_http_error(self):
        with patch.object(s, "docker", return_value="{}\n403"):
            self.assertRaises(s.Stop, s.get, "x", "/api/healthz")

    def test_mock_deterministic(self):
        self.assertEqual(s.pack(s.baseline()), s.pack(s.baseline()))


if __name__ == "__main__":
    unittest.main(verbosity=2)
