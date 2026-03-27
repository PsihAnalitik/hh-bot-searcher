from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from models import Base


def init_database(url: str) -> sessionmaker[Session]:
    engine = create_engine(url, echo=False)
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine, expire_on_commit=False)
