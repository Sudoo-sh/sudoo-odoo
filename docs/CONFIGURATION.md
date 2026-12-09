# Configuration reference

Every setting of the Sudoo.sh apps for Odoo, as the code has it. Where the settings live: **Sudoo.sh →
Configuration → Panels** (one record per panel), **Presets**, and one system parameter.

"Live" means the new value is used the next time something reads it. Nothing in these apps needs an Odoo restart or
a module update to change a setting.

## Panels (`sudoo.server`)

Who may change: administrators (the **Administrator** group of Sudoo.sh). The API token and the signing secret are
readable by administrators only.

### Connection

| Setting (label) | Meaning | Default | Range | Live or restart | Who may change |
| :--- | :--- | :--- | :--- | :--- | :--- |
| Name (`name`) | What you call the panel | none (required) | any text | Live | Administrator |
| Sequence (`sequence`) | Order in lists | 10 | whole number | Live | Administrator |
| Active (`active`) | Archive a panel to hide it | on | on or off | Live | Administrator |
| Panel address (`url`) | The panel's web address, for example `https://panel.example.com` | none (required) | `https://`; `http://` only for `localhost`, `127.0.0.1` and `::1` | Live | Administrator |
| API token (`token`) | The token made on the panel's **API tokens** page. Scope **Instances** is enough | none | text | Live | Administrator |
| Signing secret (`secret`) | The secret shown once with the token | none | text | Live | Administrator |

All three of address, token and secret are needed to send a request. Without them the app says so and sends nothing.
Changing the address, the token or the secret makes the app try the signed "acting for" line again (see
`acting_for_unsupported` in the [panel calls](PANEL_CALLS.md)).

### What users may create

| Setting (label) | Meaning | Default | Range | Live or restart | Who may change |
| :--- | :--- | :--- | :--- | :--- | :--- |
| Plain Odoo (`allow_plain`) | Users may create a plain Odoo instance | on | on or off | Live | Administrator |
| From a GitHub repository (`allow_repository`) | Users may create an instance from a GitHub branch | on | on or off | Live | Administrator |
| Enterprise edition (`allow_enterprise`) | Users may choose Enterprise, for versions where the panel has it | on | on or off | Live | Administrator |
| Demo data (`allow_demo_data`) | Users may load demo data | on | on or off | Live | Administrator |
| Odoo versions (`version_ids`) | The versions users may pick. The list is read from the panel (**Test connection** or **Read instances now**): new versions are added as allowed, versions the panel no longer offers are removed | read from the panel | one line per version, each allowed or not | Live | Administrator |
| Default lifetime (days) (`default_lifetime_days`) | How long a new instance lives. **More time** adds this many days | 14 | 1 up to the longest lifetime; 0 or more when the longest lifetime is 0 | Live | Administrator |
| Longest lifetime (days) (`max_lifetime_days`) | The most a user may choose, and the most **More time** gives | 90 | 0 or more. 0 means no limit | Live | Administrator |
| Instances per person (`max_instances_per_user`) | How many instances one Odoo user may have at a time. The panel's own limits apply too | 0 | 0 or more. 0 means no limit | Live | Administrator |
| Pause after the record is closed (days) (`pause_after_closed_days`) | When an opportunity is won or lost, a task is done or a ticket is closed, its instances are paused this many days later | 3 | 0 or more. 0 means never paused for this | Live | Administrator |

The app refuses a negative value, and a default lifetime that is 0 or above a longest lifetime that is set:
"Lifetimes and limits cannot be negative." and "The default lifetime must be between 1 day and the longest
lifetime."

Every rule is checked when the user clicks **Create**, not only in the form.

## Presets (`sudoo.preset`)

A preset is a ready-made instance. Who may change: administrators.

