import secrets
import secrets
from sqlalchemy import Boolean, Column, Integer, String, DateTime, Text, ForeignKey, UniqueConstraint, CheckConstraint, Index, func, text
from sqlalchemy.orm import relationship
from datetime import datetime, timezone
from sqlalchemy import Date
from .database import Base

# Tracking numbers come from one sequence per document type on PostgreSQL. Importing the
# module declares them here, not only in migration 0033, so create_all builds them too.
from . import tracking_numbers  # noqa: E402,F401


class Role(Base):
    __tablename__ = "roles"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, nullable=False, index=True)


class Office(Base):
    __tablename__ = "offices"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, nullable=False, index=True)
    office_code = Column(String(32), unique=True, index=True, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True, server_default="true", index=True)
    # The SB's own office. Employees anywhere else are outside offices and only ever get office permissions.
    is_main = Column(Boolean, nullable=False, default=False, server_default="false")
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    updated_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc), nullable=False)
    users = relationship("User", back_populates="office", foreign_keys="User.office_id")


class CouncilTerm(Base):
    """One elected Sangguniang Bayan, e.g. the 13th Sangguniang Bayan, 2025-2028."""

    __tablename__ = "council_terms"

    id = Column(Integer, primary_key=True)
    name = Column(String(120), unique=True, nullable=False)
    starts_on = Column(Date, nullable=False)
    ends_on = Column(Date, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)


