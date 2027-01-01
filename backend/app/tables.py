"""Every table in one place, so that migrations can't miss one."""

from app.city.tables import Event, RunSession
from app.engine.tables import (
    Action,
    Case,
    Correction,
    Freeze,
    LlmCall,
    Message,
    RuleChange,
    Statement,
    Step,
)
from app.portal.tables import Bank, Notice, User

ALL_TABLES = (
    *(Bank, User, Notice),
    *(RunSession, Event),
    *(Message, Case, Statement, Action, Freeze, Step, LlmCall, RuleChange, Correction),
)
