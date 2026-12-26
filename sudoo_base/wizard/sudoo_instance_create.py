# Part of Sudoo.sh. Proprietary: see the LICENSE file for full copyright and licensing details.
"""The New instance wizard (sudoo.instance.create): offers only what the administrator allows, checks it again
on Create, then asks the panel for the instance.
"""

import hashlib
import json
import re
import secrets

from markupsafe import Markup, escape
from psycopg2 import IntegrityError

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from ..models.sudoo_instance import _is_queued
from ..models.sudoo_preset import MODULE_NAME_RE
from ..services.panel_client import INSTANCE_NAME_RE

PANEL_NAME_RE = re.compile(r"[^A-Za-z0-9 ._-]+")  # what the panel accepts in a name


class SudooInstanceCreate(models.TransientModel):
    """Ask a panel for a new instance. The choices offered follow what the administrator allows on the panel's
    record in Odoo (sudoo.server) and what the panel itself offers; action_create checks them all again."""

    _name = "sudoo.instance.create"
    _description = "New Sudoo.sh instance"

    server_id = fields.Many2one(
        "sudoo.server", string="Panel", required=True, default=lambda self: self.env["sudoo.server"].search([], limit=1)
    )
    source = fields.Selection([("plain", "Plain Odoo"), ("repository", "From a GitHub repository")], required=True)
    repository = fields.Char(help="For example https://github.com/acme/odoo-addons")
    branch = fields.Char(default="main")
    instance_name = fields.Char(string="Name", help="Empty: the panel names it after the branch or the version.")
    version = fields.Char(string="Preferred version", help="A version name to start with, such as 20.0 (presets).")
    version_id = fields.Many2one(
        "sudoo.server.version", string="Odoo version", domain="[('server_id', '=', server_id), ('allowed', '=', True)]"
    )
    edition = fields.Selection(
        [("community", "Community"), ("enterprise", "Enterprise")], default="community", required=True
    )
    lifetime_days = fields.Integer(string="Lifetime (days)", help="0 keeps it until it is deleted by hand.")
    demo_data = fields.Boolean(string="Load demo data")
    install_modules = fields.Boolean(string="Install the repository's modules", default=True)
    modules = fields.Char(help="More modules to install, separated by commas")
    preset_id = fields.Many2one(
        "sudoo.preset", string="Preset", domain="[('id', 'in', available_preset_ids)]", ondelete="cascade"
    )
    available_preset_ids = fields.Many2many("sudoo.preset", compute="_compute_presets")
    free_form = fields.Boolean(compute="_compute_presets")
    res_model = fields.Char()
    res_id = fields.Many2oneReference(model_field="res_model")

    # what the form shows and hides, from the panel's record
    allow_plain = fields.Boolean(related="server_id.allow_plain")
    allow_repository = fields.Boolean(related="server_id.allow_repository")
    allow_demo_data = fields.Boolean(related="server_id.allow_demo_data")
    enterprise_possible = fields.Boolean(compute="_compute_policy")
    policy_html = fields.Html(compute="_compute_policy", sanitize=False)

    # ------------------------------------------------------------------ presets

    @api.model
    def default_get(self, fields_list):
        """Start with the first preset offered for the record (or anywhere), and its values."""
        values = super().default_get(fields_list)
        presets = self._presets_for(values.get("res_model"), values.get("res_id"))
        if presets and "preset_id" in fields_list and not values.get("preset_id"):
            values["preset_id"] = presets[0].id
            values.update(presets[0]._wizard_values())
            values["instance_name"] = values.get("instance_name") or presets[0].instance_name or False
        return values

    @api.model
    def _presets_for(self, res_model, res_id):
        """The presets offered for that record (sudoo.instance.mixin._sudoo_preset_domain), or those offered
        everywhere when there is no record; only presets of the user's companies (record rules)."""
        domain = [("app", "=", "any")]
        if res_model and res_id and res_model in self.env:
            record = self.env[res_model].browse(res_id).exists()
            if record and hasattr(record, "_sudoo_preset_domain"):
                domain = record._sudoo_preset_domain()
        return self.env["sudoo.preset"].search(domain)

    def _is_admin(self):
        """Whether the user is a Sudoo.sh administrator (they fill in every field themselves)."""
        return self.env.user.has_group("sudoo_base.group_sudoo_manager")

    @api.depends("res_model", "res_id", "preset_id")
    def _compute_presets(self):
        """The presets offered, and whether the form shows every field (free_form): for administrators, when no
        preset is offered, or when the chosen preset lets users change it. Otherwise: pick a preset, click Create.
        """
        admin = self._is_admin()
        for wizard in self:
            presets = wizard._presets_for(wizard.res_model, wizard.res_id)
            wizard.available_preset_ids = presets
            wizard.free_form = admin or not presets or bool(wizard.preset_id.allow_changes)

    @api.onchange("preset_id")
    def _onchange_preset_id(self):
        """Fill the form with the chosen preset's values (the name only when none is set)."""
        if self.preset_id:
            for key, value in self.preset_id._wizard_values().items():
                self[key] = value
            self.instance_name = self.instance_name or self.preset_id.instance_name

    # ------------------------------------------------------------------ defaults and what is allowed

    @api.onchange("server_id")
    def _onchange_server_id(self):
        """Fit the form to the chosen panel: read its versions when none are known, and replace any source,
        version, lifetime or demo-data choice it does not allow with an allowed one.
        """
        server = self.server_id
        if not server:
            return
        if not server.version_ids:
            server.sudo()._refresh_versions()
        if self.source not in self._allowed_sources():
            self.source = (self._allowed_sources() or [False])[0]
        if not self.version_id or self.version_id.server_id != server or not self.version_id.allowed:
            allowed = server.version_ids.filtered("allowed")
            self.version_id = allowed.filtered(lambda line: line.name == self.version)[:1] or allowed[:1]
        if not self.lifetime_days or (server.max_lifetime_days and self.lifetime_days > server.max_lifetime_days):
            self.lifetime_days = server.default_lifetime_days
        if not server.allow_demo_data:
            self.demo_data = False

    @api.onchange("version_id")
    def _onchange_version_id(self):
        """Fall back to Community when the chosen version cannot have Enterprise."""
        if self.edition == "enterprise" and not self.enterprise_possible:
            self.edition = "community"

    def _allowed_sources(self):
        """The sources (plain, repository) the panel's administrator allows, in form order."""
        server = self.server_id
        return [
            source
            for source, allowed in (("plain", server.allow_plain), ("repository", server.allow_repository))
            if allowed
        ]

    @api.depends("server_id", "version_id")
    def _compute_policy(self):
        """Whether Enterprise can be chosen, and the summary of the rules shown on the form."""
        for wizard in self:
            server = wizard.server_id
            wizard.enterprise_possible = bool(server.allow_enterprise and wizard.version_id.enterprise_available)
            wizard.policy_html = wizard._policy_html() if server else False

    def _policy_html(self):
        """What the administrator allows and what the panel still accepts, in a few lines for the form."""
        server = self.server_id
        allowed, refused = [], []
        for label, ok in (
            (_("Plain Odoo"), server.allow_plain),
            (_("GitHub repositories"), server.allow_repository),
            (_("Enterprise"), server.allow_enterprise),
            (_("Demo data"), server.allow_demo_data),
        ):
            (allowed if ok else refused).append(label)
        versions = server.version_ids.filtered("allowed").mapped("name")
        lines = [_("Allowed: %s.", ", ".join(allowed) or _("nothing"))]
        if refused:
            lines.append(_("Not allowed by your administrator: %s.", ", ".join(refused)))
        lines.append(_("Odoo versions: %s.", ", ".join(versions) or _("none allowed")))
        lines.append(
            _("Lifetime: at most %s days.", server.max_lifetime_days)
            if server.max_lifetime_days
            else _("Lifetime: no limit; 0 keeps the instance.")
        )
        if server.max_instances_per_user:
            mine = self.env["sudoo.instance"].search_count(self._own_open_domain())
            lines.append(
                _(
                    "You have %(mine)s of the %(max)s instances one person may have.",
                    mine=mine,
                    max=server.max_instances_per_user,
                )
            )
        quota = self._panel_quota()
        if quota:
            lines.append(quota)
        return Markup("<br/>").join(escape(line) for line in lines)

    def _panel_quota(self):
        """The panel's own limit, when it has one (a short sentence), or "" when it cannot be read."""
        try:
            usage = self.server_id._call("GET", "/instance-quota") or {}
        except UserError:
            return ""
        if usage.get("max_instances"):
            left = max(usage["max_instances"] - usage.get("instances", 0), 0)
            return _(
                "The panel can take %(left)s more of its %(max)s instances.", left=left, max=usage["max_instances"]
            )
        return ""

    def _own_open_domain(self):
        """The user's instances on this panel that count toward the per-person limit (all but deleted ones)."""
        return [
            ("server_id", "=", self.server_id.id),
            ("user_id", "=", self.env.user.id),
            ("status", "not in", ("deleted",)),
        ]

    def _check_policy(self):
        """Refuse anything the administrator does not allow, whatever the form sent."""
        self.ensure_one()
        server = self.server_id
        if not self.env.user.has_group("sudoo_base.group_sudoo_user"):
            raise AccessError(_("You need the Sudoo.sh User access to create instances."))
        if self.res_model:
            # an instance follows its record: only a record the user may read
            if self.res_model not in self.env or "sudoo_instance_ids" not in self.env[self.res_model]._fields:
                raise UserError(_("Instances cannot be made for this kind of record."))
            self.env[self.res_model].browse(self.res_id).check_access_rights("read")
            self.env[self.res_model].browse(self.res_id).check_access_rule("read")
        presets = self._presets_for(self.res_model, self.res_id)
        if presets and not self._is_admin() and self.preset_id not in presets:
            raise UserError(_("Choose one of the presets your administrator prepared."))
        if any(not MODULE_NAME_RE.match(name) for name in self._module_list()):
            raise UserError(_("Modules: technical names only (a-z, 0-9 and _), separated by commas."))
        if self.source not in self._allowed_sources():
            raise UserError(_("Your administrator does not allow this kind of instance on %s.", server.name))
        if self.source == "repository" and not (self.repository or "").startswith(
            ("https://github.com/", "git@github.com:")
        ):
            raise UserError(
                _("Enter the GitHub repository's address, for example https://github.com/acme/odoo-addons.")
            )
        if not self.version_id or self.version_id.server_id != server or not self.version_id.allowed:
            raise UserError(_("Choose one of the Odoo versions your administrator allows."))
        if self.edition == "enterprise" and not (server.allow_enterprise and self.version_id.enterprise_available):
            raise UserError(_("Enterprise is not available for Odoo %s here.", self.version_id.name))
        if self.demo_data and not server.allow_demo_data:
            raise UserError(_("Your administrator does not allow demo data."))
        if self.lifetime_days < 0 or (
            server.max_lifetime_days and not 0 < self.lifetime_days <= server.max_lifetime_days
        ):
            raise UserError(
                _("The lifetime must be between 1 and %s days.", server.max_lifetime_days)
                if server.max_lifetime_days
                else _("The lifetime cannot be negative.")
            )
        if (
            server.max_instances_per_user
            and self.env["sudoo.instance"].search_count(self._own_open_domain()) >= server.max_instances_per_user
        ):
            raise UserError(
                _(
                    "You already have %s instances, the most one person may have. Delete one first.",
                    server.max_instances_per_user,
                )
            )

    # ------------------------------------------------------------------ creating

    def _module_list(self):
        """The extra modules as a list of names."""
        self.ensure_one()
        return [name.strip() for name in (self.modules or "").split(",") if name.strip()]

    def _apply_preset(self):
        """For users who may not change a preset: put the preset's values back, whatever the form sent."""
        self.ensure_one()
        if self.preset_id and not self._is_admin() and not self.preset_id.allow_changes:
            self.write(self.preset_id._wizard_values())

    def _panel_body(self):
        """The JSON body of POST /instances. The name is cut to the characters and length the panel accepts;
        repository fields are sent only for a repository instance.
        """
        self.ensure_one()
        body = {
            "version": self.version_id.name,
            "edition": self.edition,
            "delete_after_days": self.lifetime_days,
            "demo": self.demo_data,
        }
        name = PANEL_NAME_RE.sub(" ", self.instance_name or "").strip()[:40]
        if name:
            body["name"] = name
        if self.source == "repository":
            body.update(
                repo=self.repository.strip(),
                branch=(self.branch or "main").strip(),
                install_modules=self.install_modules,
            )
        if self._module_list():
            body["modules"] = self._module_list()
        return body

    def action_create(self):
        """Button: check the rules, ask the panel for the instance and open its record.

        The record is created with sudo() for the user who asked (users only read instances), in the
        creating status; the sync fills in the link later. The same creation sent twice (a double click, a retry)
        gets the first one's job back from the panel: the record made for it is opened again, without an error
        and without a second record. The record of an earlier instance with the same name stays with the person who
        asked for it. Raises AccessError or UserError when a rule is broken, and UserError when the panel refuses or
        does not name the instance.
        """
        self.ensure_one()
        self._apply_preset()
        body = self._panel_body()
        request_hash = hashlib.sha256(
            json.dumps([self.server_id.id, body], sort_keys=True, default=str).encode()
        ).hexdigest()
        same = (
            self.env["sudoo.instance"]
            .sudo()
            .search(
                [
                    ("user_id", "=", self.env.user.id),
                    ("request_hash", "=", request_hash),
                    ("status", "=", "creating"),
                ],
                limit=1,
            )
        )
        if same:
            return self._open(same)  # sent twice while the first one is being created: that one, as the panel does
        self._check_policy()
        job = self.server_id._call("POST", "/instances", body=body, idempotency_key=secrets.token_urlsafe(18)) or {}
        name = str(job.get("instance") or "")
        if not INSTANCE_NAME_RE.match(name):  # the name that was asked for may be another instance's
            raise UserError(
                _("The panel did not say which instance it creates. Ask your administrator before you try again.")
            )
        queued = _is_queued(job, "create")  # no job yet: the panel has no room and keeps the request in its line
        values = {
            "user_id": self.env.user.id,
            "status": "creating",
            "waiting_for_capacity": queued,
            "ready_wait": 0,
            "last_job_id": False if queued else job.get("id"),
            "odoo_version": self.version_id.name,
            "edition": self.edition,
            "source": self.source,
            "repository": self.repository if self.source == "repository" else False,
            "branch": self.branch if self.source == "repository" else False,
            "lifetime_days": self.lifetime_days,
            "res_model": self.res_model or False,
            "res_id": self.res_id or False,
            "record_closed_at": False,
            "paused_for_record": False,
            "more_time_requested_by": False,
            "request_hash": request_hash,
        }
        # users only read instances; the record is written by the module, for the user who asked
        instances = self.env["sudoo.instance"].sudo()
        instance = instances.search([("server_id", "=", self.server_id.id), ("name", "=", name)], limit=1)
        if instance and not queued and job.get("id") and instance.last_job_id == job.get("id"):
            return self._open(instance)  # sent twice: the panel answered with the creation already started
        try:
            with self.env.cr.savepoint():
                if instance and not instance._is_new_from_sync():  # a name used before: that instance is gone
                    instance._release_name()
                    instance = instances.browse()
                if instance:  # listed by the sync a moment ago
                    instance.write(values)
                else:
                    instance = instances.create(dict(values, name=name, server_id=self.server_id.id))
        except IntegrityError:
            # the same creation, recorded by a request sent at the same moment: show that one
            action = self.env["ir.actions.act_window"]._for_xml_id("sudoo_base.action_sudoo_instance")
            action["domain"] = [("server_id", "=", self.server_id.id), ("name", "=", name)]
            return action
        if queued:
            instance.message_post(
                body=_(
                    "Creation requested by %(user)s. The panel has no room right now: "
                    "it is created when another instance stops (position %(position)s).",
                    user=self.env.user.name,
                    position=job["position"],
                )
            )
        else:
            instance.message_post(
                body=_("Creation requested by %s. The link appears here when it is ready.", self.env.user.name)
            )
        return self._open(instance)

    @staticmethod
    def _open(instance):
        """The action that opens one instance's form."""
        return {
            "type": "ir.actions.act_window",
            "res_model": "sudoo.instance",
            "res_id": instance.id,
            "view_mode": "form",
            "target": "current",
        }
