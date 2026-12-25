# Part of Sudoo.sh. Proprietary: see the LICENSE file for full copyright and licensing details.
"""Instances on a Sudoo.sh panel (sudoo.instance), and the scheduled sync that keeps them in step.

Users only read these records. Every change goes through the panel first; the module then writes what the
panel answered (see SudooInstance._write_as_module).
"""

import logging
import secrets
from datetime import datetime, timedelta, timezone

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from ..services.panel_client import INSTANCE_NAME_RE, PanelError, instance_path

_logger = logging.getLogger(__name__)

STATUSES = [
    ("creating", "Creating"),
    ("starting", "Starting"),
    ("online", "Online"),
    ("busy", "Working"),
    ("paused", "Paused"),
    ("switched_off", "Switched off"),
    ("stopped", "Stopped"),
    ("unknown", "Unknown"),
    ("deleted", "Deleted"),
]
STAGES = [("production", "Production"), ("staging", "Staging"), ("development", "Development")]
READY = ("online", "paused")  # a creation has finished once the instance reaches one of these
READY_LINK_SYNCS = 1  # syncs a ready instance waits for its link before it is announced without one
SYNC_PAGE = 500  # the most instances the panel lists in one answer
# a creation waiting for capacity is not listed by the panel: kept this long before it counts as gone
CAPACITY_WAIT_HOURS = 24
NEW_RECORD_MINUTES = 5  # a record the sync made this recently may be of the instance that is being created
SYNC_MAX_PAGES = 100  # 50,000 instances: a safety stop for a panel that keeps answering full pages


def _user_ids(operator, value):
    """The user ids a search on a visibility field asks about ("=" or "in" one or more ids), or None."""
    if operator in ("=", "in"):
        values = [value] if isinstance(value, (int, str)) or not hasattr(value, "__iter__") else list(value)
        return [int(v) for v in values if v]
    return None


def _or(domains):
    """The union of list domains (Odoo's prefix notation); a domain that matches nothing when there are none."""
    domains = [domain for domain in domains if domain]
    if not domains:
        return [("id", "=", 0)]
    return ["|"] * (len(domains) - 1) + [term for domain in domains for term in domain]


def _is_queued(answer, kind):
    """Whether the panel answered with a place in its capacity queue (position) for a `kind` of request, "create" or
    "start", instead of a job."""
    return answer.get("kind") == kind and answer.get("position") is not None


def _utc(text):
    """An ISO time from the panel ("2026-11-16T09:30:00Z") as the naive UTC datetime Odoo stores."""
    if not text:
        return False
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(timezone.utc).replace(tzinfo=None)


