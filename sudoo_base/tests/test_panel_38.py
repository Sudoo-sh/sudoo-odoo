# Part of Sudoo.sh. Proprietary: see the LICENSE file for full copyright and licensing details.
"""Panel 3.8 and a connected app: the stage, automatic updates and paused states the panel reports, the actions the
instances scope refuses (production), a request that waits for capacity, and the link the panel returns.

The panel is replaced by a recording fake, so no network is used.
"""

from datetime import timedelta
from unittest.mock import MagicMock, patch

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, new_test_user, tagged

from ..services.panel_client import PanelClient, PanelError

LINK = "https://main-acme.example.org"  # an address under the owner's own domain, as the panel returns it


class Panel:
    """A fake panel: records every call and answers from `answers` (path -> data, or an exception to raise)."""

    def __init__(self):
        """Start with no call made and the answers a 3.8 panel gives."""
        self.calls = []
        self.answers = {"/versions": [{"version": "20.0", "enterprise": False}]}

    def __call__(self, client, method, path, params=None, body=None, idempotency_key=None, with_meta=False):
        """Record the call and answer it."""
        self.calls.append((method, path, body))
        key = f"{method} {path}"
        answer = self.answers.get(key, self.answers.get(path))
        if isinstance(answer, Exception):
            raise answer
        if answer is None and method == "POST" and "/actions/" in path:
            answer = {"id": "job-" + path.rsplit("/", 1)[1]}
        if answer is None and method == "POST" and path == "/instances":
            answer = {"id": "job-create", "instance": "sales-demo"}
        if answer is None and method == "GET" and path == "/instances":
            answer = []
        return (answer, {}) if with_meta else answer

    def paths(self):
        """The paths called so far."""
        return [path for _method, path, _body in self.calls]


def listed(name="sales-demo", **values):
    """An instance as GET /instances lists it on panel 3.8."""
    data = {
        "name": name,
        "status": "online",
        "stage": "development",
        "url": LINK,
        "odoo": {"version": "20.0", "edition": "community"},
        "source": "repository",
        "git": {"repository": "https://github.com/acme/sales", "branch": "main"},
        "settings": {"auto_update": True, "auto_upgrade": False, "auto_pause": True, "delete_after_days": 14},
        "created_at": "2026-12-01T09:30:00Z",
        "created_by": "api:odoo",
    }
    data.update(values)
    return data


