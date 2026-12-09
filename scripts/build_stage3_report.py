from pathlib import Path
from build_stage1_report import main


if __name__ == "__main__":
    root=Path(__file__).resolve().parents[1]
    main(root/"docs/stage3-report.md",root/"docs/stage3-report.docx","Этап 3 исследования")
