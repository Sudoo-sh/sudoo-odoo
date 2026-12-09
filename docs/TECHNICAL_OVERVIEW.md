# Sudoo.sh for Odoo: Technical Overview

_Odoo 20.0 · repository Sudoo-sh/sudoo-odoo, branch 20.0 · 4 modules · version 20.0.1.2.0 · Odoo Proprietary License v1.0 (OPL-1), free to use · December 2026_

## 1. What this repository does

A company that runs a Sudoo.sh panel wants its people to get Odoo instances without leaving Odoo: a salesperson needs a demo for a prospect, a developer needs a branch running before it is merged, a support agent needs a copy to reproduce a ticket. An administrator connects the panel once and decides what users may create. Users then ask for an instance from a menu or from the opportunity, task or ticket; Odoo asks the panel through its signed API, follows the instance every minute, posts the link when it is ready, and offers open, start, pause, restart, back up, give more time and delete. The panel deletes the instance when its lifetime is over.

## 2. How it is put together

One module owns everything that talks to the panel; the three app modules only add buttons to a business record through a mixin. Nothing in Odoo calls the panel except `sudoo.server._call`, which goes through the one panel client.

| Module | What it does | Builds on |
| :--- | :--- | :--- |
| sudoo_base | Panels and their rules (`sudoo.server`, `sudoo.server.version`), presets, instances (`sudoo.instance`, with chatter), the New instance wizard (`sudoo.instance.create`), the mixin, the panel client, the scheduled actions (a sync every minute, and an hourly pause of the instances of closed records). | base, mail |
| sudoo_crm | Create demo, Send demo link and the Instances smart button on opportunities. | sudoo_base, crm |
| sudoo_project | Test instance and the smart button on tasks (repository source preset). | sudoo_base, project |
| sudoo_helpdesk | Test instance and the smart button on tickets. | sudoo_base, helpdesk (Enterprise) |

## 3. The panel client

- Signed requests (`services/panel_client.py`): bearer token, timestamp, one-time nonce and an HMAC-SHA256 signature over timestamp, nonce, method, path and the body's SHA-256, as the panel's API describes. The acting Odoo login is sent in `X-Sudoo-Acting-For` and signed as a sixth line; a panel that predates it answers 401 once, the module retries without it and remembers that per panel.
- Defensive by default: 20 s timeout, redirects are refused, answers above 2 MB are refused, instance names must match the panel's rule before they become part of an address, and only http(s) links are stored. Panel errors become a UserError in the user's language, with the panel's own detail.
- Instance passwords are protected in panel 3.8. No screen, field or e-mail of these apps reads or shows one.

## 4. For developers: adding instances to your own model

Depend on `sudoo_base` and inherit `sudoo.instance.mixin`. Override `_sudoo_instance_defaults` to preset the wizard and `_sudoo_on_instance_ready` to react when the instance is ready (by default the link is posted in the chatter). Add `action_sudoo_create_instance` to the header and `action_sudoo_view_instances` as a smart button with xpath. Never call the panel with requests: use `server._call`. Tests patch `PanelClient.request` (see `tests/test_access.py`). The Developer Guide in docs/ has the details; your module may use any licence but must not copy code from these modules (OPL-1).

## 5. Security

- Groups, under the privilege Sudoo.sh: User, Team lead and Administrator. A user sees the instances they created and those of records they can open; a team lead also the instances of their team; an administrator all instances of the company's panels.
- Access: instances change only through the module (`_write_as_module`) after the checks of the action that asked. Restart, back up and give more time are for team leads and administrators, delete is for administrators, and these are checked in code too.
- Record rules: panels, versions and instances are limited to the user's companies.
- Secrets: token and signing secret are fields restricted to administrators, read with `sudo()` only to sign.
- Policy checks: the wizard offers only what the panel record allows, and the policy is checked again on Create (source, repository address, version, edition, demo data, lifetime and instances per person). The panel address must be https (http only for localhost).
- Production instances cannot be paused, deleted or given more time from Odoo; the buttons are hidden and the panel is the place for them.

## 6. Tests and checks

- Automated tests on every version branch, with the official Odoo images, each on a fresh database with sudoo_base, sudoo_crm and sudoo_project, once in English and once in a database created in Arabic (ar_001). They cover the signature, refusals, redirects, large answers and bad names, every policy rule, who sees which instance, presets, a creation or action sent twice, a busy panel, the capacity queue and the production rules.
- CI on GitHub installs the apps and runs the tests; a code-style job runs black, ruff and the XML and YAML checks through pre-commit.
- Not run: sudoo_helpdesk (needs Enterprise) and a live Sudoo.sh panel. Tests use a patched client, screenshots a stand-in panel with sample data.

```
odoo -d test -i sudoo_base,sudoo_crm,sudoo_project --test-enable --test-tags /sudoo_base,/sudoo_crm,/sudoo_project --stop-after-init
```

## 7. Versions, and what to keep in mind

- Versions: module version 20.0.1.2.0 (works with Sudoo.sh panel 3.8, checked against 3.8.6). The apps are also published for Odoo 17.0, 18.0 and 19.0 (branches of the same name); this documentation describes 20.0. The instances themselves can be any version the panel offers.
- Token scope: setup asks for an Instances token, the panel's least-privilege scope for connected apps.
- Who acted: panels older than the acting-for header do not record the Odoo user; Odoo's chatter does. Instances refresh every minute.
- The Module Completeness Checklist lists every remaining item with its reason.
