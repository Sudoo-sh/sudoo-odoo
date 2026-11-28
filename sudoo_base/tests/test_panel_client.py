# Part of Sudoo.sh. Proprietary: see the LICENSE file for full copyright and licensing details.
"""The panel client: request signing, refused redirects and large answers, the panel's error messages,
a busy panel (503 with Retry-After), lists read page by page, and the ready notification. requests.request is
patched, so no network is used.
"""

import hashlib
import hmac
import json
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from ..services.panel_client import PanelClient, PanelError, instance_path


class FakeRaw:
    """Stands in for the raw stream of a requests answer."""

    def __init__(self, content):
        """Keep the bytes the stream returns."""
        self.content = content

    def read(self, size, decode_content=True):
        """At most `size` bytes, like urllib3's read."""
        return self.content[:size]


class FakeAnswer:
    """Stands in for a requests answer with a status and a JSON (or raw) body."""

    def __init__(self, status, payload, content=None, headers=None):
        """Answer `status` with `payload` as JSON, or `content` as is, and `headers`."""
        self.status_code, self.reason = status, "Reason"
        self.raw = FakeRaw(content if content is not None else json.dumps(payload).encode())
        self.headers = headers or {}


BUSY = {"title": "Service Unavailable", "detail": "The panel is busy. Try again in a few seconds."}


