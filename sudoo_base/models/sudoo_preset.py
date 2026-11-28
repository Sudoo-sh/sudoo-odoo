# Part of Sudoo.sh. Proprietary: see the LICENSE file for full copyright and licensing details.
"""Presets (sudoo.preset): instances an administrator prepares, so a salesperson picks one and clicks Create.

A preset holds everything the panel needs (panel, Odoo version, edition, repository and branch, modules, demo data,
lifetime). It is offered in one app (CRM, Project, Helpdesk) or everywhere, and the app modules add a team filter.
"""

import re

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

MODULE_NAME_RE = re.compile(r"^[a-z0-9_]{1,64}$")


class SudooPreset(models.Model):
    """A ready-made New instance: what is created, where it is offered, and whether users may change it."""

    _name = "sudoo.preset"
    _description = "Sudoo.sh instance preset"
    _order = "sequence, name"

    name = fields.Char(required=True, translate=True, help="What users see, for example Sales demo, Odoo 20")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    server_id = fields.Many2one("sudoo.server", string="Panel", required=True, ondelete="cascade")
    company_id = fields.Many2one(related="server_id.company_id", store=True)
    app = fields.Selection(
        [("any", "Everywhere")],
        string="Offered in",
        required=True,
        default="any",
        help="Where the preset is offered. The CRM, Project and Helpdesk apps add their own choice.",
    )
    instance_name = fields.Char(
        string="Name", help="Used when the record does not give one. Empty: the panel names it after the version."
    )
    version_id = fields.Many2one(
        "sudoo.server.version",
        string="Odoo version",
        required=True,
        domain="[('server_id', '=', server_id)]",
        ondelete="cascade",
    )
    edition = fields.Selection([("community", "Community"), ("enterprise", "Enterprise")], default="community")
    source = fields.Selection(
        [("plain", "Plain Odoo"), ("repository", "From a GitHub repository")], default="plain", required=True
    )
    repository = fields.Char(help="For example https://github.com/acme/odoo-addons")
    branch = fields.Char(default="main")
    install_modules = fields.Boolean(string="Install the repository's modules", default=True)
    modules = fields.Char(help="More modules to install, separated by commas, for example crm,sale_management")
    demo_data = fields.Boolean(string="Load demo data", default=True)
    lifetime_days = fields.Integer(string="Lifetime (days)", default=14, help="0 keeps it until it is deleted by hand.")
    allow_changes = fields.Boolean(
        string="Users may change it",
        help="Off: users only pick the preset and click Create. On: they may also change the version, edition, "
        "repository and branch, within what the panel allows.",
    )

    @api.constrains("modules", "lifetime_days", "source", "repository")
    def _check_values(self):
        """Refuse module names Odoo would not accept, a negative lifetime and a repository that is not on GitHub.
        Raises ValidationError.
        """
        for preset in self:
            if any(not MODULE_NAME_RE.match(name) for name in preset._module_list()):
                raise ValidationError(_("Modules: technical names only (a-z, 0-9 and _), separated by commas."))
            if preset.lifetime_days < 0:
                raise ValidationError(_("The lifetime cannot be negative."))
            if preset.source == "repository" and not (preset.repository or "").startswith(
                ("https://github.com/", "git@github.com:")
            ):
                raise ValidationError(
                    _("Enter the GitHub repository's address, for example https://github.com/acme/odoo-addons.")
                )

    def _module_list(self):
        """The preset's modules as a list of names (empty when there are none)."""
        self.ensure_one()
        return [name.strip() for name in (self.modules or "").split(",") if name.strip()]

    def _wizard_values(self):
        """The New instance wizard's values for this preset (sudoo.instance.create fields)."""
        self.ensure_one()
        return {
            "server_id": self.server_id.id,
            "source": self.source,
            "repository": self.repository if self.source == "repository" else False,
            "branch": self.branch if self.source == "repository" else False,
            "install_modules": self.install_modules,
            "modules": self.modules or False,
            "version_id": self.version_id.id,
            "edition": self.edition,
            "demo_data": self.demo_data,
            "lifetime_days": self.lifetime_days,
        }