| Setting (label) | Meaning | Default | Range | Live or restart | Who may change |
| :--- | :--- | :--- | :--- | :--- | :--- |
| Name (`name`) | What users see, for example "Sales demo, Odoo 20". Translatable | none (required) | any text | Live | Administrator |
| Sequence (`sequence`) | Order in lists | 10 | whole number | Live | Administrator |
| Active (`active`) | Archive a preset to hide it | on | on or off | Live | Administrator |
| Panel (`server_id`) | The panel it creates instances on | none (required) | a panel | Live | Administrator |
| Offered in (`app`) | Where the preset is offered. The CRM, Project and Helpdesk apps add their own choice, with the teams or projects it is offered to | Everywhere | Everywhere, or what an installed app adds | Live | Administrator |
| Instance name, shown as **Name** in the form (`instance_name`) | Used when the record gives no name. Empty: the panel names it after the version | empty | a valid instance name | Live | Administrator |
| Odoo version (`version_id`) | The version to create | none (required) | a version of the panel | Live | Administrator |
| Edition (`edition`) | Community or Enterprise | Community | Community, Enterprise | Live | Administrator |
| Source (`source`) | Plain Odoo, or a GitHub repository | Plain Odoo | Plain Odoo, From a GitHub repository | Live | Administrator |
| Repository (`repository`) | The GitHub repository, for example `https://github.com/acme/odoo-addons` | empty. Needed when the source is a repository | a GitHub address | Live | Administrator |
| Branch (`branch`) | The branch of the repository | `main` | a branch name | Live | Administrator |
| Install the repository's modules (`install_modules`) | Install the repository's modules when the instance is created | on | on or off | Live | Administrator |
| Modules (`modules`) | More modules to install | empty | technical names (a-z, 0-9 and `_`, at most 64 characters each), separated by commas | Live | Administrator |
| Load demo data (`demo_data`) | Load Odoo's demo data | on | on or off | Live | Administrator |
| Lifetime (days) (`lifetime_days`) | How long the instance lives | 14 | 0 or more. 0 keeps it until someone deletes it | Live | Administrator |
| Users may change it (`allow_changes`) | Off: users only pick the preset and click **Create**. On: they may also change the version, edition, repository and branch, within what the panel allows | off | on or off | Live | Administrator |

A preset is checked when it is saved: modules must be technical names ("Modules: technical names only (a-z, 0-9 and
_), separated by commas."), the lifetime cannot be negative, and a repository preset needs the repository's address.

## System parameter

| Parameter | Meaning | Default | Range | Live or restart | Who may change |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `sudoo_base.busy_wait_max_seconds` | The longest the app waits before asking a busy panel again, whatever the panel's `Retry-After` says | 10 (used when the parameter is not set or not a number) | 0 to 30. A value outside this is brought inside it. 0 means never wait | Live (read on each request) | A user with access to system parameters (developer mode, **Settings → Technical → Parameters → System Parameters**) |

A busy panel is asked again at most twice, and only for reading and for requests that are safe to send twice
(creating an instance and instance buttons).

## Fixed values

These are in the code and are not settings. To change one, change the code.

| Value | What it is |
| :--- | :--- |
| 20 seconds | How long one request to a panel may take before the app gives up |
| 2 MB | The largest answer the app accepts from a panel |
| Every minute | How often the app reads the instances from each panel (scheduled action **Sudoo.sh: read instances from the panels**) |
| Every hour | How often the app looks for closed records whose instances must be paused (scheduled action **Sudoo.sh: pause the instances of closed records**) |
| 500 | Instances read in one answer; the app reads up to 100 pages |
| 24 hours | How long a new instance that the panel has not listed yet (it waits in the panel's line for room) is kept before the app marks it deleted |

The two scheduled actions are in **Settings → Technical → Automation → Scheduled Actions**. With developer mode on, an
administrator may change how often they run or switch them off.

## Groups

The groups are in **Settings → Users**, under **Sudoo.sh**. Each one includes the one above it.

| Group | Sees | Can do |
| :--- | :--- | :--- |
| User | The instances they created, and those of the records they may open | Create, open, start, pause, ask for more time, send the demo link |
| Team lead | Also the instances of their teams | Also restart, back up, give or refuse more time |
| Administrator | Every instance of the company, and the panels and presets | Everything, including connecting panels, presets and deleting |