class CouncilMember(Base):
    """A member of the SB for one term. Never deleted: past sessions keep pointing at them (docs/adr/0002)."""

    __tablename__ = "council_members"
    __table_args__ = (
        CheckConstraint(
            "position IN ('Vice Mayor', 'Regular Member', 'Liga ng mga Barangay President', "
            "'SK Federation President', 'IPMR')",
            name="ck_council_members_position",
        ),
    )

    id = Column(Integer, primary_key=True)
    term_id = Column(Integer, ForeignKey("council_terms.id"), nullable=False, index=True)
    full_name = Column(String(160), nullable=False)
    position = Column(String(60), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    # Set when the member leaves before the term ends; members are never deleted.
    left_on = Column(Date, nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    term = relationship("CouncilTerm", foreign_keys=[term_id])
    user = relationship("User", foreign_keys=[user_id])


class Committee(Base):
    """A standing committee of the SB. Deactivated rather than deleted, since measures are referred to it."""

    __tablename__ = "committees"

    id = Column(Integer, primary_key=True)
    name = Column(String(160), unique=True, nullable=False)
    chair_member_id = Column(Integer, ForeignKey("council_members.id"), nullable=True, index=True)
    is_active = Column(Boolean, nullable=False, default=True, server_default="true")
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    chair = relationship("CouncilMember", foreign_keys=[chair_member_id])


class CouncilSession(Base):
    """A meeting of the SB, numbered within its term separately for Regular and Special sessions.

    Draft and Scheduled sessions can be edited; once Held, attendance is only corrected (docs/adr/0003).
    """

    __tablename__ = "council_sessions"
    __table_args__ = (
        UniqueConstraint("term_id", "kind", "number", name="uq_council_sessions_term_kind_number"),
        CheckConstraint("kind IN ('Regular', 'Special')", name="ck_council_sessions_kind"),
        CheckConstraint("status IN ('Draft', 'Scheduled', 'Held')", name="ck_council_sessions_status"),
    )

    id = Column(Integer, primary_key=True)
    term_id = Column(Integer, ForeignKey("council_terms.id"), nullable=False, index=True)
    kind = Column(String(10), nullable=False)
    number = Column(Integer, nullable=False)
    held_on = Column(Date, nullable=False, index=True)
    status = Column(String(10), nullable=False, default="Draft", server_default="Draft")
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    term = relationship("CouncilTerm", foreign_keys=[term_id])


class SessionAttendance(Base):
    """A member's attendance mark at a session; the latest entry per member is the current one.

    Before the session is Held the entry is updated in place. After that a change is a new entry with
    is_correction and the reason in note, and earlier entries stay (docs/adr/0003).
    """

    __tablename__ = "session_attendance"
    __table_args__ = (
        CheckConstraint("mark IN ('Present', 'Absent', 'On leave', 'Excused')", name="ck_session_attendance_mark"),
    )

    id = Column(Integer, primary_key=True)
    session_id = Column(Integer, ForeignKey("council_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    member_id = Column(Integer, ForeignKey("council_members.id"), nullable=False, index=True)
    mark = Column(String(10), nullable=False)
    note = Column(Text, nullable=True)
    is_correction = Column(Boolean, nullable=False, default=False, server_default="false")
    recorded_by_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    recorded_by = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    member = relationship("CouncilMember", foreign_keys=[member_id])



class SessionItem(Base):
    """An item in a session's order of business: a document, or a titled item with none (a privilege speech).

    Items are added, removed and reordered until the session is Held, then fixed (docs/adr/0003).
    """

    __tablename__ = "session_items"
    __table_args__ = (
        UniqueConstraint("session_id", "document_id", name="uq_session_items_session_document"),
    )

    id = Column(Integer, primary_key=True)
    session_id = Column(Integer, ForeignKey("council_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    section = Column(String(30), nullable=False)
    position = Column(Integer, nullable=False, default=0)
    document_id = Column(Integer, ForeignKey("documents.id", ondelete="SET NULL"), nullable=True, index=True)
    # The document's title when it was added, so the record reads the same if the document changes.
    title = Column(Text, nullable=False)
    added_by = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    document = relationship("Document", foreign_keys=[document_id])
    council_session = relationship("CouncilSession", foreign_keys=[session_id])


class SessionItemOutcome(Base):
    """What the SB did with an item; the latest entry is the current outcome.

    Updated in place until the session is Held; after that a change is a new entry with is_correction
    and the reason in note. stage_before and applied_stages record the stage moves it made, so a
    correction can redo them.
    """

    __tablename__ = "session_item_outcomes"

    id = Column(Integer, primary_key=True)
    item_id = Column(Integer, ForeignKey("session_items.id", ondelete="CASCADE"), nullable=False, index=True)
    outcome = Column(String(40), nullable=False)
    note = Column(Text, nullable=True)
    committee_id = Column(Integer, ForeignKey("committees.id"), nullable=True)
    document_number = Column(String(40), nullable=True)
    series_year = Column(Integer, nullable=True)
    stage_before = Column(String(40), nullable=True)
    applied_stages = Column(Text, nullable=True)  # comma separated, in order
    is_correction = Column(Boolean, nullable=False, default=False, server_default="false")
    recorded_by_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    recorded_by = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    committee = relationship("Committee", foreign_keys=[committee_id])


class SessionItemVote(Base):
    """The vote on an item: method, tally and result; the latest entry is the current vote.

    A nominal vote also lists each member's vote (SessionMemberVote), and its tally is their count.
    """

    __tablename__ = "session_item_votes"
    __table_args__ = (
        CheckConstraint("method IN ('Voice', 'Nominal')", name="ck_session_item_votes_method"),
        CheckConstraint("result IN ('Carried', 'Lost')", name="ck_session_item_votes_result"),
    )

    id = Column(Integer, primary_key=True)
    item_id = Column(Integer, ForeignKey("session_items.id", ondelete="CASCADE"), nullable=False, index=True)
    method = Column(String(10), nullable=False)
    yes = Column(Integer, nullable=False, default=0)
    no = Column(Integer, nullable=False, default=0)
    abstain = Column(Integer, nullable=False, default=0)
    result = Column(String(10), nullable=False)
    note = Column(Text, nullable=True)
    is_correction = Column(Boolean, nullable=False, default=False, server_default="false")
    recorded_by_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    recorded_by = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    member_votes = relationship("SessionMemberVote", cascade="all, delete-orphan", order_by="SessionMemberVote.id")


class SessionMemberVote(Base):
    __tablename__ = "session_member_votes"
    __table_args__ = (
        CheckConstraint("vote IN ('Yes', 'No', 'Abstain')", name="ck_session_member_votes_vote"),
    )

    id = Column(Integer, primary_key=True)
    vote_id = Column(Integer, ForeignKey("session_item_votes.id", ondelete="CASCADE"), nullable=False, index=True)
    member_id = Column(Integer, ForeignKey("council_members.id"), nullable=False)
    vote = Column(String(10), nullable=False)

    member = relationship("CouncilMember", foreign_keys=[member_id])

class Category(Base):
    __tablename__ = "categories"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, nullable=False, index=True)
    is_active = Column(Boolean, nullable=False, default=True, index=True)


class DocumentType(Base):
    __tablename__ = "document_types"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, nullable=False, index=True)
    is_active = Column(Boolean, nullable=False, default=True, index=True)


class Document(Base):
    __tablename__ = "documents"

    id = Column(Integer, primary_key=True, index=True)
    tracking_number = Column(String, unique=True, index=True, nullable=False)
    document_number = Column(String, nullable=True)
    series_year = Column(Integer, nullable=True)
    qr_token = Column(String(64), unique=True, index=True, nullable=False, default=lambda: secrets.token_urlsafe(32))
    title = Column(String, nullable=False, index=True)
    description = Column(Text, nullable=True)

    # legacy free-text columns (kept for backfill compatibility)
    document_type = Column(String, nullable=True, index=True)
    category = Column(String, nullable=True, index=True)
    originating_office = Column(String, nullable=True, index=True)
    current_office = Column(String, nullable=True, index=True)
    assigned_to = Column(String, nullable=True, index=True)

    # normalized FK columns (new)
    document_type_id = Column(Integer, ForeignKey("document_types.id"), nullable=True, index=True)
    category_id = Column(Integer, ForeignKey("categories.id"), nullable=True, index=True)
    originating_office_id = Column(Integer, ForeignKey("offices.id"), nullable=True, index=True)
    current_office_id = Column(Integer, ForeignKey("offices.id"), nullable=True, index=True)

    document_type_rel = relationship("DocumentType", foreign_keys=[document_type_id])
    category_rel = relationship("Category", foreign_keys=[category_id])
    originating_office_rel = relationship("Office", foreign_keys=[originating_office_id])
    current_office_rel = relationship("Office", foreign_keys=[current_office_id])

    status = Column(String, nullable=False, default="Approved", index=True)
    priority = Column(String, nullable=False, default="Medium", index=True)
    is_public = Column(Boolean, nullable=False, default=False, index=True)
    # Set at registration: False means the document can never be made public. True does not publish it.
    public_allowed = Column(Boolean, nullable=False, default=True, server_default=text("true"))
    remarks = Column(Text, nullable=True)
    # What the SB has to do with the document (For Agenda, Posting, Approval…); None when not set.
    action_required = Column(String, nullable=True)
    author = Column(String, nullable=True, index=True)
    session = Column(String, nullable=True, index=True)
    date_registered = Column(String, nullable=True, index=True)
    attachment_name = Column(String, nullable=True)
    qr_code_value = Column(String, nullable=True, index=True)

    # new attachment relation will be defined via Attachment model

    # user references: keep legacy `created_by` string, but add FK to users
    created_by = Column(String, nullable=True, index=True)
    created_by_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    assigned_to_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)

    created_by_rel = relationship("User", foreign_keys=[created_by_id])
    assigned_to_rel = relationship("User", foreign_keys=[assigned_to_id])

    # When the document needs to be acted on; drives the due chips and reminders.
    due_date = Column(Date, nullable=True, index=True)

    # A measure's legislative stage (Backends/backend/stages.py); None for documents that aren't measures.
    # Always the stage of its latest DocumentStageChange.
    stage = Column(String(40), nullable=True, index=True)

    archived = Column(Boolean, nullable=False, default=False, index=True)
    archived_at = Column(DateTime(timezone=True), nullable=True, index=True)
    archived_by = Column(String, nullable=True, index=True)
    # Set when someone extends an archived document past its type's retention period.
    retention_extended_until = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)
    updated_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc), index=True)

    # Every remark ever added, newest first. `remarks` above always holds the newest one's text.
    remark_entries = relationship("DocumentRemark", order_by="DocumentRemark.id.desc()",
                                  cascade="all, delete-orphan", passive_deletes=True)


