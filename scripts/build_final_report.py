from pathlib import Path

from build_stage1_report import main


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    main(root / "docs/final-report.md", root / "docs/final-report.docx",
         "Итоговый отчёт API Action Guard A2")
