import socket
import time
import unittest

from ai_factory.gateway import Handler


class GatewaySocketProbeTests(unittest.TestCase):

    def test_idle_socket_does_not_block(self):
        server, client = socket.socketpair()

        try:
            server.settimeout(2)

            handler = object.__new__(Handler)
            handler.connection = server

            started = time.monotonic()

            self.assertTrue(handler.client_alive())

            self.assertLess(
                time.monotonic() - started, 0.5
            )

            self.assertEqual(server.gettimeout(), 2)

        finally:
            server.close()
            client.close()

    def test_closed_peer_is_detected(self):
        server, client = socket.socketpair()

        try:
            server.settimeout(2)
            client.close()

            handler = object.__new__(Handler)
            handler.connection = server

            self.assertFalse(handler.client_alive())
            self.assertEqual(server.gettimeout(), 2)

        finally:
            server.close()