class DocumentRemark(Base):
    """One remark on a document. Remarks are only ever added: a correction is a newer remark."""
    __tablename__ = "document_remarks"

    id = Column(Integer, primary_key=True, index=True)
    document_id = Column(Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    text = Column(Text, nullable=False)
    # The writer's username when it was written, kept even if the account is later removed.
    author = Column(String, nullable=True)
    author_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)


class DocumentOffice(Base):
    __tablename__ = "document_offices"
    __table_args__ = (
        UniqueConstraint("document_id", "office_id", name="uq_document_offices_document_office"),
    )

    id = Column(Integer, primary_key=True, index=True)
    document_id = Column(Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    office_id = Column(Integer, ForeignKey("offices.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    document = relationship("Document", foreign_keys=[document_id])
    office = relationship("Office", foreign_keys=[office_id])


class DocumentHandoff(Base):
    __tablename__ = "document_handoffs"
    __table_args__ = (
        CheckConstraint("sending_office_id <> receiving_office_id", name="ck_document_handoffs_sender_receiver_diff"),
        CheckConstraint("status IN ('Pending Receipt', 'Received', 'Cancelled', 'Returned')", name="ck_document_handoffs_status"),
        Index("ix_document_handoffs_document_id", "document_id"),
        Index("ix_document_handoffs_sending_office_id", "sending_office_id"),
        Index("ix_document_handoffs_receiving_office_id", "receiving_office_id"),
        Index("ix_document_handoffs_status", "status"),
        Index("ix_document_handoffs_sent_at", "sent_at"),
        Index("ix_document_handoffs_document_status", "document_id", "status"),
        Index(
            "uq_document_handoffs_pending_receipt",
            "document_id",
            unique=True,
            sqlite_where=text("status = 'Pending Receipt'"),
            postgresql_where=text("status = 'Pending Receipt'"),
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    document_id = Column(Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    sending_office_id = Column(Integer, ForeignKey("offices.id", ondelete="CASCADE"), nullable=False)
    receiving_office_id = Column(Integer, ForeignKey("offices.id", ondelete="CASCADE"), nullable=False)
    sending_employee_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    sent_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    status = Column(String(50), nullable=False, default="Pending Receipt")
    # Set when a pending handoff ends without receipt: the sender cancels it or the receiver returns it.
    closed_at = Column(DateTime(timezone=True), nullable=True)
    closed_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    close_reason = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    updated_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc), nullable=False)

    document = relationship("Document", foreign_keys=[document_id])
    sending_office = relationship("Office", foreign_keys=[sending_office_id])
    receiving_office = relationship("Office", foreign_keys=[receiving_office_id])
    sending_employee = relationship("User", foreign_keys=[sending_employee_id])
    closed_by = relationship("User", foreign_keys=[closed_by_user_id])


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, unique=True, index=True, nullable=False)
    hashed_password = Column(String, nullable=False)
    role = Column(String, nullable=False, default="Employee")
    full_name = Column(String, nullable=True)
    email = Column(String, nullable=True, index=True)
    phone = Column(String(30), nullable=True)
    # When an Administrator called or texted this number and the user confirmed it; cleared when it changes.
    phone_verified_at = Column(DateTime(timezone=True), nullable=True)
    # Set when the user changes their password or an administrator resets it; None for one never changed.
    password_changed_at = Column(DateTime(timezone=True), nullable=True)
    # Set when the System Owner adds an Administrator with a temporary password; cleared when they change it.
    must_change_password = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    # Settings -> Preferences, as JSON: {"appearance": "Dark", ...}. Keys left out use the defaults.
    preferences = Column(Text, nullable=True)
    # When the user proved this email is theirs by signing in to Google with it; cleared when the email changes.
    email_verified_at = Column(DateTime(timezone=True), nullable=True)
    # Profile picture: a 256×256 JPEG, base64. Kept in the database so every computer shows it.
    avatar = Column(Text, nullable=True)
    office_id = Column(Integer, ForeignKey("offices.id"), nullable=True, index=True)
    office = relationship("Office", foreign_keys=[office_id], back_populates="users")
    # SB Member accounts only: their seat on the SB, used to fill in the member roster (routes/council.py).
    sb_position = Column(String(60), nullable=True)
    sessions = relationship("UserSession", back_populates="user", cascade="all, delete-orphan")
    permissions = Column(Text, nullable=True, default="[]")
    status = Column(String, nullable=False, default="Active", index=True)
    is_active = Column(Boolean, nullable=False, default=True, index=True)
    last_login = Column(DateTime(timezone=True), nullable=True, index=True)
    # Notifications that happened after this are unread (routes/notifications.py).
    notifications_seen_at = Column(DateTime(timezone=True), nullable=True)
    # Two-step login (two_step.py). totp_secret is set only while it is on; the pending
    # secret waits for the first code during setup; recovery codes are stored as hashes.
    totp_secret = Column(String, nullable=True)
    totp_pending_secret = Column(String, nullable=True)
    totp_enabled_at = Column(DateTime(timezone=True), nullable=True)
    totp_last_step = Column(Integer, nullable=True)
    totp_recovery_codes = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)
    updated_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc), index=True)


