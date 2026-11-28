# Part of Sudoo.sh. Proprietary: see the LICENSE file for full copyright and licensing details.
"""Instances of opportunities: who sees them (salespeople, the sales team's leader), presets per sales team,
asking for more time, the demo link sent to the customer, and pausing when the opportunity is won or lost.

The panel is replaced by a fake, so no network is used.
"""

from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.addons.sudoo_base.services.panel_client import PanelClient
from odoo.exceptions import AccessError
from odoo.tests import Form, TransactionCase, new_test_user, tagged


def fake_panel(method, path, params=None, body=None, idempotency_key=None, with_meta=False):
    """What a panel answers, without a network."""
    data = {}
    if path == "/versions":
        data = [{"version": "20.0", "enterprise": True}]
    elif method == "POST" and path == "/instances":
        fake_panel.sent = body
        data = {"id": "job-create", "instance": "demo-acme"}
    elif method == "POST" and "/actions/" in path:
        data = {"id": "job-" + path.rsplit("/", 1)[1]}
    elif method == "PATCH":
        data = {"name": path.split("/")[2], "status": "online", "settings": body}
    return (data, {}) if with_meta else data


def faked():
    """The panel client patched with fake_panel."""
    return patch.object(PanelClient, "request", side_effect=lambda self, *a, **k: fake_panel(*a, **k), autospec=True)


