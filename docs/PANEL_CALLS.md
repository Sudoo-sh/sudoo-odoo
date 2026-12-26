# Panel calls

The Sudoo.sh apps for Odoo talk to a panel through one class, `PanelClient` (`sudoo_base/services/panel_client.py`),
and one method, `sudoo.server._call(method, path, ...)`. This page lists every call the code makes. The panel's own
API is described in the [Panel API](https://github.com/Sudoo-sh/sudoo.sh/blob/main/docs/PANEL_API.md); this page says
what these apps send and how they read the answer.

The apps open no route in Odoo. They add no controller and no webhook. Everything goes from Odoo to the panel.

## Every request

- The address is the panel address plus `/api/v1` plus the path below.
- The headers are `Authorization: Bearer <token>`, `X-Sudoo-Timestamp`, `X-Sudoo-Nonce`, `X-Sudoo-Signature` and
  `Accept: application/json`. A body is JSON, sent with `Content-Type: application/json`.
- The signature is `sha256=` and the HMAC-SHA256, with the signing secret, of these lines: the timestamp, the nonce,
  the method, the path with its query, the SHA-256 of the body and, when set, the Odoo user's login.
- `X-Sudoo-Acting-For` carries the login of the Odoo user (letters, digits and `. _ @ + -`, at most 120
  characters), and is signed. If the panel refuses it with 401, the app sends the request once more without it and
  stops sending it for that panel (`acting_for_unsupported`). Changing the address, token or secret tries it again.
- A change that is safe to send twice carries `Idempotency-Key` (16 to 64 letters, digits, `-` and `_`).
- A request waits at most 20 seconds. Redirects are never followed. An answer over 2 MB is refused.

## Calls

All calls need a token with the **Instances** scope (or **write**). What a token may do is decided by the panel.

| Call | Made by | Who in Odoo | Body or query | Answer used |
| :--- | :--- | :--- | :--- | :--- |
| `GET /versions` | **Test connection**, **Read instances now** | Administrator | none | A list of `version` and `enterprise` |
| `GET /instances` | The scheduled action every minute, **Read instances now** | Administrator (the button), or the system (the scheduled action) | `limit` 500, `offset` | `data` (the instances) and `meta` (the total) |
| `GET /instance-quota` | The **New instance** window | Anyone who may create | none | `max_instances` and `instances`, for the line "The panel can take N more of its M instances" |
| `POST /instances` | **Create** in the **New instance** window | User, team lead, administrator | `version`, `edition`, `delete_after_days` (the lifetime), `demo`; `name` when given (cut to 40 characters, only letters, digits, space, `.`, `_` and `-`); for a repository `repo`, `branch` and `install_modules`; `modules` when set. With `Idempotency-Key` | A job (`id`, `instance`). No job id means the panel has no room and the request waits in its line |
| `POST /instances/<name>/actions/start` | **Start** | User and above | `{}` with `Idempotency-Key` | A job |
| `POST /instances/<name>/actions/pause` | **Pause**, and the pause of a closed record | User and above (not a production instance) | `{}` with `Idempotency-Key` | A job |
| `POST /instances/<name>/actions/restart` | **Restart** | Team lead and above | `{}` with `Idempotency-Key` | A job |
| `POST /instances/<name>/actions/backup` | **Back up** | Team lead and above | `{}` with `Idempotency-Key` | A job |
| `PATCH /instances/<name>` | **Give more time** | Team lead and above (not a production instance) | `{"delete_after_days": N}`, where N is the instance's lifetime plus the default lifetime, at most the longest lifetime. Not sent for an instance that has it already or has no lifetime | The instance |
| `DELETE /instances/<name>` | **Delete** | Administrator (not a production instance) | `{"confirm": "<name>"}` | none (204) |

`<name>` must match `^[a-z0-9][a-z0-9-]{0,30}$`. The app refuses anything else before it sends a request, because the
name becomes part of the address.

## Errors

The app turns a refusal into a message in the user's language. The kinds are:

| Kind | When | Message |
| :--- | :--- | :--- |
| `incomplete` | The address, token or secret is empty | The panel's address, API token and signing secret are all needed. |
| `unreachable` | No answer: DNS, connection, certificate, timeout | The panel at `<host>` could not be reached (`<reason>`). |
| `too_large` | The answer is over 2 MB | The panel at `<host>` sent an answer that is too large. |
| `redirect` | The panel answered 3xx | The panel at `<host>` answered with a redirect. Check the panel address. |
| `busy` | 503 with `Retry-After`, still after the retries | The panel is busy. Try again in a few seconds. |
| `refused` | Any other status of 400 or more | The panel refused this: `<detail>` (the panel's `detail`, else its `title`) |
| `bad_name` | The instance name does not match the rule above | This is not a valid instance name. |

Before it gives up on a busy panel, the app waits the panel's `Retry-After` (at most the system parameter
`sudoo_base.busy_wait_max_seconds`, 10 seconds by default) and asks again, up to twice. It does this only for `GET`
and for calls with an `Idempotency-Key`.

## Sent twice

A double click on **Create** or on an instance button is harmless. The app keeps a hash of the creation request
for the user, and opens the instance it already made. For a button, the panel answers the second request with the
job already running, and the app posts nothing twice.

## One record for one instance

An instance that is created under a name used before gets a record of its own. The app tells the two apart by the
panel's `created_at`. The earlier record keeps its person, its linked record and its chatter, is marked as deleted, and
gets its number after the name (`sales-demo #12`), so it never sends anything about the new instance.
