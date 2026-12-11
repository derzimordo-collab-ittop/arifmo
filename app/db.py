from sqlalchemy import create_engine, event, String, Integer, Boolean, ForeignKey, BigInteger, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

class Base(DeclarativeBase): pass

class User(Base):
    __tablename__ = 'users'
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    name: Mapped[str] = mapped_column(String(50))
    password: Mapped[str] = mapped_column(String(255))
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    diagnostic_done: Mapped[bool] = mapped_column(Boolean, default=False)
    diagnostic_count: Mapped[int] = mapped_column(Integer, default=0)
    last_email: Mapped[int] = mapped_column(BigInteger, default=0)
    created: Mapped[int] = mapped_column(BigInteger)

class Skill(Base):
    __tablename__ = 'skills'
    __table_args__ = (UniqueConstraint('user_id', 'op'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), index=True)
    op: Mapped[str] = mapped_column(String(8))
    level: Mapped[int] = mapped_column(Integer, default=1)
    window: Mapped[str] = mapped_column(String(5), default='')
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    correct: Mapped[int] = mapped_column(Integer, default=0)

class Exercise(Base):
    __tablename__ = 'exercises'
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), index=True)
    mode: Mapped[str] = mapped_column(String(10))
    op: Mapped[str] = mapped_column(String(8))
    level: Mapped[int] = mapped_column(Integer)
    a: Mapped[int] = mapped_column(Integer)
    b: Mapped[int] = mapped_column(Integer)
    expected: Mapped[int] = mapped_column(Integer)
    answer: Mapped[int | None] = mapped_column(Integer, nullable=True)
    correct: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    canceled: Mapped[bool] = mapped_column(Boolean, default=False)
    created: Mapped[int] = mapped_column(BigInteger)

class LoginSession(Base):
    __tablename__ = 'login_sessions'
    token: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), index=True)
    expires: Mapped[int] = mapped_column(BigInteger, index=True)

class RateLimit(Base):
    __tablename__ = 'rate_limits'
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    count: Mapped[int] = mapped_column(Integer)
    until: Mapped[int] = mapped_column(BigInteger, index=True)

def make_db(url):
    if url.startswith(('postgres://', 'postgresql://')):
        url = 'postgresql+psycopg://' + url.split('://', 1)[1]
    sqlite = url.startswith('sqlite')
    engine = create_engine(url, pool_pre_ping=True, **({'connect_args': {'check_same_thread': False, 'timeout': 15}} if sqlite else {'pool_size': 3, 'max_overflow': 2, 'pool_recycle': 300, 'connect_args': {'prepare_threshold': None}}))
    if sqlite:
        @event.listens_for(engine, 'connect')
        def setup(conn, _):
            cur = conn.cursor(); cur.execute('PRAGMA foreign_keys=ON'); cur.close()
    return engine, sessionmaker(engine, expire_on_commit=False)
