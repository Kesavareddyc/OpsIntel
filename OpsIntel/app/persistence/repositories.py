"""Shared scoped lookup primitives; no domain use case implementation."""
from sqlalchemy import select


class NotFoundInScope(LookupError):
    pass


def scoped_get(session, table, *, dataset_id: int, row_id: int, service_id: int | None = None):
    """Return a mapping only inside the caller's explicit dataset/service scope.

    Dataset selection and registration are later application responsibilities.
    Accept mapped metadata tables only at internal call sites, never transport.
    """
    if type(dataset_id) is not int or dataset_id < 1 or type(row_id) is not int or row_id < 1:
        raise ValueError("positive integer scope and identity required")
    if "dataset_id" not in table.c or "id" not in table.c:
        raise ValueError("expected dataset-owned surrogate identity table")
    stmt = select(table).where(table.c.dataset_id == dataset_id, table.c.id == row_id)
    if service_id is not None:
        if type(service_id) is not int or service_id < 1 or "service_id" not in table.c:
            raise ValueError("valid service scope required")
        stmt = stmt.where(table.c.service_id == service_id)
    row = session.execute(stmt).mappings().one_or_none()
    if row is None:
        raise NotFoundInScope("record not found in scope")
    return row


def revision_for_incident(session, *, dataset_id, service_id, incident_id, revision_id):
    from .schema import incident_revisions
    row = scoped_get(session, incident_revisions, dataset_id=dataset_id, row_id=revision_id,
                     service_id=service_id)
    if row["incident_id"] != incident_id:
        raise NotFoundInScope("revision not found in incident scope")
    return row
