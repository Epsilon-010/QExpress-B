from sqlalchemy.orm import Session

from app.modules.audit.application.audit_trail import AuditTrail
from app.modules.audit.infrastructure.recorder import SqlAlchemyAuditLog


def build_audit_trail(session: Session) -> AuditTrail:
    """The audit trail bound to a session. Pass the same session the use case commits."""
    log = SqlAlchemyAuditLog(session)
    return AuditTrail(log, log)
