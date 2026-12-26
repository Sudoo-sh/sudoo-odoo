# Part of Sudoo.sh. Proprietary: see the LICENSE file for full copyright and licensing details.
"""Who may do what: the create wizard's rules and presets, the per-person limit, who sees which instance,
the actions of each role, a creation sent twice, read-only instances and hidden secrets.

The panel is replaced by fake_panel, so no network is used.
"""

from unittest.mock import patch

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, TransactionCase, new_test_user, tagged

from ..services.panel_client import PanelClient


def fake_panel(method, path, params=None, body=None, idempotency_key=None, with_meta=False):
    """What a panel answers, without a network. The same creation or action always gets the same job, as a
    panel does while that job runs."""
    data = {}
    if path == "/versions":
        data = [{"version": "20.0", "enterprise": True}, {"version": "19.0", "enterprise": False}]
    elif path == "/instance-quota":
        data = {"instances": 3, "max_instances": 10}
    elif method == "POST" and path == "/instances":
        fake_panel.sent = body
        data = {"id": "job1", "instance": "sales-demo"}
    elif method == "POST" and "/actions/" in path:
        data = {"id": "job-" + path.rsplit("/", 1)[1]}
    elif method == "PATCH":
        data = {"name": path.rsplit("/", 1)[1], "status": "online", "settings": body}
    return (data, {}) if with_meta else data


def faked():
    """The panel client patched with fake_panel."""
    return patch.object(PanelClient, "request", side_effect=lambda self, *a, **k: fake_panel(*a, **k), autospec=True)