@tagged("post_install", "-at_install")
class TestPanelClient(TransactionCase):
    """The panel client and the ready notification, without a network."""

    def test_signature_follows_the_panel_api(self):
        """The URL, bearer token, acting-for header and HMAC signature match the panel API's rules."""
        client = PanelClient("https://panel.example.com/", "sudoo_token", "secret", acting_for="jane")
        with patch("requests.request", return_value=FakeAnswer(200, {"data": []})) as sent:
            self.assertEqual(client.get("/instances", params={"limit": 5}), [])
        method, url = sent.call_args.args
        headers = sent.call_args.kwargs["headers"]
        self.assertEqual((method, url), ("GET", "https://panel.example.com/api/v1/instances?limit=5"))
        text = "\n".join(
            (
                headers["X-Sudoo-Timestamp"],
                headers["X-Sudoo-Nonce"],
                "GET",
                "/api/v1/instances?limit=5",
                hashlib.sha256(b"").hexdigest(),
                "jane",
            )
        )
        expected = "sha256=" + hmac.new(b"secret", text.encode(), hashlib.sha256).hexdigest()
        self.assertEqual(headers["X-Sudoo-Signature"], expected)
        self.assertEqual(headers["Authorization"], "Bearer sudoo_token")
        self.assertEqual(headers["X-Sudoo-Acting-For"], "jane")

    def test_redirects_large_answers_and_bad_names_are_refused(self):
        """Redirects and oversized answers raise PanelError, redirects are never followed, and bad instance names
        never reach the address.
        """
        client = PanelClient("https://panel.example.com", "t", "s", acting_for="Jane Doe <x>")
        self.assertEqual(client.acting_for, "JaneDoex")
        with (
            patch("requests.request", return_value=FakeAnswer(302, {})),
            self.assertRaisesRegex(PanelError, "redirect"),
        ):
            client.get("/versions")
        with (
            patch("requests.request", return_value=FakeAnswer(200, None, b"x" * (3 * 1024 * 1024))),
            self.assertRaisesRegex(PanelError, "too large"),
        ):
            client.get("/instances")
        with patch("requests.request", return_value=FakeAnswer(200, {"data": []})) as sent:
            client.get("/versions")
        self.assertFalse(sent.call_args.kwargs["allow_redirects"])
        for bad in ("../tokens", "a/b", "", "UPPER", "x" * 40):
            with self.assertRaises(PanelError):
                instance_path(bad)

    def test_refusal_carries_the_panel_message(self):
        """A 4xx answer raises PanelError with the panel's detail."""
        client = PanelClient("https://panel.example.com", "t", "s")
        answer = FakeAnswer(409, {"title": "Conflict", "detail": "This instance is still being created."})
        with patch("requests.request", return_value=answer), self.assertRaises(PanelError) as raised:
            client.post("/instances/x/actions/restart")
        self.assertIn("still being created", str(raised.exception))
        self.assertEqual(raised.exception.status, 409)

    def test_ready_instance_notifies_its_record(self):
        """When a creating instance comes online, its link is posted on the instance."""
        server = self.env["sudoo.server"].create({"name": "Panel", "url": "https://panel.example.com"})
        partner = self.env["res.partner"].create({"name": "Prospect"})
        instance = self.env["sudoo.instance"].create(
            {"name": "demo", "server_id": server.id, "res_model": "res.partner", "res_id": partner.id}
        )
        instance._apply({"status": "online", "url": "https://demo.example.com", "odoo": {"version": "19.0"}})
        self.assertEqual(instance.status, "online")
        self.assertIn("https://demo.example.com", instance.message_ids[0].body)

    def test_busy_panel_is_asked_again_for_safe_requests(self):
        """A GET answered 503 with Retry-After is sent again after the wait (capped), at most twice."""
        client = PanelClient("https://panel.example.com", "t", "s", busy_wait_max=3)
        answers = [FakeAnswer(503, BUSY, headers={"Retry-After": "5"}), FakeAnswer(200, {"data": [1]})]
        with (
            patch("requests.request", side_effect=answers) as sent,
            patch("time.sleep") as slept,
        ):
            self.assertEqual(client.get("/versions"), [1])
        self.assertEqual(sent.call_count, 2)
        slept.assert_called_once_with(3)  # Retry-After 5, capped at 3
        busy = [FakeAnswer(503, BUSY, headers={"Retry-After": "1"}) for _ in range(3)]
        with (
            patch("requests.request", side_effect=busy) as sent,
            patch("time.sleep"),
            self.assertRaises(PanelError) as raised,
        ):
            client.get("/versions")
        self.assertEqual(sent.call_count, 3)  # the first try and two more
        self.assertEqual(raised.exception.kind, "busy")
        self.assertEqual(raised.exception.status, 503)

    def test_busy_panel_changes_are_sent_again_only_with_an_idempotency_key(self):
        """A POST without an idempotency key is never sent twice; with one it is, carrying the same key."""
        client = PanelClient("https://panel.example.com", "t", "s")
        with (
            patch("requests.request", return_value=FakeAnswer(503, BUSY, headers={"Retry-After": "1"})) as sent,
            patch("time.sleep") as slept,
            self.assertRaisesRegex(PanelError, "busy"),
        ):
            client.post("/instances/x/actions/start")
        self.assertEqual(sent.call_count, 1)
        slept.assert_not_called()
        answers = [FakeAnswer(503, BUSY, headers={"Retry-After": "1"}), FakeAnswer(202, {"data": {"id": "j1"}})]
        with patch("requests.request", side_effect=answers) as sent, patch("time.sleep"):
            job = client.request("POST", "/instances/x/actions/start", body={}, idempotency_key="k" * 24)
        self.assertEqual(job, {"id": "j1"})
        keys = [call.kwargs["headers"]["Idempotency-Key"] for call in sent.call_args_list]
        self.assertEqual(keys, ["k" * 24, "k" * 24])
        with self.assertRaises(ValueError):
            client.request("POST", "/instances", body={}, idempotency_key="short")

    def test_other_503_answers_keep_the_panel_message(self):
        """A 503 without Retry-After is an ordinary refusal with the panel's own words."""
        client = PanelClient("https://panel.example.com", "t", "s")
        answer = FakeAnswer(503, {"detail": "The panel cannot send e-mail."})
        with patch("requests.request", return_value=answer), self.assertRaises(PanelError) as raised:
            client.get("/server/capacity")
        self.assertEqual(raised.exception.kind, "refused")
        self.assertIn("cannot send e-mail", str(raised.exception))

    def test_busy_message_is_translatable_and_wait_is_a_setting(self):
        """The busy error reaches the user through _panel_message; the longest wait is a system parameter."""
        self.env["res.lang"]._activate_lang("en_US")
        server = (
            self.env["sudoo.server"]
            .with_context(lang="en_US")
            .create({"name": "Panel", "url": "https://panel.example.com", "token": "t", "secret": "s"})
        )
        self.assertEqual(server._busy_wait_max(), 10)
        self.env["ir.config_parameter"].sudo().set_param("sudoo_base.busy_wait_max_seconds", "0")
        self.assertEqual(server._busy_wait_max(), 0)
        with (
            patch("requests.request", return_value=FakeAnswer(503, BUSY, headers={"Retry-After": "5"})) as sent,
            self.assertRaisesRegex(UserError, "The panel is busy. Try again in a few seconds."),
        ):
            server._call("GET", "/versions")
        self.assertEqual(sent.call_count, 1)  # a wait of 0: never asked again

    def test_sync_reads_every_page(self):
        """More than 500 instances: the sync reads the next pages instead of marking the rest deleted."""
        server = self.env["sudoo.server"].create(
            {"name": "Panel", "url": "https://panel.example.com", "token": "t", "secret": "s"}
        )
        names = [f"i{n}" for n in range(501)]
        self.env["sudoo.instance"].create({"name": "i500", "server_id": server.id, "status": "online"})

        def page(method, url, **kwargs):
            """GET /instances?limit=500&offset=N, as the panel answers it."""
            offset = int(url.split("offset=")[1])
            data = [{"name": name, "status": "online"} for name in names[offset : offset + 500]]
            return FakeAnswer(200, {"data": data, "meta": {"total": len(names), "limit": 500, "offset": offset}})

        with patch("requests.request", side_effect=page) as sent:
            self.env["sudoo.instance"]._sync_servers(server)
        self.assertEqual(sent.call_count, 2)
        instances = self.env["sudoo.instance"].search([("server_id", "=", server.id)])
        self.assertEqual(len(instances), 501)
        self.assertEqual(set(instances.mapped("status")), {"online"})
