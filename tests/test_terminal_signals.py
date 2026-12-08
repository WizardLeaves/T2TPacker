import signal
import unittest
from unittest.mock import Mock

from t2tpacker.terminal import exit_on_ctrl_z


@unittest.skipUnless(hasattr(signal, "SIGTSTP"), "requires a terminal suspend signal")
class ExitShortcutTests(unittest.TestCase):
    def test_ctrl_z_uses_the_active_interrupt_handler_and_restores_the_suspend_handler(self):
        interrupt = Mock()
        previous_interrupt = signal.signal(signal.SIGINT, interrupt)
        previous_suspend = signal.getsignal(signal.SIGTSTP)
        try:
            with exit_on_ctrl_z():
                suspend_handler = signal.getsignal(signal.SIGTSTP)
                suspend_handler(signal.SIGTSTP, None)
                interrupt.assert_called_once_with(signal.SIGINT, None)
            self.assertIs(signal.getsignal(signal.SIGTSTP), previous_suspend)
        finally:
            signal.signal(signal.SIGINT, previous_interrupt)
