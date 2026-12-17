from contextlib import contextmanager
from contextvars import ContextVar

_current_mission_id = ContextVar('ilan_current_mission_id', default=None)


def get_current_mission_id():
    return _current_mission_id.get()


@contextmanager
def mission_context(mission_id):
    token = _current_mission_id.set(mission_id)
    try:
        yield
    finally:
        _current_mission_id.reset(token)