class UserSession(Base):
    __tablename__ = "user_sessions"

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(String, unique=True, nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False, index=True)
    last_activity = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False, index=True)
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True, index=True)
    revoke_reason = Column(String, nullable=True)
    user_agent = Column(String, nullable=True)
    ip_address = Column(String, nullable=True)
    user = relationship("User", back_populates="sessions", foreign_keys=[user_id])


class Attachment(Base):
    __tablename__ = "attachments"

    id = Column(Integer, primary_key=True, index=True)
    document_id = Column(Integer, ForeignKey("documents.id"), nullable=False, index=True)
    original_filename = Column(String, nullable=False)
    stored_path = Column(String, nullable=False)
    mime_type = Column(String, nullable=True)
    size = Column(Integer, nullable=True)
    checksum = Column(String, nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)


class DocumentTrackingNumberAlias(Base):
    __tablename__ = "document_tracking_number_aliases"
    __table_args__ = (
        UniqueConstraint("tracking_number", name="uq_tracking_number_alias_tracking_number"),
        UniqueConstraint("document_id", "tracking_number", name="uq_tracking_number_alias_document_tracking"),
    )

    id = Column(Integer, primary_key=True)
    document_id = Column(Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    tracking_number = Column(String, nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class DocumentReceipt(Base):
    __tablename__ = "document_receipts"
    __table_args__ = (
        UniqueConstraint("handoff_id", name="uq_document_receipts_handoff"),
        Index("ix_document_receipts_handoff_id", "handoff_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    document_id = Column(Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    office_id = Column(Integer, ForeignKey("offices.id", ondelete="CASCADE"), nullable=False, index=True)
    handoff_id = Column(Integer, ForeignKey("document_handoffs.id", ondelete="SET NULL"), nullable=True)
    confirmed_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    status = Column(String, nullable=False, default="Received", index=True)
    confirmed_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False, index=True)
    updated_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc), nullable=False, index=True)

    document = relationship("Document", foreign_keys=[document_id])
    office = relationship("Office", foreign_keys=[office_id])
    handoff = relationship("DocumentHandoff", foreign_keys=[handoff_id])
    confirmed_by = relationship("User", foreign_keys=[confirmed_by_user_id])


class DocumentAction(Base):
    __tablename__ = "document_actions"
    __table_args__ = (
        CheckConstraint(
            "action_type IN ('Received', 'Signed', 'Reviewed', 'Approved', 'Noted', 'Other')",
            name="ck_document_actions_action_type",
        ),
        Index("ix_document_actions_document_id", "document_id"),
        Index("ix_document_actions_office_id", "office_id"),
        Index("ix_document_actions_employee_id", "employee_id"),
        Index("ix_document_actions_handoff_id", "handoff_id"),
        Index("ix_document_actions_performed_at", "performed_at"),
        Index("ix_document_actions_action_type", "action_type"),
        Index("ix_document_actions_created_at", "created_at"),
        Index("ix_document_actions_document_performed", "document_id", "performed_at", "id"),
    )

    id = Column(Integer, primary_key=True)
    document_id = Column(Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    office_id = Column(Integer, ForeignKey("offices.id", ondelete="CASCADE"), nullable=False)
    employee_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    handoff_id = Column(Integer, ForeignKey("document_handoffs.id"), nullable=False)
    action_type = Column(String(50), nullable=False)
    notes = Column(Text, nullable=True)
    performed_at = Column(DateTime(timezone=True), nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    document = relationship("Document", foreign_keys=[document_id])
    office = relationship("Office", foreign_keys=[office_id])
    employee = relationship("User", foreign_keys=[employee_id])
    handoff = relationship("DocumentHandoff", foreign_keys=[handoff_id])


class TodaysDocument(Base):
    """A document an employee has set for SB Members to have at hand on a given day."""

    __tablename__ = "todays_documents"
    __table_args__ = (
        UniqueConstraint("scheduled_for", "document_id", name="uq_todays_documents_date_document"),
        Index("ix_todays_documents_scheduled_for_position", "scheduled_for", "position"),
    )

    id = Column(Integer, primary_key=True)
    scheduled_for = Column(Date, nullable=False, index=True)
    document_id = Column(Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    position = Column(Integer, nullable=False, default=0)
    note = Column(Text, nullable=True)
    added_by_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    document = relationship("Document", foreign_keys=[document_id])
    added_by = relationship("User", foreign_keys=[added_by_id])


class TemporaryDocument(Base):
    """A document set for SB Members for one day only: an ordinance from the system or an uploaded MOA.

    After its day it is archived (worked out from scheduled_for, nothing moves) and is due for
    deletion TEMPORARY_KEEP_DAYS later, or on kept_until when someone keeps it longer.
    """

    __tablename__ = "temporary_documents"
    __table_args__ = (UniqueConstraint("scheduled_for", "document_id", name="uq_temporary_documents_date_document"),)

    id = Column(Integer, primary_key=True)
    scheduled_for = Column(Date, nullable=False, index=True)
    # Set for an ordinance; the MOA columns are set instead for an uploaded file.
    document_id = Column(Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=True, index=True)
    title = Column(String, nullable=True)
    original_filename = Column(String, nullable=True)
    stored_path = Column(String, nullable=True)
    mime_type = Column(String, nullable=True)
    size = Column(Integer, nullable=True)
    kept_until = Column(Date, nullable=True)
    added_by_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    document = relationship("Document", foreign_keys=[document_id])
    added_by = relationship("User", foreign_keys=[added_by_id])


class DocumentStageChange(Base):
    """One entry in a measure's stage history. Never edited or deleted: a mistake gets a new
    entry with is_correction and a reason (docs/adr/0003)."""

    __tablename__ = "document_stage_changes"

    id = Column(Integer, primary_key=True)
    document_id = Column(Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    stage = Column(String(40), nullable=False)
    previous_stage = Column(String(40), nullable=True)
    # The day it happened, which can be earlier than the day it was recorded.
    effective_on = Column(Date, nullable=False)
    committee_id = Column(Integer, ForeignKey("committees.id"), nullable=True)
    # The session whose outcome made this change, if any.
    session_id = Column(Integer, ForeignKey("council_sessions.id", ondelete="SET NULL"), nullable=True, index=True)
    note = Column(Text, nullable=True)
    is_correction = Column(Boolean, nullable=False, default=False, server_default="false")
    changed_by_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    changed_by = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    committee = relationship("Committee", foreign_keys=[committee_id])
    session = relationship("CouncilSession", foreign_keys=[session_id])


class DocumentHistory(Base):
    __tablename__ = "document_history"

    id = Column(Integer, primary_key=True, index=True)
    document_id = Column(Integer, ForeignKey("documents.id"), nullable=False, index=True)
    action = Column(String, nullable=False, index=True)
    actor = Column(String, nullable=True, index=True)
    from_office = Column(String, nullable=True)
    to_office = Column(String, nullable=True)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)


class RegistrationRequest(Base):
    __tablename__ = "registration_requests"

    id = Column(Integer, primary_key=True, index=True)
    registration_reference = Column(String, unique=True, index=True, nullable=False)

    first_name = Column(String, nullable=False)
    middle_name = Column(String, nullable=True)
    last_name = Column(String, nullable=False)
    suffix = Column(String, nullable=True)

    contact_number = Column(String, nullable=True)
    email = Column(String, nullable=False, index=True)
    username = Column(String, nullable=False, index=True)

    office = Column(String, nullable=True)
    position = Column(String, nullable=True)
    requested_access = Column(String, nullable=True)
    assigned_role = Column(String, nullable=True)

    id_type = Column(String, nullable=True)
    id_number = Column(String, nullable=True)
    id_file_path = Column(String, nullable=True)

    # store hashed password only
    hashed_password = Column(String, nullable=False)

    status = Column(String, nullable=False, default="Pending", index=True)
    rejection_reason = Column(Text, nullable=True)

    reviewed_by = Column(String, nullable=True, index=True)
    reviewed_at = Column(DateTime(timezone=True), nullable=True, index=True)
    approved_by = Column(String, nullable=True, index=True)
    approved_at = Column(DateTime(timezone=True), nullable=True, index=True)
    rejected_by = Column(String, nullable=True, index=True)
    rejected_at = Column(DateTime(timezone=True), nullable=True, index=True)

    notes = Column(Text, nullable=True)

    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)
    updated_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc), index=True)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True, index=True)
    actor = Column(String, nullable=False, index=True)
    action = Column(String, nullable=False, index=True)
    target_type = Column(String, nullable=True, index=True)
    target_id = Column(String, nullable=True, index=True)
    details = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)


