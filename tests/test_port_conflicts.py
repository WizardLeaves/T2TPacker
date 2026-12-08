import unittest
from unittest.mock import Mock, patch

import psutil

from t2tpacker.config import Endpoint
from t2tpacker.port_conflicts import find_connected_terminal, matches_listener, offer_port_release


class PortConflictTests(unittest.TestCase):
    endpoint = Endpoint("websocket", "127.0.0.1", 6767)

    def test_only_matching_tcp_listeners_are_candidates(self):
        cases = (
            (psutil.CONN_LISTEN, ("127.0.0.1", 6767), True),
            (psutil.CONN_LISTEN, ("0.0.0.0", 6767), True),
            (psutil.CONN_LISTEN, ("127.0.0.2", 6767), False),
            (psutil.CONN_LISTEN, ("127.0.0.1", 7676), False),
            (psutil.CONN_ESTABLISHED, ("127.0.0.1", 6767), False),
        )
        for state, address, expected in cases:
            with self.subTest(state=state, address=address):
                self.assertEqual(matches_listener(self.endpoint, state, address), expected)

    def test_termination_requires_explicit_confirmation(self):
        for answer in ("", "n", "yes"):
            owner = Mock(pid=12345)
            owner.name.return_value = "listener"
            with self.subTest(answer=answer), patch("t2tpacker.port_conflicts.find_listener", return_value=owner):
                with patch("builtins.input", return_value=answer) as prompt:
                    offer_port_release(self.endpoint)
                self.assertIn("listener", prompt.call_args.args[0])
                self.assertIn("12345", prompt.call_args.args[0])
                self.assertEqual(owner.terminate.call_count, int(answer == "yes"))

    def test_changed_owner_is_preserved_after_confirmation(self):
        owner = Mock(pid=12345)
        replacement = Mock(pid=12345)
        with patch("t2tpacker.port_conflicts.find_listener", side_effect=(owner, replacement)):
            with patch("builtins.input", return_value="y"):
                offer_port_release(self.endpoint)
        owner.terminate.assert_not_called()
        replacement.terminate.assert_not_called()

    def test_ambiguous_owners_are_never_offered_for_termination(self):
        with patch("t2tpacker.port_conflicts.socket_pids", return_value={12345, 12346}):
            with patch("builtins.input") as prompt:
                offer_port_release(self.endpoint)
        prompt.assert_not_called()

    def test_connected_terminal_must_own_the_exact_socket_and_match_the_terminal_entry(self):
        owner = Mock()
        local = ("127.0.0.1", 54321)
        remote = ("127.0.0.1", self.endpoint.port)

        def check_socket(matches):
            self.assertTrue(matches(psutil.CONN_ESTABLISHED, local, remote))
            self.assertFalse(matches(psutil.CONN_ESTABLISHED, remote, local))
            self.assertFalse(matches(psutil.CONN_ESTABLISHED, (local[0], local[1] + 1), remote))
            return owner

        with patch("t2tpacker.port_conflicts.find_socket_owner", side_effect=check_socket):
            owner.cmdline.return_value = ["python", "-u", "-m", "demo.terminal"]
            self.assertIs(find_connected_terminal(self.endpoint, local[1]), owner)
            owner.cmdline.return_value = ["python", "-m", "demo.collector"]
            self.assertIsNone(find_connected_terminal(self.endpoint, local[1]))

        with patch("t2tpacker.port_conflicts.find_socket_owner") as lookup:
            self.assertIsNone(find_connected_terminal(Endpoint("websocket", "192.0.2.10", 7676), local[1]))
            lookup.assert_not_called()