class SudooInstance(models.Model):
    """An Odoo instance on a Sudoo.sh panel, kept in step with the panel by a scheduled action."""

    _name = "sudoo.instance"
    _description = "Sudoo.sh instance"
    _inherit = ["mail.thread"]
    _order = "create_date desc, id desc"
    _mail_post_access = "read"  # users only read instances; the module writes them (see _write_as_module)

    name = fields.Char(required=True, readonly=True, tracking=True)
    server_id = fields.Many2one("sudoo.server", required=True, readonly=True, ondelete="cascade")
    company_id = fields.Many2one(related="server_id.company_id", store=True)
    status = fields.Selection(STATUSES, default="creating", readonly=True, tracking=True)
    url = fields.Char(string="Link", readonly=True)
    odoo_version = fields.Char(readonly=True)
    edition = fields.Selection([("community", "Community"), ("enterprise", "Enterprise")], readonly=True)
    stage = fields.Selection(
        STAGES,
        readonly=True,
        help="Set on the panel. Production instances are never paused, deleted or given more time from Odoo.",
    )
    auto_update = fields.Boolean(
        string="Automatic Odoo updates",
        readonly=True,
        help="Whether the panel keeps this instance's code up to date by itself (set on the panel).",
    )
    expired_at = fields.Datetime(
        readonly=True,
        help="When the instance was stopped at the end of its lifetime; the panel deletes it a few days later.",
    )
    waiting_for_capacity = fields.Boolean(readonly=True, copy=False)  # the panel put the request in its queue
    ready_wait = fields.Integer(readonly=True, copy=False)  # syncs since the creation ended without the "ready" notice
    status_note = fields.Char(compute="_compute_status_note")
    source = fields.Selection([("repository", "Repository"), ("plain", "Plain Odoo")], readonly=True)
    repository = fields.Char(readonly=True)
    branch = fields.Char(readonly=True)
    lifetime_days = fields.Integer(
        readonly=True, help="Deleted automatically this many days after its creation " "(a backup is kept); 0 keeps it."
    )
    panel_created_at = fields.Datetime(string="Created on the panel", readonly=True)
    panel_created_by = fields.Char(readonly=True)
    user_id = fields.Many2one("res.users", string="Requested by", readonly=True, default=lambda self: self.env.user)
    last_job_id = fields.Char(readonly=True)
    # the record the instance was made for (a ticket, an opportunity, a task...), see sudoo.instance.mixin
    res_model = fields.Char(readonly=True, index=True)
    res_id = fields.Many2oneReference(model_field="res_model", readonly=True, index=True)
    record_closed_at = fields.Datetime(
        readonly=True, copy=False, help="When the linked record was found won, lost, done or closed."
    )
    request_hash = fields.Char(readonly=True, copy=False, index=True)  # what was asked for, to spot a double click
    paused_for_record = fields.Boolean(readonly=True, copy=False)  # paused once because the record was closed
    more_time_requested_by = fields.Many2one("res.users", string="More time asked by", readonly=True, copy=False)
    # who may read the instance: used by the record rules (security/sudoo_security.xml), never shown
    visible_to_user = fields.Integer(compute="_compute_visibility", search="_search_visible_to_user")
    visible_to_team_lead = fields.Integer(compute="_compute_visibility", search="_search_visible_to_team_lead")

    _sql_constraints = [
        ("name_server_unique", "unique(server_id, name)", "An instance name is unique per panel."),
    ]

    def _creation_message(self):
        """The line Odoo logs when a record is created. Its own wording ("<model> created") does not read right in
        Arabic, so this one is a whole sentence the Arabic file translates."""
        self.ensure_one()
        return _("Sudoo.sh instance created")

    @api.depends("status", "expired_at", "waiting_for_capacity")
    def _compute_status_note(self):
        """One sentence under the status for the states that need explaining: waiting for room, paused (it wakes by
        itself), waking up, and stopped at the end of its lifetime."""
        for instance in self:
            note = False
            if instance.status == "creating" and instance.waiting_for_capacity:
                note = _("Waiting for room on the panel. It is created as soon as another instance stops.")
            elif instance.status == "paused":
                note = _(
                    "Paused to save resources. It wakes up by itself on the next visit to its link, or press Start."
                )
            elif instance.status == "starting":
                note = _("Waking up. This takes a minute; the status updates by itself.")
            elif instance.expired_at and instance.status != "deleted":
                note = _("Stopped at the end of its lifetime. The panel deletes it a few days later.")
            instance.status_note = note

    def _refuse_production(self):
        """Raise UserError for a production instance: pausing, deleting and changing the lifetime of production are
        done in the panel (the panel asks for a confirmation a connected app cannot give)."""
        for instance in self:
            if instance.stage == "production":
                raise UserError(
                    _(
                        "%s is a production instance. Pause it, delete it or change its lifetime in the panel.",
                        instance.name,
                    )
                )

    # ------------------------------------------------------------------ who sees what

    @api.depends_context("uid")
    def _compute_visibility(self):
        """The current user's id when the user may see the instance under that rule, else 0: the same answer as
        the search methods below, for access checks made on records already loaded."""
        uid = self.env.uid
        user = self.env["res.users"].sudo().browse(uid)
        user_env = self.env(su=False)
        for instance in self:
            record = instance._linked_record()
            readable = False
            if record is not None:
                try:
                    readable = bool(
                        record.with_env(user_env).with_context(active_test=False).search_count([("id", "=", record.id)])
                    )
                except AccessError:
                    readable = False
            team_domain = record._sudoo_team_domain(user) if record is not None else None
            led = team_domain is not None and bool(record.search_count([("id", "=", record.id), *team_domain]))
            instance.visible_to_user = uid if (instance.user_id.id == uid or readable) else 0
            instance.visible_to_team_lead = uid if led else 0

    def _linked_ids(self):
        """{model name: [record ids]} of every instance linked to a record of a model that inherits the mixin."""
        groups = self.sudo()._read_group(
            [("res_model", "!=", False), ("res_id", "!=", False)], ["res_model"], ["res_id:array_agg"]
        )
        return {
            model: [rid for rid in ids if rid]
            for model, ids in groups
            if model in self.env and "sudoo_instance_ids" in self.env[model]._fields
        }

    def _search_visible_to_user(self, operator, value):
        """Record rule of Sudoo.sh / User: the instances the user created, and those linked to a record (an
        opportunity, a task, a ticket...) the user may read under that record's own access rules."""
        users = _user_ids(operator, value)
        if users is None or len(users) != 1:
            raise UserError(_("Unsupported search on instance visibility."))
        env = self.env(user=users[0], su=False)
        domains = [[("user_id", "=", users[0])]]
        for model, ids in self._linked_ids().items():
            try:
                readable = env[model].with_context(active_test=False).search([("id", "in", ids)]).ids
            except AccessError:
                continue  # the user has no access to that kind of record at all
            if readable:
                domains.append(["&", ("res_model", "=", model), ("res_id", "in", readable)])
        return _or(domains)

    def _search_visible_to_team_lead(self, operator, value):
        """Record rule of Sudoo.sh / Team lead: the instances linked to records of the teams the user leads, as
        each app defines them (sudoo.instance.mixin._sudoo_team_domain)."""
        users = _user_ids(operator, value)
        if users is None or len(users) != 1:
            raise UserError(_("Unsupported search on instance visibility."))
        user = self.env["res.users"].sudo().browse(users[0])
        domains = []
        for model, ids in self._linked_ids().items():
            records = self.env[model].sudo().with_context(active_test=False)
            team_domain = records._sudoo_team_domain(user)
            if team_domain is None:
                continue
            led = records.search([("id", "in", ids), *team_domain]).ids
            if led:
                domains.append(["&", ("res_model", "=", model), ("res_id", "in", led)])
        return _or(domains)

    def _linked_record(self):
        """The record (opportunity, task, ticket...) this instance was made for, read as superuser, or None."""
        self.ensure_one()
        if not (self.res_model and self.res_id) or self.res_model not in self.env:
            return None
        record = self.env[self.res_model].sudo().with_context(active_test=False).browse(self.res_id).exists()
        return record if record and "sudoo_instance_ids" in record._fields else None

    # ------------------------------------------------------------------ panel calls

    def _path(self):
        """The instance's API path (/instances/<name>).

        Raises UserError, in the user's language, when the instance was deleted (its name may be another one's now)
        or the stored name is not a valid instance name.
        """
        self.ensure_one()
        if self.status == "deleted":
            raise UserError(_("%s was deleted on the panel.", self.name))
        try:
            return instance_path(self.name)
        except PanelError as error:
            raise UserError(self.server_id._panel_message(error)) from error

    def _write_as_module(self, values):
        """Users may only read instances (security/ir.model.access.csv): what changes, the module writes, after the
        checks in the action that asked for it."""
        return self.sudo().write(values)

    def _chatter_lang(self):
        """The language the chatter lines about this instance are written in: the requester's language, else the
        company's; never the language of the cron or of the session that happened to run the refresh."""
        self.ensure_one()
        if self.user_id.lang:
            return self.user_id.lang
        return self.company_id.partner_id.lang or None

    def _for_chatter(self):
        """This instance in its chatter language (see _chatter_lang): what it then writes and posts reads right."""
        self.ensure_one()
        lang = self._chatter_lang()
        return self.with_context(lang=lang) if lang else self

    def _chatter_text(self, message, *args, **kwargs):
        """`message` translated into the chatter language: _() reads this recordset's own language in this frame."""
        self = self._for_chatter()
        return _(message, *args, **kwargs)

    def _run(self, action, title, body=None):
        """Ask the panel to run an action (start, pause...) on each instance.

        Marks each instance busy, keeps the panel's job id and posts who asked in the chatter. The panel
        does the work in the background; the next sync shows the result. The same action sent twice while the
        first one waits or runs (a double click) gets the same job back from the panel: that is not an error,
        and nothing is posted twice. Raises AccessError without read access and UserError when the panel refuses.
        Returns True. A request that waits in the panel's capacity queue is told in the chatter, not run twice.
        """
        self.check_access_rights("read")
        self.check_access_rule("read")
        for instance in self:
            chatter = instance._for_chatter()
            job = chatter.server_id._call(
                "POST",
                f"{chatter._path()}/actions/{action}",
                body=body or {},
                idempotency_key=secrets.token_urlsafe(18),
            )
            job = job or {}
            if (job.get("instance") or chatter.name) != chatter.name:
                raise UserError(_("The panel answered for another instance. Try again in a minute."))
            if _is_queued(job, action):  # no job yet: the panel has no room, and the request waits in its line
                chatter.message_post(
                    body=chatter._chatter_text(
                        "%(title)s requested by %(user)s. The panel has no room right now: "
                        "it waits in line (position %(position)s).",
                        title=chatter._chatter_text(title),
                        user=self.env.user.name,
                        position=job["position"],
                    )
                )
                continue
            job_id = job.get("id")
            already = bool(job_id) and job_id == chatter.last_job_id
            chatter._write_as_module({"status": "busy", "last_job_id": job_id})
            if not already:
                chatter.message_post(
                    body=chatter._chatter_text(
                        "%(title)s requested by %(user)s.", title=chatter._chatter_text(title), user=self.env.user.name
                    )
                )
        return True

    def action_open(self):
        """Open the instance's link in a new tab. Raises UserError when there is no http(s) link yet."""
        self.ensure_one()
        if not (self.url or "").startswith(("https://", "http://")):
            raise UserError(_("This instance has no link yet."))
        return {"type": "ir.actions.act_url", "url": self.url, "target": "new"}

    def action_start(self):
        """Button: start the instance on the panel (see _run)."""
        return self._run("start", "Start")

    def action_pause(self):
        """Button: pause the instance on the panel (see _run). Not for production instances (the panel asks to
        confirm that, which a connected app cannot)."""
        self._refuse_production()
        return self._run("pause", "Pause")

    def action_restart(self):
        """Button (team leads and administrators): restart the instance on the panel (see _run)."""
        self._check_team_lead()
        return self._run("restart", "Restart")

    def action_backup(self):
        """Button (team leads and administrators): take a backup of the instance on the panel (see _run)."""
        self._check_team_lead()
        return self._run("backup", "Back up")

    def _check_manager(self):
        """Raise AccessError unless the user is a Sudoo.sh administrator."""
        if not self.env.su and not self.env.user.has_group("sudoo_base.group_sudoo_manager"):
            raise AccessError(_("Only Sudoo.sh administrators can do this."))

    def _check_team_lead(self):
        """Raise AccessError unless the user is a Sudoo.sh team lead or administrator."""
        if not self.env.su and not self.env.user.has_group("sudoo_base.group_sudoo_team_lead"):
            raise AccessError(_("Only Sudoo.sh team leads and administrators can do this."))

    def action_extend(self):
        """Button (team leads and administrators): keep the instance one default lifetime longer, up to the
        panel record's longest lifetime. Also approves a request for more time. An instance without a lifetime, or
        with the longest one already, stays as it is. Raises AccessError or UserError.
        """
        self._check_team_lead()
        self.check_access_rights("read")
        self.check_access_rule("read")
        self._refuse_production()
        for instance in self:
            if instance.expired_at:
                raise UserError(
                    _("%s was stopped at the end of its lifetime; the panel gives no more time to it.", instance.name)
                )
            if not instance.lifetime_days:
                raise UserError(_("%s is kept until it is deleted; it needs no more time.", instance.name))
            server = instance.server_id
            if server.max_lifetime_days and instance.lifetime_days >= server.max_lifetime_days:
                raise UserError(
                    _(
                        "%(name)s already has the longest lifetime your administrator allows (%(days)s days).",
                        name=instance.name,
                        days=server.max_lifetime_days,
                    )
                )
            days = instance.lifetime_days + (server.default_lifetime_days or 14)
            if server.max_lifetime_days:
                days = min(days, server.max_lifetime_days)
            try:
                data = server._call("PATCH", instance._path(), body={"delete_after_days": days})
            except UserError as error:  # the panel limits how often and by how much a connected app may extend
                raise UserError(_("More time was not given. %s", error)) from error
            instance._apply(data or {})
            asked_by = instance.more_time_requested_by
            instance._write_as_module({"more_time_requested_by": False})
            chatter = instance._for_chatter()
            chatter.message_post(
                body=chatter._chatter_text("Lifetime extended to %s days.", days),
                partner_ids=asked_by.partner_id.ids,
            )
        return True

    def action_ask_more_time(self):
        """Button (any user who sees the instance): ask a team lead or an administrator for more time.

        The request is kept on the instance and the approvers (the team lead of the linked record, else the
        Sudoo.sh administrators of the company) are notified in the chatter. Returns True.
        """
        self.check_access_rights("read")
        self.check_access_rule("read")
        for instance in self:
            if instance.more_time_requested_by or instance.status == "deleted" or not instance.lifetime_days:
                continue
            instance._write_as_module({"more_time_requested_by": self.env.user.id})
            chatter = instance._for_chatter()
            chatter.sudo().message_post(
                body=chatter._chatter_text("%s asks for more time for this instance.", self.env.user.name),
                partner_ids=instance._approvers().partner_id.ids,
                author_id=self.env.user.partner_id.id,
            )
        return True

    def action_refuse_more_time(self):
        """Button (team leads and administrators): refuse a request for more time; the person who asked is told."""
        self._check_team_lead()
        self.check_access_rights("read")
        self.check_access_rule("read")
        for instance in self.filtered("more_time_requested_by"):
            asked_by = instance.more_time_requested_by
            instance._write_as_module({"more_time_requested_by": False})
            chatter = instance._for_chatter()
            chatter.message_post(
                body=chatter._chatter_text(
                    "More time was not given; the lifetime stays %s days.", instance.lifetime_days
                ),
                partner_ids=asked_by.partner_id.ids,
            )
        return True

    def _approvers(self):
        """Who decides on more time: the team leads of the linked record (sudoo.instance.mixin._sudoo_team_leads)
        who are Sudoo.sh team leads, else the company's Sudoo.sh administrators (people, not the system user)."""
        self.ensure_one()
        record = self._linked_record()
        leads = record._sudoo_team_leads() if record is not None else self.env["res.users"]
        leads = leads.filtered(lambda user: user.has_group("sudoo_base.group_sudoo_team_lead"))
        if leads:
            return leads
        root = self.env.ref("base.user_root")
        people = self.env["res.users"].sudo().search([("share", "=", False), ("id", "!=", root.id)])
        return people.filtered(
            lambda user: user.has_group("sudoo_base.group_sudoo_manager")
            and (not self.company_id or self.company_id in user.company_ids)
        )

    def action_send_link(self):
        """Button: open the linked record's e-mail composer with the instance's link for its customer.

        The text comes from the e-mail template "Sudoo.sh: demo link" (editable by administrators); it holds the
        instance's name and link only, never a password. Raises UserError when there is no linked record or link.
        """
        self.ensure_one()
        self.check_access_rights("read")
        self.check_access_rule("read")
        record = self._linked_record()
        if record is None or not hasattr(record, "message_post"):
            raise UserError(_("This instance is not linked to a record with a chatter."))
        if not (self.url or "").startswith(("https://", "http://")):
            raise UserError(_("This instance has no link yet."))
        record = record.with_env(self.env).sudo(False)
        record.check_access_rights("read")
        record.check_access_rule("read")
        template = self.env.ref("sudoo_base.mail_template_demo_link").sudo()
        subject = template._render_field("subject", self.ids)[self.id]
        body = template._render_field("body_html", self.ids)[self.id]
        customer = record._sudoo_customer()
        return {
            "type": "ir.actions.act_window",
            "res_model": "mail.compose.message",
            "view_mode": "form",
            "views": [(False, "form")],
            "target": "new",
            "context": {
                "default_model": record._name,
                "default_res_ids": record.ids,
                "default_composition_mode": "comment",
                "default_subject": subject,
                "default_body": body,
                "default_partner_ids": customer.ids,
                "mark_so_as_sent": False,
            },
        }

    def action_delete(self):
        """Button: ask the panel to delete each instance (administrators only).

        The panel takes a backup first. The record is marked busy; the sync marks it deleted once the panel
        no longer lists it. Raises AccessError for non-administrators and UserError when the panel refuses.
        """
        self._check_manager()
        self._refuse_production()
        for instance in self:
            instance.server_id._call("DELETE", instance._path(), body={"confirm": instance.name})
            instance._write_as_module({"status": "busy"})
            chatter = instance._for_chatter()
            chatter.message_post(
                body=chatter._chatter_text("Deletion requested by %s; a backup is taken first.", self.env.user.name)
            )
        return True

    def action_open_record(self):
        """Open the record (ticket, opportunity, task...) this instance was made for."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": self.res_model,
            "res_id": self.res_id,
            "view_mode": "form",
            "target": "current",
        }

    # ------------------------------------------------------------------ keeping in step with the panel

    def _apply(self, data):
        """Copy what the panel says about the instance onto the record."""
        self.ensure_one()
        self = self._for_chatter()  # the lines this writes (tracking, the ready notice) use the chatter language
        odoo, git, settings = data.get("odoo") or {}, data.get("git") or {}, data.get("settings") or {}
        values = {
            "status": data.get("status") if data.get("status") in dict(STATUSES) else "unknown",
            "url": data.get("url") if str(data.get("url") or "").startswith(("https://", "http://")) else False,
            "odoo_version": odoo.get("version") or False,
            "edition": odoo.get("edition") or False,
            "source": data.get("source") or False,
            "repository": git.get("repository") or False,
            "branch": git.get("branch") or False,
            "lifetime_days": settings.get("delete_after_days") or 0,
            "stage": data.get("stage") if data.get("stage") in dict(STAGES) else False,
            "auto_update": bool(settings.get("auto_update")),
            "expired_at": _utc(data.get("expired_at")),
            "waiting_for_capacity": False,
            "panel_created_at": _utc(data.get("created_at")),
            "panel_created_by": data.get("created_by") or False,
        }
        was_creating, waited = self.status == "creating", self.ready_wait
        self._write_as_module({key: value for key, value in values.items() if self[key] != value})
        if self.status == "creating" or not (was_creating or waited):
            return
        if self.status in READY:
            if self.url or waited >= READY_LINK_SYNCS:
                self._write_as_module({"ready_wait": 0})
                self._notify_ready()
            else:  # ready, but the panel has no link for it yet: told at the next sync, with the link by then
                self._write_as_module({"ready_wait": waited + 1})
        elif self.status == "deleted":
            self._write_as_module({"ready_wait": 0})
        elif not waited:  # left "creating" for starting or working: told when it is ready
            self._write_as_module({"ready_wait": 1})

    def _is_same_instance(self, data):
        """Whether the instance the panel lists under this record's name is the one the record was made for, and not
        a later one with the same name: the panel's creation time tells. A creation that waits for room starts when
        there is some; any other one is created on the panel within CAPACITY_WAIT_HOURS of its record."""
        self.ensure_one()
        created = _utc(data.get("created_at"))
        if not created or (self.waiting_for_capacity and not self.panel_created_at):
            return True
        if self.panel_created_at:
            return abs(created - self.panel_created_at) <= timedelta(seconds=1)
        return created - (self.create_date or created) <= timedelta(hours=CAPACITY_WAIT_HOURS)

    def _is_new_from_sync(self):
        """Whether the sync made this record a moment ago, for an instance nobody in Odoo asked for so far."""
        self.ensure_one()
        recent = fields.Datetime.now() - timedelta(minutes=NEW_RECORD_MINUTES)
        return (
            self.status != "deleted"
            and not (self.user_id or self.res_model or self.last_job_id)
            and self.create_date >= recent
        )

    def _mark_deleted(self):
        """Record that the panel has these instances no more, and say so in their chatter."""
        for instance in self:
            chatter = instance._for_chatter()
            chatter._write_as_module({"status": "deleted", "url": False})
            chatter.message_post(body=chatter._chatter_text("This instance was deleted on the panel."))

    def _release_name(self):
        """Give the name of instances that are gone back, for a new record: a later instance with the same name has
        nothing to do with the people, the record and the chatter of the earlier one. The earlier record keeps them,
        with its own number after the name."""
        for instance in self:
            if instance.status != "deleted":
                instance._mark_deleted()
            instance._for_chatter()._write_as_module(
                {"name": f"{instance.name} #{instance.id}", "more_time_requested_by": False}
            )
        self.flush_recordset(["name"])  # the unique name is free before the new record is created

    def _notify_ready(self):
        """Tell the record the instance was made for (sudoo.instance.mixin) that it is ready."""
        self.ensure_one()
        self = self._for_chatter()  # the ready line uses the chatter language, not the sync runner's
        self.message_post(body=_("Ready: %s", self.url or self.name))
        if self.res_model and self.res_id and self.res_model in self.env:
            record = self.env[self.res_model].browse(self.res_id).exists()
            if record and hasattr(record, "_sudoo_on_instance_ready"):
                record._sudoo_on_instance_ready(self)

    @api.model
    def _sync_servers(self, servers):
        """Bring the instance records of `servers` in step with what each panel lists.

        Creates records for instances made outside Odoo, updates known ones (see _apply) and marks the ones
        the panel no longer lists as deleted. A later instance with the name of an earlier one gets its own record
        (see _is_same_instance). Every page of the list is read (500 instances per page). Entries
        whose name is not a valid instance name are skipped. Raises UserError when a panel cannot be read.
        """
        for server in servers:
            listed = self._list_all(server)
            known = {
                instance.name: instance
                for instance in self.with_context(active_test=False).search([("server_id", "=", server.id)])
            }
            # instances made outside Odoo have no requester: their creation line uses the company's language
            lang = server.company_id.partner_id.lang if server.company_id else None
            creator = self.sudo().with_context(lang=lang) if lang else self.sudo()
            for data in listed:
                if not isinstance(data, dict) or not INSTANCE_NAME_RE.match(str(data.get("name") or "")):
                    continue  # never store what is not an instance of the panel
                instance = known.pop(data["name"], None)
                if instance and not instance._is_same_instance(data):
                    instance._release_name()
                    instance = None
                instance = instance or creator.create(
                    {"name": data["name"], "server_id": server.id, "user_id": False, "status": "unknown"}
                )
                instance._apply(data)
            cutoff = fields.Datetime.now() - timedelta(hours=CAPACITY_WAIT_HOURS)
            for gone in known.values():
                if gone.status == "creating" and gone.waiting_for_capacity and gone.create_date > cutoff:
                    continue  # waiting in the panel's capacity queue: not listed until it starts
                if gone.status != "deleted":
                    gone._mark_deleted()

    @api.model
    def _list_all(self, server):
        """Every instance the panel lists, reading page after page until meta.total is reached."""
        listed, offset = [], 0
        for _page in range(SYNC_MAX_PAGES):
            data, meta = server._call(
                "GET", "/instances", params={"limit": SYNC_PAGE, "offset": offset}, with_meta=True
            )
            page = data if isinstance(data, list) else []
            listed += page
            offset += len(page)
            total = meta.get("total") if isinstance(meta.get("total"), int) else None
            if len(page) < SYNC_PAGE or (total is not None and offset >= total):
                break
        return listed

    @api.model
    def _cron_sync(self):
        """Scheduled action (data/ir_cron.xml): sync every panel. A panel that fails is logged and skipped, so one
        unreachable panel does not stop the others.
        """
        for server in self.env["sudoo.server"].search([]):
            try:
                self._sync_servers(server)
            except (PanelError, UserError) as error:
                _logger.warning("Sudoo.sh: could not read the instances of %s: %s", server.name, error)

    # ------------------------------------------------------------------ the linked record's life

    @api.model
    def _cron_record_lifecycle(self):
        """Scheduled action (data/ir_cron.xml): pause the instances of records that are closed.

        When the linked record is won, lost, done or closed (sudoo.instance.mixin._sudoo_is_closed), the date is
        kept and the record's chatter says when its instances will be paused; after the panel record's
        pause_after_closed_days (3 by default; 0: never) the instance is paused. The panel deletes it when its
        lifetime ends. A record opened again clears the date. A panel that fails is logged and skipped.
        """
        now = fields.Datetime.now()
        instances = self.sudo().search([("res_model", "!=", False), ("status", "not in", ("deleted", "creating"))])
        for instance in instances:
            days = instance.server_id.pause_after_closed_days
            record = instance._linked_record()
            if record is None or not days or instance.stage == "production":  # production is never paused from Odoo
                continue
            closed = record._sudoo_is_closed()
            if not closed:
                if instance.record_closed_at:
                    instance._write_as_module({"record_closed_at": False, "paused_for_record": False})
                continue
            if not instance.record_closed_at:
                instance._write_as_module({"record_closed_at": now})
                if hasattr(record, "message_post"):
                    lang = instance._chatter_lang()
                    (record.with_context(lang=lang) if lang else record).message_post(
                        body=instance._chatter_text(
                            "The instance %(name)s will be paused in %(days)s days, as this record is closed.",
                            name=instance.name,
                            days=days,
                        )
                    )
                continue
            if (
                not instance.paused_for_record
                and instance.status == "online"
                and instance.record_closed_at + timedelta(days=days) <= now
            ):
                try:
                    instance._run("pause", "Pause")
                except (PanelError, UserError) as error:
                    _logger.warning("Sudoo.sh: could not pause %s: %s", instance.name, error)
                    continue
                instance._write_as_module({"paused_for_record": True})
                if hasattr(record, "message_post"):
                    lang = instance._chatter_lang()
                    message = (
                        instance._chatter_text(
                            "The instance %(name)s was paused, as this record is closed. "
                            "It is deleted when its lifetime ends (%(days)s days).",
                            name=instance.name,
                            days=instance.lifetime_days,
                        )
                        if instance.lifetime_days
                        else instance._chatter_text(
                            "The instance %s was paused, as this record is closed.", instance.name
                        )
                    )
                    if lang:
                        record = record.with_context(lang=lang)
                    record.message_post(body=message)
