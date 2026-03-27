from pathlib import Path
from datetime import datetime
from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill
from openpyxl.utils import get_column_letter
from models import Vacancy
from loguru import logger


HEADER_FILL = PatternFill(start_color="2B5797", end_color="2B5797", fill_type="solid")
HEADER_FONT = Font(name="Calibri", bold=True, color="FFFFFF", size=11)
HOT_FILL = PatternFill(start_color="FFF2CC", end_color="FFF2CC", fill_type="solid")
BODY_FONT = Font(name="Calibri", size=11)
LINK_FONT = Font(name="Calibri", size=11, color="0563C1", underline="single")

COLUMNS = [
    ("Название вакансии", 45),
    ("Компания", 30),
    ("ЗП", 25),
    ("Опыт работы", 20),
    ("Формат работы", 20),
    ("График", 15),
    ("Подходит", 12),
    ("Комментарий AI", 50),
    ("Ссылка", 40),
]


def generate_report(
    vacancies: list[Vacancy],
    output_dir: Path | None = None,
) -> Path:
    """Generate an Excel report and return the file path."""
    if output_dir is None:
        output_dir = Path(__file__).parent / "reports"
    output_dir.mkdir(exist_ok=True)

    ts = datetime.now().strftime("%Y-%m-%d_%H-%M")
    filepath = output_dir / f"vacancies_{ts}.xlsx"

    wb = Workbook()

    _fill_main_sheet(wb.active, vacancies)

    hot = vacancies[:5]
    if hot:
        ws_hot = wb.create_sheet("Топ-5 горячих")
        _fill_main_sheet(ws_hot, hot, hot_highlight=True)

    wb.save(filepath)
    logger.info(f"Report saved: {filepath}")
    return filepath


def _fill_main_sheet(
    ws,
    vacancies: list[Vacancy],
    hot_highlight: bool = False,
):
    ws.title = ws.title or "Все вакансии"

    for col_idx, (title, width) in enumerate(COLUMNS, start=1):
        cell = ws.cell(row=1, column=col_idx, value=title)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.column_dimensions[get_column_letter(col_idx)].width = width

    for row_idx, v in enumerate(vacancies, start=2):
        if v.is_suitable is None:
            verdict = "—"
        else:
            verdict = "Да" if v.is_suitable else "Нет"

        row_data = [
            v.title,
            v.company_name,
            v.salary_display(),
            v.experience,
            v.work_format,
            v.schedule,
            verdict,
            v.match_comment or "",
            v.url,
        ]
        for col_idx, value in enumerate(row_data, start=1):
            cell = ws.cell(row=row_idx, column=col_idx, value=value)
            cell.font = BODY_FONT
            cell.alignment = Alignment(vertical="top", wrap_text=True)

            if hot_highlight:
                cell.fill = HOT_FILL

        link_cell = ws.cell(row=row_idx, column=len(COLUMNS))
        link_cell.hyperlink = v.url
        link_cell.font = LINK_FONT

    ws.auto_filter.ref = ws.dimensions
