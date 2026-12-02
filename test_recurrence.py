import asyncio
import os
import unittest
from datetime import datetime, time, timedelta, timezone
from unittest.mock import patch

from sqlalchemy import JSON, create_engine, select
from sqlalchemy.orm import Session, sessionmaker

# Always use a disposable local database, regardless of the project's .env.
with patch.dict(os.environ, {"DATABASE_URL": "sqlite://"}):
    from app.database import Base
    from app.models import Event, EventGroup, EventStatus, Group, GroupType
    from app.schemas.group import GroupCreate, GroupUpdate
    from app.services import groups, recurrence


NOW = datetime(2026, 12, 2, 19, tzinfo=recurrence.MANAUS)


class RecurrenceTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        # PostgreSQL ARRAY is stored as JSON only in this disposable SQLite test DB.
        column = Event.__table__.c.weekdays
        self.original_type = column.type
        column.type = column.type.with_variant(JSON(), "sqlite")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.group = Group(name="Wednesday group", type=GroupType.CELL,
                           weekday="Quarta-feira", time=time(20), active=True)
        self.db.add(self.group)
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()
        Event.__table__.c.weekdays.type = self.original_type

    def run_schedule(self, now=NOW):
        count = recurrence.ensure_group_events(self.db, self.group.id, now=now)
        self.db.commit()
        return count

    def events(self):
        return self.db.scalars(select(Event).order_by(Event.date)).all()

    def test_eight_wednesdays_and_repeat_without_duplicates(self):
        self.assertEqual(self.run_schedule(), 8)
        self.assertEqual(self.run_schedule(), 0)
        events = self.events()
        self.assertEqual([event.date for event in events],
                         [NOW.date() + timedelta(weeks=i) for i in range(8)])
        self.assertTrue(all(event.start_time == time(20) and event.recurring for event in events))
        self.assertEqual(len(self.db.scalars(select(EventGroup)).all()), 8)

    def test_roll_forward_beyond_eight_weeks_and_recover_after_downtime(self):
        self.run_schedule()
        for week in range(1, 11):
            self.assertEqual(self.run_schedule(NOW + timedelta(weeks=week)), 1)
        # If the API was offline longer than the entire window, fill future dates only.
        restart = NOW + timedelta(weeks=30)
        self.assertEqual(self.run_schedule(restart), 8)
        self.assertEqual(len([e for e in self.events() if e.date >= restart.date()]), 8)

    def test_manaus_date_and_elapsed_meeting(self):
        # Already Thursday in UTC, still Wednesday before the meeting in Manaus.
        self.group.time = time(23)
        self.db.commit()
        utc_now = datetime(2026, 12, 3, 1, tzinfo=timezone.utc)
        self.assertEqual(self.run_schedule(utc_now), 8)
        self.assertEqual(self.events()[0].date, NOW.date())
        self.assertEqual(self.run_schedule(NOW.replace(hour=23)), 1)

    def test_existing_cancelled_event_is_not_duplicated_or_reactivated(self):
        existing = Event(name="Existing meeting", date=NOW.date(), start_time=time(20),
                         status=EventStatus.CANCELLED, recurring=True, weekdays=[])
        self.db.add(existing)
        self.db.flush()
        self.db.add(EventGroup(event_id=existing.id, group_id=self.group.id))
        self.db.commit()
        self.assertEqual(self.run_schedule(), 7)
        self.assertEqual(self.events()[0].status, EventStatus.CANCELLED)

    def test_inactive_or_missing_schedule_does_not_generate(self):
        self.group.active = False
        self.db.commit()
        self.assertEqual(self.run_schedule(), 0)
        self.group.active = True
        self.group.time = None
        self.db.commit()
        self.assertEqual(self.run_schedule(), 0)

    def test_create_and_update_share_the_same_generation(self):
        with patch.object(recurrence, "datetime", wraps=datetime) as clock:
            clock.now.return_value = NOW
            created = groups.create_group(self.db, GroupCreate(
                name="New group", type=GroupType.CELL, weekday="WEDNESDAY", time=time(20)))
            self.assertEqual(len(self.events()), 8)
            groups.update_group(self.db, created.id, GroupUpdate(recurring_location="Church"))
            self.assertEqual(len(self.events()), 8)
            incomplete = groups.create_group(self.db, GroupCreate(
                name="Incomplete group", type=GroupType.CELL, weekday="WEDNESDAY"))
            groups.update_group(self.db, incomplete.id, GroupUpdate(time=time(20)))
            self.assertEqual(len(self.events()), 16)

    def test_invalid_legacy_group_does_not_block_other_groups(self):
        self.db.add(Group(name="Invalid legacy", type=GroupType.CELL,
                          weekday="invalid", time=time(20), active=True))
        self.db.commit()
        with patch.object(recurrence, "SessionLocal", sessionmaker(self.engine)):
            with self.assertLogs("uvicorn.error", level="ERROR"):
                self.assertEqual(recurrence.replenish_events(), 8)


class SchedulerTests(unittest.IsolatedAsyncioTestCase):
    async def test_runs_on_startup_retries_after_failure_and_stops(self):
        stop = asyncio.Event()
        runs = 0
        loop = asyncio.get_running_loop()

        def replenish():
            nonlocal runs
            runs += 1
            if runs == 1:
                raise RuntimeError("Temporary database outage")
            loop.call_soon_threadsafe(stop.set)

        with patch.object(recurrence, "replenish_events", side_effect=replenish):
            with patch.object(recurrence, "INTERVAL_SECONDS", 0.01):
                with self.assertLogs("uvicorn.error", level="ERROR"):
                    await asyncio.wait_for(recurrence.run_recurrence(stop), timeout=2)
        self.assertEqual(runs, 2)


if __name__ == "__main__":
    unittest.main()
