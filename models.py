from datetime import datetime
from sqlalchemy import String, Integer, DateTime, Boolean, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Vacancy(Base):
    __tablename__ = "vacancies"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    hh_id: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(500))
    company_name: Mapped[str] = mapped_column(String(300), default="")
    url: Mapped[str] = mapped_column(String(500))

    salary_from: Mapped[int | None] = mapped_column(Integer, nullable=True)
    salary_to: Mapped[int | None] = mapped_column(Integer, nullable=True)
    salary_currency: Mapped[str | None] = mapped_column(String(10), nullable=True)
    salary_gross: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    experience: Mapped[str] = mapped_column(String(100), default="")
    work_format: Mapped[str] = mapped_column(String(200), default="")
    schedule: Mapped[str] = mapped_column(String(200), default="")
    working_hours: Mapped[str] = mapped_column(String(200), default="")
    employment_form: Mapped[str] = mapped_column(String(100), default="")
    accept_labor_contract: Mapped[bool] = mapped_column(Boolean, default=False)

    area: Mapped[str] = mapped_column(String(100), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    key_skills: Mapped[str] = mapped_column(Text, default="")
    snippet_requirement: Mapped[str] = mapped_column(Text, default="")
    snippet_responsibility: Mapped[str] = mapped_column(Text, default="")

    published_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    found_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    is_suitable: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    match_comment: Mapped[str] = mapped_column(Text, default="")

    def salary_display(self) -> str:
        if not self.salary_from and not self.salary_to:
            return "Не указана"
        parts = []
        if self.salary_from:
            parts.append(f"от {self.salary_from:,}")
        if self.salary_to:
            parts.append(f"до {self.salary_to:,}")
        cur = self.salary_currency or "RUR"
        gross = " (до вычета)" if self.salary_gross else ""
        return " ".join(parts) + f" {cur}{gross}"
