"""
Modelos ORM. Segue a arquitetura de duas categorias de memória do Atlas:

- MemoryFact: conhecimento atômico e reutilizável ("o servidor X usa a porta
  Y", "esse projeto usa Poetry, não pip"). Recuperado por similaridade
  (RAG) e injetado no contexto quando relevante.
- MemoryEpisode: registro de uma tarefa inteira já executada (o quê foi
  pedido, o que foi feito, se deu certo). Serve tanto para RAG de "já
  resolvi algo parecido antes" quanto de matéria-prima para o loop de
  aprendizado (train_lora.py).
"""
from __future__ import annotations

import datetime as dt

from pgvector.sqlalchemy import Vector
from sqlalchemy import DateTime, Integer, String, Text, Boolean, JSON, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from atlas.memory.db import Base

EMBEDDING_DIM = 384  # dimensão do sentence-transformers/all-MiniLM-L6-v2


class MemoryFact(Base):
    __tablename__ = "memory_fact"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    tags: Mapped[str] = mapped_column(String(255), default="")
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM).with_variant(JSON(), "sqlite"))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.utcnow)


class MemoryEpisode(Base):
    __tablename__ = "memory_episode"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task: Mapped[str] = mapped_column(Text, nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="")
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM).with_variant(JSON(), "sqlite"))
    success: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.utcnow)


class Trajectory(Base):
    """Registro passo-a-passo de uma execução, usado como dataset de treino
    (mesmo formato do dataset de ~840 trajetórias já usado no projeto)."""

    __tablename__ = "trajectory"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    episode_id: Mapped[int] = mapped_column(Integer, nullable=True)
    steps_json: Mapped[str] = mapped_column(Text, nullable=False)  # lista de passos serializada
    outcome: Mapped[str] = mapped_column(String(50), default="unknown")  # success/failure/partial
    reward: Mapped[float] = mapped_column(default=0.0)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.utcnow)


class Skill(Base):
    __tablename__ = "skill"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    metadata_json: Mapped[str] = mapped_column(Text, default="")  # JSON string with non-secret metadata
    tags: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.utcnow)


class Conversation(Base):
    """Uma conversa contínua (a lista lateral do estilo Claude/Manus).
    Guarda só o transcript visível pra listar/reabrir entre reinícios do
    servidor — o histórico bruto usado pelo LLM (com chamadas de
    ferramenta) fica em memória em atlas/web/app.py enquanto o processo
    está de pé."""

    __tablename__ = "conversation"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(200), default="Nova conversa")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.utcnow)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.utcnow)


class ChatMessage(Base):
    """Uma mensagem visível de uma conversa (texto de usuário/agente, pra
    exibição — não é o histórico bruto com chamadas de ferramenta)."""

    __tablename__ = "chat_message"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    conversation_id: Mapped[int] = mapped_column(Integer, nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False)  # user | assistant
    content: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.utcnow)


class DocumentChunk(Base):
    __tablename__ = "document_chunk"
    __table_args__ = (UniqueConstraint("root", "source", "chunk_index", name="uq_document_chunk"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    root: Mapped[str] = mapped_column(String(1024), index=True)
    source: Mapped[str] = mapped_column(String(1024))
    content_hash: Mapped[str] = mapped_column(String(64))
    chunk_index: Mapped[int] = mapped_column(Integer)
    line_start: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIM).with_variant(JSON(), "sqlite"), nullable=True)
    embedding_model: Mapped[str] = mapped_column(String(255), default="lexical")


class ConversationEvent(Base):
    __tablename__ = "conversation_event"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    conversation_id: Mapped[int] = mapped_column(Integer, index=True)
    payload: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.utcnow)


class AppSetting(Base):
    __tablename__ = "app_setting"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)
