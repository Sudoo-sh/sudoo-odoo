# Changelog

All notable changes to the Sudoo.sh apps for Odoo. Versions follow Odoo's scheme: `<Odoo series>.<major>.<minor>.<patch>`.

## 1.1.0 (2026-11-28)

For Odoo 20.0, 19.0, 18.0 and 17.0 (`<series>.1.1.0`). Works with Sudoo.sh panel 3.7.1; older panels keep working.

### Upgrade notes

- **Sudoo.sh / User sees less.** A User used to see every instance of the company; now only the instances they created
  and those of the opportunities, tasks and tickets they may open. Give **Team lead** (new: also the instances of the
  sales teams they lead, the projects they manage and the helpdesk teams they belong to) or **Administrator** (every
  instance) to people who need more. Existing Administrators become Team leads too; nothing else changes for them.
  Instances created directly in the panel (no requester in Odoo, no linked record) are now seen by administrators only.
- **Restart, Back up and more time** are for Team leads and Administrators. Users **Ask for more time** instead of
  extending; **Extend lifetime** is now **Give more time**.
- **Presets.** Without presets the New instance window works as before. Once an administrator adds a preset offered
  for a record, users must pick a preset (one step: preset, Create); only administrators fill in every field.
- **Instances of closed records are paused** 3 days after the opportunity is won or lost, the task done or the ticket
  closed (the panel record's new **Pause after the record is closed**; 0 turns it off).

### Added

- Roles: User, Team lead (new) and Administrator, enforced by record rules (not only menus), with multi-company rules
  kept. **My instances** for everyone, **All instances** for team leads and administrators; technical fields (panel,
  source, repository, branch) shown to team leads and administrators only.
- Presets (**Configuration → Presets**): panel, Odoo version, edition, name, plain Odoo or repository and branch, more
  modules, demo data and lifetime; offered everywhere or in CRM, Project or Helpdesk, and per sales team, project or
  helpdesk team; "Users may change it" lets users adjust version, edition, repository and branch.
- **Ask for more time** (users), answered with **Give more time** or **Refuse more time** by the record's team lead
  or, without one, the Sudoo.sh administrators; both sides are told in the chatter.
- **Send demo link**: the linked record's e-mail window, addressed to its customer, with the instance's name and link
  from the editable template "Sudoo.sh: demo link". Never a password.
- Closed records: a new hourly scheduled action pauses their instances after the set days and says so in the record's
  chatter; a record opened again is followed again. New hooks on `sudoo.instance.mixin`: `_sudoo_is_closed`,
  `_sudoo_team_domain`, `_sudoo_team_leads`, `_sudoo_customer`, `_sudoo_preset_domain`.
- Arabic summary of the roles and this release: `docs/USER_MANUAL_AR.md`.

### Changed (Sudoo.sh panel 3.7)

- **A busy panel** (503 with `Retry-After`, panel 3.7.0): Odoo waits what the panel asks, at most 10 seconds (system
  parameter `sudoo_base.busy_wait_max_seconds`, 0 to 30), and asks again at most twice, for reading and for changes
  sent with an idempotency key (Create and the instance buttons). Otherwise the user sees "The panel is busy. Try
  again in a few seconds.", in their language.
- **The same request sent twice** (panel 3.7.1 answers it with the job already running): a double click on Create or
  on an instance button opens the same instance, without an error, a second record or a second chatter message. A
  name the panel uses again after a deletion reuses the old record instead of failing.
- **More than 500 instances**: the sync reads every page of the panel's list (`meta.total`) instead of marking the
  instances after the first 500 as deleted.
- Create sends the preset's extra `modules` to the panel.

### Not changed

- The module does not read `/healthz` (`degraded`) or the panel's invitations (`meta.existing`, `meta.username`), so
  those 3.7 changes need nothing here.

### Formatting

- Formatting setup: an `.editorconfig` for every editor, plus the existing black and ruff checks run unchanged; no
  file was reformatted. No behaviour change.
- Every Python module, class and public method has a docstring; interrogate checks the coverage (at least 90%) in
  pre-commit.

## 1.0.0 (2026-11-16)

First release, for Odoo 20.0, 19.0, 18.0 and 17.0 (`<series>.1.0.0`). Use a panel token with the **Instances** scope.

### Sudoo.sh Instance Manager (`sudoo_base`)

- Connect one or more Sudoo.sh panels with an API token and signing secret; every request is signed.
- What users may create, per panel: plain Odoo and/or GitHub repositories, Enterprise, demo data, the allowed Odoo
  versions (read from the panel), the default and longest lifetime, and instances per person.
- New instance wizard that offers only what is allowed, says what is not, shows the panel's remaining capacity, and
  checks every rule again on Create.
- Instance list and form, refreshed every minute: Open, Start, Pause, Restart, Back up; administrators extend
  lifetimes and delete.
- `sudoo.instance.mixin` with `_sudoo_instance_defaults` and `_sudoo_on_instance_ready` to add instances to any model.
- Two access levels (User, Administrator), read-only instances for users, multi-company rules.
- English and Arabic.

### Sudoo.sh CRM Demos (`sudoo_crm`), Project Tests (`sudoo_project`), Helpdesk Tests (`sudoo_helpdesk`)

- Create demo on opportunities; Test instance on tasks and tickets; Instances smart buttons; the link is posted in
  the record's chatter when the instance is ready.
- Helpdesk needs Odoo Enterprise; it was not tested on an Enterprise database.
