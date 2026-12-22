"""installer/system/vo_notify.py, which sends notifications through Apprise: it unpacks the bundle's wheels once, lists
the services as Valve Oil UI's form shows them, and keeps addresses' secrets out of what it says. A small stand-in for
Apprise in a wheel answers here; the form's shapes are Apprise 2.4.0's own."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "system/vo_notify.py"
SPEC = importlib.util.spec_from_file_location("vo_notify", SCRIPT)
vo_notify = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(vo_notify)

APPRISE = '''
import contextlib, io, logging

class NotifyBase:
    @staticmethod
    def parse_native_url(url): return None

class Target(NotifyBase):
    service_name, attachment_support = "ntfy", True
    def url(self, privacy=False): return "ntfys://t...c/?mode=private"

class NotificationManager:
    def __getitem__(self, schema): return Target

class LogCapture:
    def __init__(self, level): self.said = io.StringIO()
    def __enter__(self): Apprise.log = self.said; return self.said
    def __exit__(self, *_error): return False

class Apprise:
    log = None
    @staticmethod
    def instantiate(url, suppress_exceptions):
        return Target() if url.startswith("ntfys://") else None
    def details(self):
        return {"schemas": [%s]}
    def add(self, url): self.target = url; return True
    def notify(self, body, title, notify_type, attach):
        if "raises" in self.target: raise ValueError(f"no luck with {self.target}")
        if "refused" in self.target:
            print(f"2026-12-22 10:00:00,000 - WARNING - Failed to reach {self.target}", file=self.log)
            return False
        return True
'''


def token(name: str, kind: str = "string", **more) -> dict:
    return {"name": name, "type": kind, **more}


NTFY = {"service_name": "ntfy", "setup_url": "https://appriseit.com/services/ntfy/", "service_url": "https://ntfy.sh/",
        "protocols": ["ntfy"], "secure_protocols": ["ntfys"], "attachment_support": True,
        "details": {"templates": ["{schema}://{topic}", "{schema}://{host}/{targets}", "{schema}://{host}:{port}/{targets}",
                                  "{schema}://{user}:{password}@{host}/{targets}"],
                    "tokens": {"schema": token("Schema", "choice:string"), "host": token("Hostname"),
                               "port": token("Port", "int"), "user": token("Username"),
                               "password": token("Password"), "topic": token("Topic"),
                               "targets": token("Targets", "list:string", group=["topic"])}}}


class ServicesFormTests(unittest.TestCase):
    def test_a_service_lists_its_fields_and_the_addresses_they_make(self) -> None:
        entry = vo_notify.service(NTFY)
        self.assertEqual((entry["id"], entry["plain"], entry["name"], entry["photo"]), ("ntfys", "ntfy", "ntfy", True))
        # One topic and a list of topics are one field, and a port goes with the host.
        self.assertEqual(sorted(entry["formats"], key=len),
                         ["{schema}://{targets}", "{schema}://{host}/{targets}",
                          "{schema}://{user}:{password}@{host}/{targets}"])
        fields = {field["id"]: field for field in entry["fields"]}
        self.assertEqual(set(fields), {"host", "user", "password", "targets"})
        self.assertEqual((fields["targets"]["name"], fields["targets"]["list"]), ("Topic", True))
        self.assertEqual([name for name, field in fields.items() if field["required"]], ["targets"])

    def test_services_that_show_a_message_on_the_printer_itself_are_left_out(self) -> None:
        self.assertIsNone(vo_notify.service({**NTFY, "protocols": ["syslog"], "secure_protocols": None}))

    def test_a_webhooks_path_is_masked_like_a_token(self) -> None:
        self.assertEqual(vo_notify.masked("jsons://user:****@example.com:8123/api/webhook/abcdef123456/?method=POST"),
                         "jsons://user:****@example.com:8123/api/webhook/a...6/")
        self.assertEqual(vo_notify.masked("discord://1...9/a...Q/"), "discord://1...9/a...Q/")
        self.assertEqual(vo_notify.masked("ntfys://garage-topic"), "ntfys://g...c")
        self.assertEqual(vo_notify.masked("gotifys://gotify.example.com/A...z/"), "gotifys://gotify.example.com/A...z/")

    def test_a_reason_has_no_secrets_and_no_log_prefix(self) -> None:
        said = "2026-12-22 10:00:00,000 - WARNING - Failed to post to https://host/abcdef123456: 401\n"
        self.assertEqual(vo_notify.reason(said, "tgram://abcdef123456/99"), "Failed to post to https://host/…: 401")
        self.assertEqual(vo_notify.reason("", "ntfy://topic"), "")


class HelperRunTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(prefix="vo-notify-")
        self.addCleanup(folder.cleanup)
        self.wheels, self.cache = Path(folder.name) / "wheels", Path(folder.name) / "cache/notify"
        self.wheels.mkdir()
        self.wheel("apprise-2.4.0-py3-none-any.whl", APPRISE % repr(NTFY))

    def wheel(self, name: str, source: str) -> None:
        with zipfile.ZipFile(self.wheels / name, "w") as archive:
            archive.writestr("apprise/__init__.py", source + "\nfrom . import log as logging\n")
            archive.writestr("apprise/log.py", "WARNING = 30\n")

    def run_helper(self, job: str, given: dict | None = None, status: int = 0) -> dict:
        done = subprocess.run([sys.executable, "-I", str(SCRIPT), str(self.wheels), str(self.cache), job],
                              input=json.dumps(given), capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, status, done.stderr)
        return json.loads(done.stdout)

    def test_the_services_come_from_apprise_once(self) -> None:
        [entry] = self.run_helper("services")["services"]
        self.assertEqual((entry["id"], entry["link"]), ("ntfys", False))
        [folder] = self.cache.iterdir()
        kept = folder / "services.json"
        kept.write_text('{"services": []}')
        self.assertEqual(self.run_helper("services"), {"services": []})
        kept.write_text("")  # a power cut
        self.assertEqual(len(self.run_helper("services")["services"]), 1)

    def test_an_address_is_checked_and_shown_without_its_secrets(self) -> None:
        self.assertEqual(self.run_helper("check", {"url": "ntfys://topic-secret"}),
                         {"ok": True, "service": "ntfy", "photo": True, "address": "ntfys://t...c/"})
        self.assertEqual(self.run_helper("check", {"url": "nonsense"}),
                         {"ok": False, "error": "Apprise doesn't recognize this address."})

    def test_each_message_has_a_result_of_its_own(self) -> None:
        def message(number: int, url: str) -> dict:
            return {"id": number, "url": url, "title": "Title", "body": "Body", "kind": "info", "photo": None}

        sent = self.run_helper("send", {"messages": [message(0, "ntfys://refused-secret"),
                                                     message(1, "ntfys://raises-secret"), message(2, "ntfys://topic")]})
        self.assertEqual([result["ok"] for result in sent["results"]], [False, False, True])
        self.assertNotIn("secret", json.dumps(sent))
        self.assertTrue(sent["results"][0]["error"].startswith("Failed to reach"))

    def test_the_wheels_are_unpacked_again_when_they_change_or_a_file_was_cut_short(self) -> None:
        self.run_helper("services")
        [folder] = self.cache.iterdir()
        (folder / "apprise/__init__.py").write_text("")
        self.assertTrue(self.run_helper("check", {"url": "ntfys://topic"})["ok"])
        self.wheel("apprise-2.5.0-py3-none-any.whl", APPRISE % repr(NTFY))
        (self.wheels / "apprise-2.4.0-py3-none-any.whl").unlink()
        self.assertTrue(self.run_helper("check", {"url": "ntfys://topic"})["ok"])
        [newer] = self.cache.iterdir()
        self.assertNotEqual(newer, folder)
        # An update is swapping the bundle.
        (self.wheels / "apprise-2.5.0-py3-none-any.whl").unlink()
        self.assertTrue(self.run_helper("check", {"url": "ntfys://topic"})["ok"])

    def test_missing_wheels_are_said(self) -> None:
        (self.wheels / "apprise-2.4.0-py3-none-any.whl").unlink()
        self.assertIn("Install Valve Oil again", self.run_helper("services", status=1)["error"])


if __name__ == "__main__":
    unittest.main()
