"""A delivered reminder is never re-sent because recording it failed once."""
import unittest
from unittest.mock import patch

from App.reminder_service import ReminderScheduler


class ReminderDeliveryTests(unittest.TestCase):
    def test_recording_failure_after_delivery_is_retried_not_redelivered(self):
        item = {'id': 1, 'texto': 'Beber água'}
        claims = iter([item, None])
        recorded = []

        def finish(reminder, delivery=None, error=None):
            recorded.append((delivery is not None, error))
            if len(recorded) == 1:
                raise RuntimeError('database is locked')

        delivered = []
        scheduler = ReminderScheduler(lambda reminder: delivered.append(reminder) or {'channels': ['toast']})
        with patch('App.reminder_service.reminders.claim_due', side_effect=lambda: next(claims)), \
             patch('App.reminder_service.reminders.finish_delivery', side_effect=finish), \
             patch('App.reminder_service.action_log.begin', return_value=1), \
             patch('App.reminder_service.action_log.finish'):
            if hasattr(scheduler, 'tick'):
                scheduler.tick()
        self.assertEqual(len(delivered), 1)
        self.assertEqual(recorded, [(True, None), (True, None)])  # Never recorded as an error.


if __name__ == '__main__':
    unittest.main()