class SystemSetting(Base):
    __tablename__ = "system_settings"

    id = Column(Integer, primary_key=True, index=True)
    key = Column(String, nullable=False, unique=True, index=True)
    value = Column(Text, nullable=False, default="{}")
    category = Column(String, nullable=False, default="system", index=True)
    description = Column(Text, nullable=True)
    updated_by = Column(String, nullable=True)
    updated_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc), index=True)


class StatusLookup(Base):
    __tablename__ = "status_lookup"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, nullable=False, index=True)


class PriorityLookup(Base):
    __tablename__ = "priority_lookup"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, nullable=False, index=True)


class PublicSubmission(Base):
    """A complaint or document sent in from the public site, without an account.

    Only the sender holds `token` (in their tracking link and QR); the reference alone, without
    the contact they gave, shows nothing.
    """

    __tablename__ = "public_submissions"
    __table_args__ = (CheckConstraint("kind IN ('Complaint', 'Document')", name="ck_public_submissions_kind"),)

    id = Column(Integer, primary_key=True)
    kind = Column(String, nullable=False, index=True)
    reference = Column(String, unique=True, index=True, nullable=True)  # set from the id right after insert
    token = Column(String(64), unique=True, index=True, nullable=False, default=lambda: secrets.token_urlsafe(32))
    name = Column(String, nullable=False)
    contact = Column(String, nullable=False)
    subject = Column(String, nullable=True)
    details = Column(Text, nullable=True)
    original_filename = Column(String, nullable=True)
    stored_path = Column(String, nullable=True)
    submitted_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    viewed_at = Column(DateTime(timezone=True), nullable=True)
    viewed_by = Column(String, nullable=True)
    received_at = Column(DateTime(timezone=True), nullable=True)
    received_by = Column(String, nullable=True)


