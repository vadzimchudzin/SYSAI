"""Resolve agent access from approved account membership, not submitted agent attributes."""
import re
import unicodedata

from ..db import Department, SessionLocal, User, now

_SUPPLY_ACRONYMS = {"омтс", "отмс", "omts", "otms"}
_DASHES = str.maketrans({char: "-" for char in "‐‑‒–—―−"})

CAPABILITIES = {"plc": ("projects", "plc"), "supply": ("invoices",), "sales": ("tenders",), "general": ()}


def _workspace(mode):
    return {"mode": mode, "capabilities": list(CAPABILITIES[mode])}


def active(session, department_id):
    department = session.get(Department, department_id) if department_id else None
    return department if department and department.active else None


def membership(session, user):
    return active(session, user.department_id) if user and user.status == "approved" else None


def assigned(user_id):
    with SessionLocal() as session:
        department = membership(session, session.get(User, user_id))
        return {"id": department.id, "name": department.name, "workspace": workspace(department)} if department else None


def permits(session, user, agent):
    """Check the agent owner's current membership, including for already-issued credentials."""
    if not user or user.status != "approved" or not agent or agent.user_id != user.id:
        return False
    if user.role == "superuser":
        return True
    department = membership(session, user)
    return department is not None and agent.department_id == department.id


def workspace(department):
    """Known workspace types are derived from the canonical department, never from an agent name."""
    if not department or not department.active:
        return _workspace("general")
    if department.agent_workspace is not None:
        return _workspace(department.agent_workspace if department.agent_workspace in CAPABILITIES else "general")
    return workspace_for_name(department.name)


def default_profile(mode):
    return {"plc": "opo-engineer", "supply": "supply", "sales": "sales"}.get(mode, "viewer")


def workspace_for_name(name):
    name = " ".join(unicodedata.normalize("NFKC", name or "").casefold().translate(_DASHES).split())
    name = re.sub(r"\s*-\s*", "-", name)
    label = re.fullmatch(r"(.+?)\s*\(\s*([^)]+?)\s*\)", name)
    if label and label[2] in _SUPPLY_ACRONYMS:
        name = label[1]
    if name in {"опо", "opo", "отдел программного обеспечения"}:
        return _workspace("plc")
    if name in _SUPPLY_ACRONYMS | {"отдел мтс", "снабжение", "отдел снабжения", "отдел материально-технического снабжения", "закупки", "отдел закупок", "supply", "procurement"}:
        return _workspace("supply")
    if name in {"коммерческий отдел", "коммерческий", "отдел продаж", "продажи", "коммерция", "sales", "commercial"}:
        return _workspace("sales")
    return _workspace("general")


def revoke_tokens(session, agent_ids):
    if agent_ids:
        from .models import NetAgentToken
        session.query(NetAgentToken).filter(NetAgentToken.agent_id.in_(agent_ids),
                                            NetAgentToken.revoked_at.is_(None)).update({NetAgentToken.revoked_at: now()})


def retire_department_access(session, department_id, *, deleted=False):
    """End scoped sessions on archive; clear old department IDs explicitly on delete (also on SQLite)."""
    from .models import NetAgent
    q = session.query(NetAgent).filter(NetAgent.department_id == department_id)
    ids = [a.id for a in q]
    revoke_tokens(session, ids)
    if deleted:
        q.update({NetAgent.department_id: None})
        session.query(User).filter(User.department_id == department_id).update({User.department_id: None})
    return ids


def apply_workspace_profile(session, department_id, profile_code):
    """A superuser choosing Supply or Sales for a department makes that its canonical workspace."""
    mode = {"supply": "supply", "sales": "sales"}.get(profile_code)
    if mode is None:
        return []
    from .models import NetAgent
    department = active(session, department_id)
    if department is None or department.agent_workspace == mode:
        return []
    department.agent_workspace = mode
    return [aid for aid, in session.query(NetAgent.id).filter_by(department_id=department.id)]
