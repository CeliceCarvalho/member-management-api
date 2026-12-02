import asyncio
import logging
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models.event import Event, Weekday
from app.models.event_group import EventGroup
from app.models.group import Group


logger = logging.getLogger("uvicorn.error")
# Manaus uses UTC-4, without daylight saving time.
MANAUS = timezone(timedelta(hours=-4), "America/Manaus")
INTERVAL_SECONDS = 24 * 60 * 60


def parse_weekday(value: str) -> Weekday:
    names = dict(zip(
        ("segunda-feira", "terça-feira", "quarta-feira", "quinta-feira",
         "sexta-feira", "sábado", "domingo"),
        Weekday,
    ))
    value = value.strip()
    return Weekday(names.get(value.lower(), value.upper()))


def ensure_group_events(db: Session, group_id: UUID, *, now: datetime | None = None) -> int:
    # All generators lock the same group until commit, including separate API workers.
    group = db.scalar(
        select(Group).where(Group.id == group_id).with_for_update()
        .execution_options(populate_existing=True)
    )
    if not group or not group.active or not group.weekday or group.time is None:
        return 0

    weekday = parse_weekday(group.weekday)
    now = (now or datetime.now(MANAUS)).astimezone(MANAUS)
    days_ahead = (list(Weekday).index(weekday) - now.weekday()) % 7
    if days_ahead == 0 and group.time.replace(tzinfo=None) <= now.time():
        days_ahead = 7
    first_date = now.date() + timedelta(days=days_ahead)
    dates = [first_date + timedelta(weeks=week) for week in range(8)]

    # Include cancelled and manually created events: an occupied date stays occupied.
    existing_dates = set(db.scalars(
        select(Event.date).join(EventGroup, EventGroup.event_id == Event.id).where(
            EventGroup.group_id == group.id,
            Event.date.in_(dates),
        )
    ))
    created = 0
    for event_date in dates:
        if event_date in existing_dates:
            continue
        event = Event(
            name=group.name,
            date=event_date,
            start_time=group.time,
            location=group.recurring_location,
            recurring=True,
            weekdays=[weekday],
        )
        db.add(event)
        db.flush()
        db.add(EventGroup(event_id=event.id, group_id=group.id))
        created += 1
    return created


def replenish_events() -> int:
    with SessionLocal() as db:
        group_ids = db.scalars(select(Group.id).where(Group.active.is_(True))).all()
    created = 0
    for group_id in group_ids:
        try:
            with SessionLocal.begin() as db:
                count = ensure_group_events(db, group_id)
            created += count
        except Exception:
            logger.exception("Recurrence failed for group %s; will retry next run", group_id)
    logger.info("Recurrence: created %s events for the next 8 weeks", created)
    return created


async def run_recurrence(stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            await asyncio.to_thread(replenish_events)
        except Exception:
            logger.exception("Recurrence failed; will retry next run")
        try:
            await asyncio.wait_for(stop.wait(), timeout=INTERVAL_SECONDS)
        except TimeoutError:
            pass
