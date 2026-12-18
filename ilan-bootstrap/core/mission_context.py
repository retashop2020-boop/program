from contextlib import contextmanager
from contextvars import ContextVar

_current_mission_id = ContextVar('ilan_current_mission_id', default=None)
_current_telegram_origin = ContextVar('ilan_current_telegram_origin', default=None)
_approval_wait_expired = ContextVar('ilan_approval_wait_expired', default=False)


def get_current_mission_id():
    return _current_mission_id.get()


def get_current_telegram_origin():
    origin = _current_telegram_origin.get()
    return dict(origin) if origin is not None else None


@contextmanager
def telegram_origin_context(origin):
    token = _current_telegram_origin.set(dict(origin) if origin else None)
    try:
        yield
    finally:
        _current_telegram_origin.reset(token)


def mark_approval_wait_expired():
    _approval_wait_expired.set(True)


def approval_wait_expired():
    return _approval_wait_expired.get()


@contextmanager
def approval_wait_context():
    token = _approval_wait_expired.set(False)
    try:
        yield
    finally:
        _approval_wait_expired.reset(token)


@contextmanager
def mission_context(mission_id):
    token = _current_mission_id.set(mission_id)
    try:
        yield
    finally:
        _current_mission_id.reset(token)
