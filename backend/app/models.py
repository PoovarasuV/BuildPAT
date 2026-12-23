from datetime import datetime
from sqlalchemy import String, Integer, Float, DateTime, Date, ForeignKey, Text, Boolean, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from .database import Base

class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    phone: Mapped[str] = mapped_column(String(24), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), default="owner")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

class Project(Base):
    __tablename__ = "projects"
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    name: Mapped[str] = mapped_column(String(160))
    building_type: Mapped[str] = mapped_column(String(60), default="house")
    location: Mapped[str] = mapped_column(String(180), default="")
    built_up_area_sqft: Mapped[float | None] = mapped_column(Float, nullable=True)
    floors: Mapped[int | None] = mapped_column(Integer, nullable=True)
    budget_inr: Mapped[float | None] = mapped_column(Float, nullable=True)
    target_completion: Mapped[datetime | None] = mapped_column(Date, nullable=True)
    description: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

class ProjectMember(Base):
    __tablename__ = "project_members"
    __table_args__ = (UniqueConstraint("project_id", "user_id", name="uq_project_member"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    role: Mapped[str] = mapped_column(String(24), default="engineer")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

class BOQItem(Base):
    __tablename__ = "boq_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    description: Mapped[str] = mapped_column(String(300))
    unit: Mapped[str] = mapped_column(String(30))
    quantity: Mapped[float] = mapped_column(Float)
    rate_inr: Mapped[float] = mapped_column(Float)
    quoted_amount_inr: Mapped[float | None] = mapped_column(Float, nullable=True)
    source_note: Mapped[str] = mapped_column(String(300), default="Owner entered")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

class Milestone(Base):
    __tablename__ = "milestones"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    title: Mapped[str] = mapped_column(String(180))
    planned_start: Mapped[datetime | None] = mapped_column(Date, nullable=True)
    planned_end: Mapped[datetime | None] = mapped_column(Date, nullable=True)
    actual_start: Mapped[datetime | None] = mapped_column(Date, nullable=True)
    actual_end: Mapped[datetime | None] = mapped_column(Date, nullable=True)
    progress_percent: Mapped[float] = mapped_column(Float, default=0)
    status: Mapped[str] = mapped_column(String(30), default="not_started")
    predecessor_ids: Mapped[str] = mapped_column(Text, default="[]")
    update_source: Mapped[str] = mapped_column(String(30), default="owner_entered")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

class Expense(Base):
    __tablename__ = "expenses"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    category: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(String(300))
    amount_inr: Mapped[float] = mapped_column(Float)
    paid_to: Mapped[str] = mapped_column(String(180), default="")
    payment_status: Mapped[str] = mapped_column(String(30), default="paid")
    paid_amount_inr: Mapped[float | None] = mapped_column(Float, nullable=True)
    expense_date: Mapped[datetime | None] = mapped_column(Date, nullable=True)
    source_note: Mapped[str] = mapped_column(String(300), default="Owner entered")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

class Material(Base):
    __tablename__ = "materials"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str] = mapped_column(String(180))
    unit: Mapped[str] = mapped_column(String(30))
    opening_qty: Mapped[float] = mapped_column(Float, default=0)
    received_qty: Mapped[float] = mapped_column(Float, default=0)
    used_qty: Mapped[float] = mapped_column(Float, default=0)
    reorder_level: Mapped[float] = mapped_column(Float, default=0)
    unit_cost_inr: Mapped[float | None] = mapped_column(Float, nullable=True)
    supplier: Mapped[str] = mapped_column(String(180), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

class MaterialTransaction(Base):
    """Stock ledger. `quantity` is a SIGNED delta in the material's unit:
    opening_stock/received/adjustment(+)/consumed/returned.
    consumed and returned are stored negative; adjustment may be either sign.
    Available stock = SUM(quantity) over all transactions for the material."""
    __tablename__ = "material_transactions"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    material_id: Mapped[int] = mapped_column(ForeignKey("materials.id"), index=True)
    txn_type: Mapped[str] = mapped_column(String(30))  # opening_stock|received|consumed|adjustment|returned
    quantity: Mapped[float] = mapped_column(Float)     # signed delta
    unit: Mapped[str] = mapped_column(String(30), default="")
    txn_date: Mapped[datetime | None] = mapped_column(Date, nullable=True)
    source: Mapped[str] = mapped_column(String(180), default="")  # supplier / source
    notes: Mapped[str] = mapped_column(Text, default="")
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

class Inspection(Base):
    __tablename__ = "inspections"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    title: Mapped[str] = mapped_column(String(180))
    stage: Mapped[str] = mapped_column(String(100), default="General")
    observation: Mapped[str] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(String(30), default="observation")
    status: Mapped[str] = mapped_column(String(30), default="open")
    evidence_note: Mapped[str] = mapped_column(Text, default="")
    recorded_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

class Decision(Base):
    __tablename__ = "decisions"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    title: Mapped[str] = mapped_column(String(180))
    options: Mapped[str] = mapped_column(Text, default="")
    chosen_option: Mapped[str] = mapped_column(Text, default="")
    cost_impact_inr: Mapped[float | None] = mapped_column(Float, nullable=True)
    time_impact_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="open")
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

class ProjectDocument(Base):
    __tablename__ = "project_documents"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    uploaded_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    filename: Mapped[str] = mapped_column(String(255))
    stored_path: Mapped[str] = mapped_column(String(500))
    content_type: Mapped[str] = mapped_column(String(120), default="")
    extracted_text: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

class ChatMessage(Base):
    __tablename__ = "chat_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    role: Mapped[str] = mapped_column(String(20))
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(100))
    details: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class ProjectPhoto(Base):
    __tablename__ = "project_photos"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    uploaded_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    filename: Mapped[str] = mapped_column(String(255))
    stored_path: Mapped[str] = mapped_column(String(500))
    stage: Mapped[str] = mapped_column(String(100), default="General")
    analysis: Mapped[str] = mapped_column(Text, default="")
    analysis_model: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