@tagged("post_install", "-at_install")
class TestCrmInstances(TransactionCase):
    """Two salespeople in two sales teams; the first team is led by a Sudoo.sh team lead."""

    @classmethod
    def setUpClass(cls):
        """A panel, three users, two teams and one opportunity per salesperson, each with an instance made by
        an administrator for it."""
        super().setUpClass()
        cls.env["res.lang"]._activate_lang("en_US")
        cls.env = cls.env(context=dict(cls.env.context, lang="en_US", tracking_disable=True))
        cls.server = cls.env["sudoo.server"].create(
            {"name": "Panel", "url": "https://panel.example.com", "token": "t", "secret": "s"}
        )
        with faked():
            cls.server._refresh_versions()
        seller = "sales_team.group_sale_salesman,sudoo_base.group_sudoo_user"
        cls.alice = new_test_user(cls.env, login="alice", groups=seller, lang="en_US")
        cls.bob = new_test_user(cls.env, login="bob", groups=seller, lang="en_US")
        cls.lead_user = new_test_user(
            cls.env,
            login="tina",
            groups="sales_team.group_sale_salesman,sudoo_base.group_sudoo_team_lead",
            lang="en_US",
        )
        cls.team_a = cls.env["crm.team"].create({"name": "Team A", "user_id": cls.lead_user.id})
        cls.team_b = cls.env["crm.team"].create({"name": "Team B"})
        cls.customer = cls.env["res.partner"].create({"name": "Acme", "email": "buyer@acme.example.com"})
        cls.opp_a = cls.env["crm.lead"].create(
            {"name": "Acme deal", "type": "opportunity", "user_id": cls.alice.id, "team_id": cls.team_a.id,
             "partner_id": cls.customer.id}
        )  # fmt: skip
        cls.opp_b = cls.env["crm.lead"].create(
            {"name": "Other deal", "type": "opportunity", "user_id": cls.bob.id, "team_id": cls.team_b.id}
        )
        cls.inst_a = cls.instance("demo-a", cls.opp_a)
        cls.inst_b = cls.instance("demo-b", cls.opp_b)

    @classmethod
    def instance(cls, name, record):
        """An online instance linked to `record`, made by the administrator (not by the salesperson)."""
        return cls.env["sudoo.instance"].create(
            {"name": name, "server_id": cls.server.id, "status": "online", "url": f"https://{name}.example.com",
             "lifetime_days": 7, "res_model": record._name, "res_id": record.id, "user_id": False}
        )  # fmt: skip

    def visible(self, user):
        """The instances of this test that `user` may see."""
        found = self.env["sudoo.instance"].with_user(user).search([("id", "in", (self.inst_a | self.inst_b).ids)])
        return found.with_env(self.env)

    def test_salespeople_see_the_instances_of_their_opportunities(self):
        """A user sees the instances of the opportunities they may read, and not the others."""
        self.assertEqual(self.visible(self.alice), self.inst_a)
        self.assertEqual(self.visible(self.bob), self.inst_b)
        self.assertEqual(self.opp_a.with_user(self.alice).sudoo_instance_count, 1)
        with self.assertRaises(AccessError):
            self.inst_b.with_user(self.alice).read(["url"])

    def test_team_lead_sees_the_instances_of_their_team(self):
        """The sales team's leader sees its instances, even of opportunities that are not theirs."""
        self.assertEqual(self.visible(self.lead_user), self.inst_a)
        self.team_b.user_id = self.lead_user
        self.assertEqual(self.visible(self.lead_user), self.inst_a | self.inst_b)

    def test_more_time_goes_to_the_team_lead(self):
        """Asking for more time notifies the team's leader, who gives it."""
        self.inst_a.with_user(self.alice).action_ask_more_time()
        self.assertEqual(self.inst_a.more_time_requested_by, self.alice)
        self.assertIn(self.lead_user.partner_id, self.inst_a.message_ids[0].partner_ids)
        with self.assertRaises(AccessError), faked():
            self.inst_a.with_user(self.alice).action_extend()
        with faked():
            self.inst_a.with_user(self.lead_user).action_extend()
        self.assertFalse(self.inst_a.more_time_requested_by)

    def test_demo_link_goes_to_the_customer_without_passwords(self):
        """Send demo link opens the opportunity's composer, for the customer, with the link."""
        action = self.inst_a.with_user(self.alice).action_send_link()
        context = action["context"]
        self.assertEqual((context["default_model"], context["default_res_ids"]), ("crm.lead", self.opp_a.ids))
        self.assertEqual(context["default_partner_ids"], self.customer.ids)
        self.assertIn("https://demo-a.example.com", str(context["default_body"]))
        self.assertNotIn("password", str(context["default_body"]).lower())

    def test_presets_per_sales_team(self):
        """A preset kept to Team B is not offered on Team A's opportunity; Team A's is, and it is used."""
        version = self.server.version_ids[:1]
        values = {"server_id": self.server.id, "version_id": version.id, "app": "crm.lead", "lifetime_days": 5}
        preset_a = self.env["sudoo.preset"].create(dict(values, name="A demo", crm_team_ids=self.team_a.ids))
        self.env["sudoo.preset"].create(dict(values, name="B demo", crm_team_ids=self.team_b.ids))
        action = self.opp_a.with_user(self.alice).action_sudoo_create_instance()
        env = self.env(user=self.alice, context=dict(action["context"], lang="en_US"))
        with faked():
            form = Form(env["sudoo.instance.create"])
            self.assertEqual(form.available_preset_ids[:], preset_a)
            self.assertEqual(form.preset_id, preset_a)
            wizard = form.save()
            wizard.action_create()
        self.assertEqual(fake_panel.sent["delete_after_days"], 5)
        made = self.env["sudoo.instance"].search([("name", "=", "demo-acme")])
        self.assertEqual((made.res_model, made.res_id, made.user_id), ("crm.lead", self.opp_a.id, self.alice))

    def test_won_or_lost_opportunity_pauses_its_instances(self):
        """A lost opportunity: the chatter says so, and the instance is paused after the set days."""
        self.opp_a.action_archive()  # lost
        with faked():
            self.env["sudoo.instance"]._cron_record_lifecycle()
        self.assertTrue(self.inst_a.record_closed_at)
        self.assertIn("will be paused in 3 days", self.opp_a.message_ids[0].body)
        self.assertEqual(self.inst_a.status, "online")
        self.inst_a.record_closed_at = fields.Datetime.now() - timedelta(days=4)
        with faked():
            self.env["sudoo.instance"]._cron_record_lifecycle()
        self.assertEqual((self.inst_a.status, self.inst_a.last_job_id), ("busy", "job-pause"))
        self.assertIn("was paused", self.opp_a.message_ids[0].body)
        self.assertEqual(self.inst_b.status, "online")  # still open
        self.opp_a.action_unarchive()
        with faked():
            self.env["sudoo.instance"]._cron_record_lifecycle()
        self.assertFalse(self.inst_a.record_closed_at)