class LoginTicket(Base):
    """A login waiting for its Continue-with-Google second step.

    The login screen holds the ticket (stored here only as its sha256); Google's callback finds the
    row by `state_id` and approves it; the login screen then trades the ticket for a session once.
    """

    __tablename__ = "login_tickets"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    ticket_hash = Column(String(64), unique=True, nullable=False)
    state_id = Column(String(64), unique=True, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    expires_at = Column(DateTime(timezone=True), nullable=False)
    approved_at = Column(DateTime(timezone=True), nullable=True)


class Feedback(Base):
    """A bug report, suggestion or question sent from any app; the Administrator reads and resolves it.

    A logged-in sender is known by `username` and `role`; a public visitor may leave a name and contact.
    """

    __tablename__ = "feedback"
    __table_args__ = (
        CheckConstraint("kind IN ('Bug', 'Suggestion', 'Question')", name="ck_feedback_kind"),
        CheckConstraint("status IN ('New', 'Read', 'Resolved')", name="ck_feedback_status"),
    )

    id = Column(Integer, primary_key=True)
    kind = Column(String, nullable=False)
    message = Column(Text, nullable=False)
    screen = Column(String, nullable=True)  # where it was sent from: staff, member or public, and the screen
    username = Column(String, nullable=True, index=True)
    role = Column(String, nullable=True)
    name = Column(String, nullable=True)
    contact = Column(String, nullable=True)
    screenshot_path = Column(String, nullable=True)
    original_filename = Column(String, nullable=True)
    submitted_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    status = Column(String, nullable=False, default="New", server_default="New", index=True)
    handled_by = Column(String, nullable=True)
    handled_at = Column(DateTime(timezone=True), nullable=True)
