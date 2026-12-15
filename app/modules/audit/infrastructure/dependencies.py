"""Builds the use case that reads the audit trail on the request session.

Other modules import `composition` to write to the trail; this file imports those modules, so they must not import it.
"""

from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session

from app.modules.audit.application.list_entries import ListAuditEntries
from app.modules.audit.infrastructure.directory import ModuleDirectory
from app.modules.audit.infrastructure.recorder import SqlAlchemyAuditLog
from app.shared.infrastructure.database import get_session


def get_list_audit_entries(session: Annotated[Session, Depends(get_session)]) -> ListAuditEntries:
    return ListAuditEntries(SqlAlchemyAuditLog(session), ModuleDirectory(session))
