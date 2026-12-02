"""User-controlled memory changes shared by HTTP and CLI."""

from dataclasses import dataclass

from sqlalchemy import or_, select

from app.models.memory import DEFAULT_OWNER, MemoryChild, MemoryParent, utcnow
from app.repositories import memory as repo
from app.services.memory.extract import clean_content
from app.services.memory.parents import get_parent_spec
from app.services.memory.write import memory_transaction


class MemoryConflict(ValueError):
    pass


@dataclass(frozen=True)
class MemoryEdit:
    title: str
    body: str
    version: int


def refresh_parent(session, parent: MemoryParent, now) -> None:
    """Keep forgotten/disabled content out of current summaries, without calling a model."""
    spec = get_parent_spec(parent.key)
    titles = list(session.scalars(select(MemoryChild.title).where(
        MemoryChild.parent_id == parent.id, MemoryChild.owner_id == DEFAULT_OWNER,
        MemoryChild.status == "active", MemoryChild.forgotten_at.is_(None),
        or_(MemoryChild.expires_at.is_(None), MemoryChild.expires_at > now),
    ).order_by(MemoryChild.updated_at.desc(), MemoryChild.id).limit(3)))
    topic = spec.collects if spec is not None else parent.title
    summary = f"{topic}；最近生效：{'、'.join(titles)}" if titles else topic
    digest = repo.parent_content_hash(parent.title, summary)
    if parent.content_hash != digest:
        parent.summary, parent.content_hash, parent.embed_state = summary, digest, "pending"
        parent.updated_at = now
        parent.version += 1


def change_child(child_id: str, action: str, *, edit: MemoryEdit | None = None) -> MemoryChild:
    with memory_transaction() as session:
        child = repo.get_child(session, child_id)
        if child is None or child.owner_id != DEFAULT_OWNER:
            raise LookupError("没有找到这条记忆。")
        if action == "edit" and edit is not None:
            if child.forgotten_at or child.status in {"superseded", "expired", "archived"}:
                raise MemoryConflict("不能编辑历史或已忘记的记忆。")
            if child.version != edit.version:
                raise MemoryConflict("记忆有更新，请重新读取后再编辑。")
            title, body = clean_content(edit.title, edit.body)
            if (title, body) != (child.title, child.body):
                repo.update_child(session, child, title=title, body=body, version=child.version + 1)
        elif action == "disable":
            child = repo.disable_child(session, child_id)
        elif action == "forget":
            child = repo.forget_child(session, child_id, detail="已忘记一条记忆，后续召回不再使用。")
        elif action == "restore":
            if child.status != "disabled":
                raise MemoryConflict("只有停用或忘记的记忆可以恢复。")
            child = repo.restore_child(session, child_id, detail="已恢复一条曾停用或忘记的记忆。")
        elif action == "confirm":
            if child.status != "candidate" or child.forgotten_at or (child.expires_at and child.expires_at <= utcnow()):
                raise MemoryConflict("只有尚未过期的候选记忆可以确认。")
            repo.update_child(session, child, status="active", kind="explicit",
                              expires_at=child.expires_at if child.event_id else None,
                              version=child.version + 1)
            repo.add_event(session, "merge", "已确认一条候选记忆。", [child.id])
        else:
            raise ValueError("不支持的记忆操作。")
        parent = session.get(MemoryParent, child.parent_id)
        if parent is not None:
            refresh_parent(session, parent, utcnow())
        return child
