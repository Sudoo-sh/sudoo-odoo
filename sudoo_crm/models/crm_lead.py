# Part of Sudoo.sh. Proprietary: see the LICENSE file for full copyright and licensing details.
"""CRM opportunities get Sudoo.sh instances through sudoo.instance.mixin; presets can be kept to sales teams."""

from odoo import fields, models


class CrmLead(models.Model):
    """Opportunities can have demo instances."""

    _name = "crm.lead"
    _inherit = ["crm.lead", "sudoo.instance.mixin"]

    def _sudoo_instance_defaults(self):
        """A plain Odoo demo with demo data, named after the customer (or the opportunity)."""
        self.ensure_one()
        return {"instance_name": f"demo-{self.partner_id.name or self.name}"[:40], "demo_data": True, "source": "plain"}

    def _sudoo_is_closed(self):
        """Won (a won stage) or lost (archived): the demo is no longer needed."""
        self.ensure_one()
        return bool(self.stage_id.is_won or not self.active)

    def _sudoo_team_domain(self, user):
        """The opportunities of the sales teams `user` leads."""
        return [("team_id.user_id", "=", user.id)]

    def _sudoo_team_leads(self):
        """The leader of the opportunity's sales team."""
        self.ensure_one()
        return self.team_id.user_id

    def _sudoo_preset_domain(self):
        """Presets for CRM (or everywhere), for any sales team or for this opportunity's team."""
        self.ensure_one()
        return [
            *super()._sudoo_preset_domain(),
            "|",
            ("crm_team_ids", "=", False),
            ("crm_team_ids", "in", self.team_id.ids),
        ]


class SudooPreset(models.Model):
    """Presets can be offered in CRM, to some sales teams only."""

    _inherit = "sudoo.preset"

    app = fields.Selection(selection_add=[("crm.lead", "CRM")], ondelete={"crm.lead": "set default"})
    crm_team_ids = fields.Many2many(
        "crm.team", string="Sales teams", help="Empty: every sales team. Only used for presets offered in CRM."
    )