@tagged("post_install", "-at_install")
class TestPanel38(TransactionCase):
    """The app against what panel 3.8 answers and refuses."""

    @classmethod
    def setUpClass(cls):
        """One panel record, its version list and a Sudoo.sh user."""
        super().setUpClass()
        cls.env["res.lang"]._activate_lang("en_US")
        cls.env = cls.env(context=dict(cls.env.context, lang="en_US"))
        cls.panel = Panel()
        cls.server = cls.env["sudoo.server"].create(
            {"name": "Panel", "url": "https://panel.example.com", "token": "t", "secret": "s"}
        )
        with cls.faked():
            cls.server._refresh_versions()
        cls.user = new_test_user(cls.env, login="seller38", groups="sudoo_base.group_sudoo_user", lang="en_US")

    @classmethod
    def faked(cls):
        """The panel client patched with this class's fake panel."""
        return patch.object(
            PanelClient, "request", side_effect=lambda self, *a, **k: cls.panel(self, *a, **k), autospec=True
        )

    def setUp(self):
        """A fresh call record and a fresh instance for each test."""
        super().setUp()
        self.panel.calls.clear()
        self.panel.answers = {"/versions": [{"version": "20.0", "enterprise": False}]}
        self.instance = self.env["sudoo.instance"].create(
            {"name": "sales-demo", "server_id": self.server.id, "status": "online"}
        )

    def test_creation_line_is_a_whole_sentence(self):
        """The chatter's creation line is one sentence (not "<model> created"), so the Arabic file can translate it."""
        self.assertEqual(self.instance._creation_message(), "Sudoo.sh instance created")

    def test_arabic_file_entries_all_load(self):
        """Every entry of ar.po carries a source location; Odoo skips an entry without one (its text stays English)."""
        import polib

        from odoo.tools import file_path

        entries = polib.pofile(file_path("sudoo_base/i18n/ar.po"))
        self.assertFalse([entry.msgid for entry in entries if entry.msgid and not entry.occurrences])
        translated = {entry.msgid for entry in entries if entry.msgstr}
        for source in ("Stage", "Development", "Automatic Odoo updates", "Status Note", "Sudoo.sh instance created"):
            self.assertIn(source, translated)

    def sync(self, *data):
        """Sync the panel's list of instances."""
        self.panel.answers["/instances"] = list(data)
        with self.faked():
            self.env["sudoo.instance"]._sync_servers(self.server)

    # ------------------------------------------------------------------ what the panel reports

    def test_stage_automatic_updates_and_link_come_from_the_panel(self):
        """The stage, the automatic-update switch and the address are copied as the panel returns them."""
        self.sync(listed())
        self.assertEqual(
            (self.instance.stage, self.instance.auto_update, self.instance.url), ("development", True, LINK)
        )
        self.assertEqual(self.instance.action_open()["url"], LINK)  # the Open button uses that address, as is
        self.sync(listed(stage="staging", settings={"auto_update": False, "delete_after_days": 14}))
        self.assertEqual((self.instance.stage, self.instance.auto_update), ("staging", False))
        self.sync(listed(stage="something-new"))
        self.assertFalse(self.instance.stage)

    def test_status_notes(self):
        """Paused, waking up and stopped at the end of the lifetime are explained; online has no note."""
        self.sync(listed(status="paused"))
        self.assertIn("wakes up by itself", self.instance.status_note)
        self.sync(listed(status="starting"))
        self.assertIn("Waking up", self.instance.status_note)
        self.sync(listed(status="stopped", expired_at="2026-12-02T00:00:00Z"))
        self.assertIn("end of its lifetime", self.instance.status_note)
        self.sync(listed())
        self.assertFalse(self.instance.status_note)

    def test_no_call_reads_a_password(self):
        """Nothing the app does asks the panel for credentials, and no field holds one."""
        self.sync(listed())
        with self.faked():
            self.instance.action_pause()
            self.instance.action_start()
            self.instance.action_restart()
            self.instance.action_backup()
            self.instance.action_extend()
        self.assertFalse([path for path in self.panel.paths() if "credential" in path or "password" in path])
        self.assertFalse([name for name in self.env["sudoo.instance"]._fields if "password" in name])

    # ------------------------------------------------------------------ what a connected app is refused

    def test_production_is_left_to_the_panel(self):
        """Pausing, deleting and giving more time to production are refused here, before the panel is asked."""
        self.sync(listed(stage="production", settings={"delete_after_days": 0}))
        with self.faked():
            for action in (self.instance.action_pause, self.instance.action_delete, self.instance.action_extend):
                with self.assertRaisesRegex(UserError, "production instance"):
                    action()
        self.assertEqual(self.panel.calls[1:], [])  # only the sync's list call
        with self.faked():
            self.instance.action_restart()  # the panel allows these for production
            self.instance.action_backup()
        self.assertEqual(len(self.panel.calls), 3)

    def test_closed_record_never_pauses_production(self):
        """The scheduled pause skips a production instance, so it does not ask the panel again every hour; a
        development instance of the same closed record is paused."""
        self.server.pause_after_closed_days = 1
        record = MagicMock()
        record._sudoo_is_closed.return_value = True
        self.instance.write(
            {"res_model": "res.partner", "res_id": 1, "record_closed_at": fields.Datetime.now() - timedelta(days=3)}
        )
        for stage, paused in (("production", False), ("development", True)):
            self.sync(listed(stage=stage, settings={"delete_after_days": 0}))
            self.panel.calls.clear()
            with self.faked(), patch.object(type(self.instance), "_linked_record", return_value=record):
                self.env["sudoo.instance"]._cron_record_lifecycle()
            self.assertEqual(any(path.endswith("/pause") for path in self.panel.paths()), paused, stage)

    def test_more_time_refused_by_the_panel_is_explained(self):
        """The panel limits how often a connected app may extend: the refusal is a plain message, nothing changes."""
        self.sync(listed())
        self.panel.answers["PATCH /instances/sales-demo"] = PanelError(
            "refused", 403, kind="refused", detail="This instance was extended 1 time already."
        )
        with self.faked(), self.assertRaisesRegex(UserError, "More time was not given.*extended 1 time already"):
            self.instance.action_extend()
        self.assertEqual(self.instance.lifetime_days, 14)

    def test_no_more_time_after_the_end_of_the_lifetime(self):
        """An instance stopped at the end of its lifetime is not extended: the panel refuses it."""
        self.sync(listed(status="stopped", expired_at="2026-12-02T00:00:00Z"))
        with self.faked(), self.assertRaisesRegex(UserError, "stopped at the end of its lifetime"):
            self.instance.action_extend()
        self.assertFalse([path for path in self.panel.paths() if self.instance.name in path])

    # ------------------------------------------------------------------ waiting for capacity

    def create_wizard(self):
        """A New instance window for plain Odoo 20.0, opened by the Sudoo.sh user."""
        env = self.env(user=self.user)
        return env["sudoo.instance.create"].create(
            {
                "server_id": self.server.id,
                "source": "plain",
                "version_id": self.server.version_ids[:1].id,
                "edition": "community",
                "lifetime_days": 7,
            }
        )

    def test_creation_waiting_for_capacity_is_kept(self):
        """The panel answers with a place in line, not a job; the record is not marked deleted while it waits."""
        self.panel.answers["POST /instances"] = {
            "id": "q1",
            "kind": "create",
            "instance": "waiting-demo",
            "position": 2,
            "status": "Waiting for capacity (position 2)",
        }
        with self.faked():
            self.create_wizard().action_create()
        waiting = self.env["sudoo.instance"].search([("name", "=", "waiting-demo")])
        self.assertEqual((waiting.status, waiting.waiting_for_capacity, waiting.last_job_id), ("creating", True, False))
        self.assertIn("position 2", waiting.message_ids[0].body)
        self.sync(listed())  # the panel does not list it yet
        self.assertEqual(waiting.status, "creating")
        self.assertIn("Waiting for room", waiting.status_note)
        self.sync(listed(), listed("waiting-demo", status="starting", url=False))  # it started
        self.assertEqual((waiting.status, waiting.waiting_for_capacity), ("starting", False))
        self.sync(listed(), listed("waiting-demo"))
        self.assertTrue(any("Ready" in (message.body or "") for message in waiting.message_ids))

    def test_creation_that_never_started_is_dropped_after_a_day(self):
        """A request that waited longer than the grace time and is still not listed counts as gone."""
        waiting = self.env["sudoo.instance"].create(
            {"name": "stale-demo", "server_id": self.server.id, "status": "creating", "waiting_for_capacity": True}
        )
        self.env.cr.execute(
            "UPDATE sudoo_instance SET create_date = %s WHERE id = %s",
            (fields.Datetime.now() - timedelta(hours=25), waiting.id),
        )
        waiting.invalidate_recordset()
        self.sync(listed())
        self.assertEqual(waiting.status, "deleted")

    def test_start_that_waits_for_capacity_is_not_marked_busy(self):
        """A start that waits in line has no job: the status stays as the panel reports it, the chatter says why."""
        self.sync(listed(status="paused"))
        self.panel.answers["POST /instances/sales-demo/actions/start"] = {
            "id": "q2",
            "kind": "start",
            "instance": "sales-demo",
            "position": 1,
        }
        with self.faked():
            self.instance.action_start()
        self.assertEqual((self.instance.status, self.instance.last_job_id), ("paused", False))
        self.assertIn("waits in line", self.instance.message_ids[0].body)

    # ------------------------------------------------------------------ the link in the chatter

    def test_ready_message_waits_for_the_link(self):
        """An instance that is ready before the panel has its address is announced once, with the address."""
        self.instance.write({"status": "creating"})
        self.sync(listed(url=None))
        self.assertEqual(self.instance.ready_wait, 1)
        self.assertFalse(any("Ready" in (message.body or "") for message in self.instance.message_ids))
        self.sync(listed())
        self.assertEqual(self.instance.ready_wait, 0)
        ready = [message.body for message in self.instance.message_ids if "Ready" in (message.body or "")]
        self.assertEqual(len(ready), 1)
        self.assertIn(LINK, ready[0])
        self.sync(listed())
        self.assertEqual(len([m for m in self.instance.message_ids if "Ready" in (m.body or "")]), 1)

    def test_ready_message_after_a_wait_without_any_link(self):
        """A panel that never gives an address does not leave the instance unannounced: told at the next sync."""
        self.instance.write({"status": "creating"})
        self.sync(listed(url=None))
        self.sync(listed(url=None))
        self.assertTrue(any("Ready" in (message.body or "") for message in self.instance.message_ids))

    # ------------------------------------------------------------------ the chatter's language

    def test_refresh_writes_chatter_lines_in_the_requesters_language(self):
        """The refresh runs in whatever session starts it (the cron's, another user's); the lines it writes are in
        the instance requester's language, never the session's: an English requester's line stays English when the
        refresh runs in an Arabic session, and an Arabic requester's line stays Arabic in an English session."""
        self.env["res.lang"]._activate_lang("ar_001")
        english = new_test_user(self.env, login="buyer38en", groups="sudoo_base.group_sudoo_user", lang="en_US")
        arabic = new_test_user(self.env, login="buyer38ar", groups="sudoo_base.group_sudoo_user", lang="ar_001")
        made = {}
        for user, name in ((english, "en-demo"), (arabic, "ar-demo")):
            made[name] = self.env["sudoo.instance"].create(
                {"name": name, "server_id": self.server.id, "status": "creating", "user_id": user.id}
            )

        # the refresh in an Arabic session: the English requester's line is English, the Arabic one's Arabic
        self.panel.answers["/instances"] = [listed("en-demo"), listed("ar-demo")]
        with self.faked():
            self.env["sudoo.instance"].with_context(lang="ar_001")._sync_servers(self.server)
        ready_en = [m.body for m in made["en-demo"].message_ids if "Ready" in (m.body or "")]
        self.assertEqual(len(ready_en), 1)
        self.assertIn(LINK, ready_en[0])
        ready_ar = [m.body for m in made["ar-demo"].message_ids if "\u062c\u0627\u0647\u0632\u0629" in (m.body or "")]
        self.assertEqual(len(ready_ar), 1)
        self.assertIn(LINK, ready_ar[0])
        # the reverse: a refresh in an English session still writes the Arabic requester's line in Arabic
        made["ar-demo"]._write_as_module({"status": "creating"})
        with self.faked():
            self.env["sudoo.instance"].with_context(lang="en_US")._sync_servers(self.server)
        ready_ar2 = [m.body for m in made["ar-demo"].message_ids if "\u062c\u0627\u0647\u0632\u0629" in (m.body or "")]
        self.assertEqual(len(ready_ar2), 2)
        # a deletion the refresh sees marks the instance deleted; the line each requester reads in their own
        # language has its own test below
        self.panel.answers["/instances"] = [listed("ar-demo")]
        with self.faked():
            self.env["sudoo.instance"].with_context(lang="ar_001")._sync_servers(self.server)
        self.assertEqual(made["en-demo"].status, "deleted")
        self.panel.answers["/instances"] = []
        with self.faked():
            self.env["sudoo.instance"].with_context(lang="en_US")._sync_servers(self.server)
        self.assertEqual(made["ar-demo"].status, "deleted")

    def test_one_refresh_tells_each_deletion_in_the_requesters_language(self):
        """One refresh deleting an English and an Arabic requester's instances tells each in their own language,
        whether the refresh runs in an English or an Arabic session. The tracked status line is Odoo's own
        rendering; the sentence checked here is ours."""
        self.env["res.lang"]._activate_lang("ar_001")
        english = new_test_user(self.env, login="buyer38cen", groups="sudoo_base.group_sudoo_user", lang="en_US")
        arabic = new_test_user(self.env, login="buyer38car", groups="sudoo_base.group_sudoo_user", lang="ar_001")
        made = {}
        for session_lang, tag in (("en_US", "en"), ("ar_001", "ar")):
            for user, suffix in ((english, "en"), (arabic, "ar")):
                name = f"gone-{tag}-{suffix}"
                made[name] = self.env["sudoo.instance"].create(
                    {"name": name, "server_id": self.server.id, "status": "online", "user_id": user.id}
                )
            self.panel.answers["/instances"] = []
            with self.faked():
                self.env["sudoo.instance"].with_context(lang=session_lang)._sync_servers(self.server)
        for name, instance in made.items():
            self.assertEqual(instance.status, "deleted", name)
            line_en = "This instance was deleted on the panel."
            line = line_en if name.endswith("-en") else "حُذفت هذه النسخة على لوحة التحكم."
            bodies = [(m.body or "") for m in instance.message_ids]
            self.assertTrue(any(line in body for body in bodies), name)

    # ------------------------------------------------------------------ one record for one instance

    def earlier(self, name="sales-demo", **values):
        """The record of an instance of another person, with a line of its own in the chatter."""
        count = self.env["res.users"].search_count([("login", "like", "earlier38")])
        other = new_test_user(self.env, login=f"earlier38-{count}", groups="sudoo_base.group_sudoo_user", lang="en_US")
        self.instance.write({"name": name, "user_id": other.id, "request_hash": "earlier", **values})
        self.instance.message_post(body="About the earlier customer")
        return self.instance

    def test_a_name_used_again_starts_a_new_record(self):
        """The person who creates an instance under a name used before does not get the earlier one's record."""
        self.create_again_after("deleted")

    def test_a_name_used_again_before_the_refresh_starts_a_new_record(self):
        """The same when the earlier instance was deleted on the panel since the last refresh."""
        self.create_again_after("online")

    def create_again_after(self, status):
        """Create an instance under the name of an earlier one whose record has `status`, and check both records."""
        old = self.earlier(status=status)
        owner = old.user_id
        with self.faked():
            opened = self.create_wizard().action_create()
        new = self.env["sudoo.instance"].browse(opened["res_id"])
        self.assertNotEqual(new, old)
        self.assertEqual((new.name, new.user_id), ("sales-demo", self.user))
        self.assertFalse([m for m in new.message_ids if "earlier customer" in (m.body or "")])
        self.assertEqual((old.user_id, old.status), (owner, "deleted"))
        self.assertNotEqual(old.name, "sales-demo")
        self.assertFalse(self.env["sudoo.instance"].with_user(self.user).search([("id", "=", old.id)]))

    def test_an_instance_the_refresh_saw_first_is_taken_over(self):
        """A refresh that ran while the panel was asked has made the record already: the creation uses that one."""
        self.instance.write({"user_id": False, "status": "starting"})
        with self.faked():
            opened = self.create_wizard().action_create()
        self.assertEqual(opened["res_id"], self.instance.id)
        self.assertEqual(self.instance.user_id, self.user)

    def test_refresh_tells_a_new_instance_from_an_earlier_one(self):
        """The same name with another creation time on the panel is another instance, with a record of its own."""
        old = self.earlier()
        self.sync(listed())
        self.assertEqual(old.status, "online")
        self.sync(listed(created_at="2026-12-05T10:00:00Z"))
        new = self.env["sudoo.instance"].search([("server_id", "=", self.server.id), ("name", "=", "sales-demo")])
        self.assertEqual(len(new), 1)
        self.assertNotEqual(new, old)
        self.assertFalse(new.user_id)
        self.assertEqual(old.status, "deleted")

    def test_an_instance_listed_again_keeps_its_record(self):
        """An instance missing from one answer of the panel is the same one when it is listed again."""
        old = self.earlier()
        self.sync(listed())
        self.sync()
        self.assertEqual(old.status, "deleted")
        self.sync(listed())
        self.assertEqual((old.name, old.status), ("sales-demo", "online"))

    def test_actions_on_a_deleted_instance_are_not_sent(self):
        """A deleted instance's record never reaches an instance that has its name now."""
        self.instance.status = "deleted"
        with self.faked(), self.assertRaisesRegex(UserError, "was deleted"):
            self.instance.action_start()
        self.assertFalse(self.panel.calls)

    def test_a_place_in_line_without_a_name_changes_no_record(self):
        """The name typed in the window may be another instance's: only the name in the panel's answer counts."""
        old = self.earlier(name="theirs")
        owner = old.user_id
        for answer in ({"instance": None}, {"instance": "Not a name"}, {}):
            self.panel.answers["POST /instances"] = {"id": "q3", "kind": "create", "position": 1, **answer}
            wizard = self.create_wizard()
            wizard.instance_name = "theirs"
            with self.subTest(answer=answer), self.faked(), self.assertRaisesRegex(UserError, "did not say which"):
                wizard.action_create()
        self.assertEqual((old.user_id, old.status), (owner, "online"))

    def test_an_answer_for_another_instance_is_refused(self):
        """A start answered with another instance's job or place in line changes nothing here."""
        self.instance.status = "paused"
        for answer in ({"kind": "start", "position": 1}, {}):
            self.panel.answers["POST /instances/sales-demo/actions/start"] = {"id": "x", "instance": "other", **answer}
            with self.subTest(answer=answer), self.faked(), self.assertRaisesRegex(UserError, "another instance"):
                self.instance.action_start()
        self.assertEqual((self.instance.status, self.instance.last_job_id), ("paused", False))
