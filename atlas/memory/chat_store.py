"""
Persistência das conversas (o que alimenta a barra lateral, tipo a aba
"Conversas" do Claude).

Guarda o transcript visível para listar e reabrir conversas entre reinícios.
O histórico completo de ferramentas é mantido pelo servidor web e salvo em
checkpoints atômicos em logs/histories. O transcript deste módulo também é
usado como fallback para conversas que ainda não possuem checkpoint.
"""
from __future__ import annotations

import datetime as dt
import hashlib

from sqlalchemy import select, update

from atlas.memory.db import Database
from atlas.memory.models import ChatMessage, Conversation, ConversationEvent, AppSetting


class ChatStore:
    def __init__(self, db: Database):
        self.db = db

    def create_conversation(self, title: str = "Nova conversa") -> int:
        with self.db.session() as s:
            conv = Conversation(title=title)
            s.add(conv)
            s.commit()
            return conv.id

    def checkpoint_identity(self, conversation_id: int) -> tuple[str, dt.datetime]:
        with self.db.session() as s:
            conv = s.get(Conversation, conversation_id)
            if conv is None:
                raise KeyError("Conversa inexistente.")
            created_at = conv.created_at
        origin = self.db.engine.url.render_as_string(hide_password=False)
        key = hashlib.sha256(f"{origin}|{conversation_id}|{created_at.isoformat()}".encode()).hexdigest()
        return key, created_at

    def list_conversations(self) -> list[dict]:
        with self.db.session() as s:
            rows = s.scalars(select(Conversation).order_by(Conversation.updated_at.desc())).all()
            return [{"id": r.id, "title": r.title, "updated_at": r.updated_at.isoformat()} for r in rows]

    def get_messages(self, conversation_id: int) -> list[dict]:
        with self.db.session() as s:
            rows = s.scalars(
                select(ChatMessage)
                .where(ChatMessage.conversation_id == conversation_id)
                .order_by(ChatMessage.created_at.asc(), ChatMessage.id.asc())
            ).all()
            return [{"role": r.role, "content": r.content} for r in rows]

    def add_message(self, conversation_id: int, role: str, content: str) -> None:
        with self.db.session() as s:
            s.add(ChatMessage(conversation_id=conversation_id, role=role, content=content))
            s.execute(
                update(Conversation)
                .where(Conversation.id == conversation_id)
                .values(updated_at=dt.datetime.utcnow())
            )
            s.commit()

    def maybe_set_title(self, conversation_id: int, first_message: str) -> None:
        title = first_message.strip().replace("\n", " ")[:60] or "Nova conversa"
        with self.db.session() as s:
            conv = s.get(Conversation, conversation_id)
            if conv and conv.title == "Nova conversa":
                conv.title = title
                s.commit()

    def rename_conversation(self, conversation_id: int, title: str) -> None:
        with self.db.session() as s:
            conv = s.get(Conversation, conversation_id)
            if conv is None:
                raise KeyError("Conversa inexistente.")
            conv.title = title.strip()[:200] or "Nova conversa"
            s.commit()

    def delete_conversation(self, conversation_id: int) -> None:
        with self.db.session() as s:
            s.query(ConversationEvent).filter(ConversationEvent.conversation_id == conversation_id).delete()
            s.query(ChatMessage).filter(ChatMessage.conversation_id == conversation_id).delete()
            s.query(Conversation).filter(Conversation.id == conversation_id).delete()
            s.commit()


    def add_event(self, conversation_id, event):
        import json
        with self.db.session() as s:
            s.add(ConversationEvent(conversation_id=conversation_id, payload=json.loads(json.dumps(event, default=str))))
            s.commit()

    def get_state(self, conversation_id):
        with self.db.session() as s:
            rows = s.scalars(select(ConversationEvent).where(ConversationEvent.conversation_id==conversation_id).order_by(ConversationEvent.id.desc()).limit(500)).all()
        events=[r.payload for r in reversed(rows)]
        plan=[]; outcome=None; workspace=None
        for event in events:
            if event.get('type')=='task_started':
                outcome='running'; workspace=event.get('workspace',workspace)
            elif event.get('type')=='plan_updated': plan=event.get('steps',[])
            elif event.get('type')=='task_finished': outcome=event.get('outcome')
        return {'events': events, 'plan': plan, 'outcome': outcome, 'workspace': workspace}

    def get_preferences(self):
        with self.db.session() as s:
            row=s.get(AppSetting,'ui')
            return row.value if row else {}

    def set_preferences(self, values):
        with self.db.session() as s:
            row=s.get(AppSetting,'ui')
            if row is None: row=AppSetting(key='ui',value={})
            row.value={**row.value,**values}; s.add(row); s.commit()