@tagged("post_install", "-at_install")
class TestAccess(TransactionCase):
    """One panel that allows plain Odoo only, no demo data, 30 days at most and one instance per person."""

    @classmethod
    def setUpClass(cls):
        """Create the panel, read its versions from fake_panel, refuse 19.0, and create a Sudoo.sh user and a user
        without Sudoo.sh access.
        """
        super().setUpClass()
        cls.env["res.lang"]._activate_lang("en_US")  # messages are checked in English, in any database
        cls.env = cls.env(context=dict(cls.env.context, lang="en_US"))
        cls.server = cls.env["sudoo.server"].create(
            {
                "name": "Panel",
                "url": "https://panel.example.com",
                "token": "t",
                "secret": "s",
                "allow_repository": False,
                "allow_demo_data": False,
                "max_lifetime_days": 30,
                "default_lifetime_days": 7,
                "max_instances_per_user": 1,
            }
        )
        with patch.object(PanelClient, "request", side_effect=lambda self, *a, **k: fake_panel(*a, **k), autospec=True):
            cls.server._refresh_versions()
        cls.server.version_ids.filtered(lambda line: line.name == "19.0").allowed = False
        cls.user = new_test_user(cls.env, login="seller", groups="sudoo_base.group_sudoo_user", lang="en_US")
        cls.outsider = new_test_user(cls.env, login="outsider", groups="base.group_user", lang="en_US")
        cls.other = new_test_user(cls.env, login="seller2", groups="sudoo_base.group_sudoo_user", lang="en_US")
        cls.lead = new_test_user(cls.env, login="lead", groups="sudoo_base.group_sudoo_team_lead", lang="en_US")
        cls.admin = new_test_user(cls.env, login="sudoo_admin", groups="sudoo_base.group_sudoo_manager", lang="en_US")

    def wizard(self, user=None, **values):
        """A New instance form for `user` (the Sudoo.sh user by default)."""
        env = self.env(user=user or self.user, context=dict(self.env.context, lang="en_US"))
        form = Form(env["sudoo.instance.create"])
        for key, value in values.items():
            setattr(form, key, value)
        return form

    def run_create(self, wizard):
        """Click Create on `wizard`, with the panel faked."""
        with faked():
            return wizard.with_context(lang="en_US").action_create()

    def test_form_offers_only_what_is_allowed(self):
        """The form starts with allowed values, says what is refused, and creates the instance for the user."""
        with patch.object(PanelClient, "request", side_effect=lambda self, *a, **k: fake_panel(*a, **k), autospec=True):
            form = self.wizard()
            self.assertEqual(form.source, "plain")
            self.assertEqual(form.version_id.name, "20.0")
            self.assertEqual(form.lifetime_days, 7)
            self.assertTrue(form.enterprise_possible)
            self.assertIn("Not allowed by your administrator", form.policy_html)
            self.assertIn("7 more of its 10", form.policy_html)
            wizard = form.save()
        self.run_create(wizard)
        self.assertEqual(fake_panel.sent["version"], "20.0")
        instance = self.env["sudoo.instance"].search([("name", "=", "sales-demo")])
        self.assertEqual(instance.user_id, self.user)

    def test_refuses_what_the_administrator_does_not_allow(self):
        """Create refuses every choice the administrator does not allow, even when the form is bypassed."""
        with patch.object(PanelClient, "request", side_effect=lambda self, *a, **k: fake_panel(*a, **k), autospec=True):
            wizard = self.wizard().save()
        for values, message in (
            ({"source": "repository", "repository": "https://github.com/acme/x"}, "does not allow this kind"),
            ({"demo_data": True}, "does not allow demo data"),
            ({"lifetime_days": 0}, "between 1 and 30"),
            ({"lifetime_days": 31}, "between 1 and 30"),
            (
                {"version_id": self.server.version_ids.filtered(lambda line: line.name == "19.0").id},
                "versions your administrator allows",
            ),
        ):
            with self.subTest(values=values):
                attempt = wizard
                attempt.write(values)
                with self.assertRaisesRegex(UserError, message):
                    self.run_create(attempt)
                attempt.write(
                    {
                        "source": "plain",
                        "demo_data": False,
                        "lifetime_days": 7,
                        "version_id": self.server.version_ids.filtered(lambda line: line.name == "20.0").id,
                    }
                )

    def test_one_instance_per_person(self):
        """A second instance is refused when one person may have only one."""
        with patch.object(PanelClient, "request", side_effect=lambda self, *a, **k: fake_panel(*a, **k), autospec=True):
            first = self.wizard().save()
            second = self.wizard(instance_name="second").save()  # another request, not the same one sent twice
        self.run_create(first)
        with self.assertRaisesRegex(UserError, "the most one person may have"):
            self.run_create(second)

    def test_users_only_read_instances_and_secrets_stay_hidden(self):
        """Users cannot write or delete instances, nor read the token; other users cannot see instances."""
        instance = self.env["sudoo.instance"].create({"name": "x", "server_id": self.server.id})
        with self.assertRaises(AccessError):
            instance.with_user(self.user).write({"url": "javascript:alert(1)"})
        with self.assertRaises(AccessError):
            instance.with_user(self.user).action_delete()
        with self.assertRaises(AccessError):
            self.server.with_user(self.user).read(["token"])
        with self.assertRaises(AccessError):
            self.env["sudoo.instance"].with_user(self.outsider).search([])

    def test_panel_address_must_be_https(self):
        """http:// is refused, except for localhost."""
        with self.assertRaises(ValidationError):
            self.env["sudoo.server"].create({"name": "Bad", "url": "http://panel.example.com"})
        self.env["sudoo.server"].create({"name": "Local", "url": "http://localhost:9000"})

    def test_links_other_than_http_are_dropped(self):
        """A javascript: link from the panel is never stored."""
        instance = self.env["sudoo.instance"].create({"name": "y", "server_id": self.server.id, "status": "unknown"})
        instance._apply({"status": "online", "url": "javascript:alert(1)"})
        self.assertFalse(instance.url)

    def instance(self, name, user, **values):
        """An online instance on the panel, created for `user`."""
        return self.env["sudoo.instance"].create(
            {"name": name, "server_id": self.server.id, "user_id": user.id, "status": "online", **values}
        )

    def test_users_see_only_their_own_instances(self):
        """User A cannot see user B's instance; administrators see both."""
        mine, theirs = self.instance("mine", self.user), self.instance("theirs", self.other)
        Instance = self.env["sudoo.instance"]
        self.assertEqual(Instance.with_user(self.user).search([]), mine)
        self.assertEqual(Instance.with_user(self.other).search([]), theirs)
        self.assertEqual(Instance.with_user(self.lead).search([]), Instance)  # no team: nothing of others
        self.assertEqual(Instance.with_user(self.admin).search([("id", "in", (mine | theirs).ids)]), mine | theirs)
        with self.assertRaises(AccessError):
            theirs.with_user(self.user).read(["name"])
        with self.assertRaises(AccessError), faked():
            theirs.with_user(self.user).action_start()

    def test_actions_follow_the_role(self):
        """Users open, start, pause and ask for more time; restart, back up and more time are for team leads."""
        mine = self.instance("mine", self.user, lifetime_days=7)
        as_user = mine.with_user(self.user)
        for action in ("action_restart", "action_backup", "action_extend", "action_delete"):
            with self.subTest(action=action), self.assertRaises(AccessError), faked():
                getattr(as_user, action)()
        with faked():
            as_user.action_pause()
            mine.status = "online"
            as_user.action_pause()  # a double click: the panel answers with the same job
        pauses = mine.message_ids.filtered(lambda message: "Pause requested" in (message.body or ""))
        self.assertEqual(len(pauses), 1)
        as_user.action_ask_more_time()
        self.assertEqual(mine.more_time_requested_by, self.user)
        self.assertIn(self.admin.partner_id, mine.message_ids[0].partner_ids)  # no team lead: administrators
        with faked():
            mine.with_user(self.admin).action_extend()
        self.assertFalse(mine.more_time_requested_by)
        self.assertEqual(mine.lifetime_days, 14)

    def test_creation_sent_twice_is_one_instance(self):
        """A double click on Create opens the instance already being created, without an error."""
        with faked():
            first, second = self.wizard().save(), self.wizard().save()
        opened = self.run_create(first)
        again = self.run_create(second)  # one instance per person: still no error
        instance = self.env["sudoo.instance"].search([("name", "=", "sales-demo")])
        self.assertEqual(len(instance), 1)
        self.assertEqual(opened["res_id"], instance.id)
        self.assertEqual(again["res_id"], instance.id)
        # the panel answering with the same job (the record was already written): the same record again
        self.server.max_instances_per_user = 0
        instance.status = "online"
        with faked():
            third = self.wizard().save()
        self.assertEqual(self.run_create(third)["res_id"], instance.id)
        created = instance.message_ids.filtered(lambda message: "Creation requested" in (message.body or ""))
        self.assertEqual(len(created), 1)

    def test_presets_are_one_step_for_users(self):
        """With a preset, a user only picks it and clicks Create; the preset's values are used whatever the
        form sent."""
        preset = self.env["sudoo.preset"].create(
            {
                "name": "Sales demo",
                "server_id": self.server.id,
                "version_id": self.server.version_ids.filtered(lambda line: line.name == "20.0").id,
                "demo_data": False,
                "lifetime_days": 10,
                "modules": "crm, sale_management",
            }
        )
        with faked():
            form = self.wizard()
            self.assertEqual(form.preset_id, preset)
            self.assertFalse(form.free_form)
            wizard = form.save()
        wizard.lifetime_days = 30  # what a changed form would send
        self.run_create(wizard)
        self.assertEqual(fake_panel.sent["delete_after_days"], 10)
        self.assertEqual(fake_panel.sent["modules"], ["crm", "sale_management"])
        with faked():
            wizard = self.wizard().save()
        wizard.preset_id = False
        with self.assertRaisesRegex(UserError, "presets your administrator prepared"):
            self.run_create(wizard)
        with faked():
            self.assertTrue(self.wizard(user=self.admin).free_form)

    def test_panel_buttons_are_for_administrators(self):
        """Test connection and Read instances now ask the panel for an administrator of the panel's company only."""
        portal = new_test_user(self.env, login="portal_sudoo", groups="base.group_portal", lang="en_US")
        for user in (portal, self.outsider, self.user, self.lead):
            for action in ("action_test_connection", "action_sync"):
                with self.subTest(user=user.login, action=action), faked() as request:
                    with self.assertRaises(AccessError):
                        getattr(self.server.with_user(user), action)()
                    request.assert_not_called()
        self.server.company_id = self.env["res.company"].create({"name": "Another company"})
        for action in ("action_test_connection", "action_sync"):
            with self.subTest(company="another", action=action), faked() as request:
                with self.assertRaises(AccessError):
                    getattr(self.server.with_user(self.admin), action)()
                request.assert_not_called()
        self.server.company_id = self.env.company
        with faked() as request:
            self.server.with_user(self.admin).action_test_connection()
            self.assertTrue(self.server.with_user(self.admin).action_sync())
            request.assert_called()

    def test_more_time_ends_at_the_longest_lifetime(self):
        """Team leads give more time up to the longest lifetime; asking again there sends nothing to the panel."""
        mine = self.instance("mine", self.lead, lifetime_days=20)
        as_lead = mine.with_user(self.lead)
        with faked():
            as_lead.action_extend()
            self.assertEqual(mine.lifetime_days, 27)
            as_lead.action_extend()
            self.assertEqual(mine.lifetime_days, 30)
        for days in (30, 60):  # 60: set on the panel, longer than Odoo users may choose
            mine.lifetime_days = days
            with self.subTest(days=days), faked() as request:
                with self.assertRaisesRegex(UserError, "longest lifetime"):
                    as_lead.action_extend()
                request.assert_not_called()
            self.assertEqual(mine.lifetime_days, days)

    def test_an_instance_that_is_kept_gets_no_end(self):
        """An instance without a lifetime is kept until it is deleted; more time would give it an end."""
        mine = self.instance("mine", self.lead, lifetime_days=0)
        with faked() as request:
            with self.assertRaisesRegex(UserError, "kept until"):
                mine.with_user(self.lead).action_extend()
            request.assert_not_called()
        self.assertEqual(mine.lifetime_days, 0)
