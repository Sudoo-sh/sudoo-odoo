# PDF generator for the manuals

`make_pdfs.py` builds the PDF manuals in `docs/` from the Markdown files next to them.

| Name | Markdown | PDF |
| :--- | :--- | :--- |
| user-en | USER_MANUAL.md | Sudoo.sh_for_Odoo_User_Manual_EN.pdf |
| user-ar | USER_MANUAL_AR_FULL.md | Sudoo.sh_for_Odoo_User_Manual_AR_draft.pdf |
| overview | TECHNICAL_OVERVIEW.md | Sudoo.sh_for_Odoo_Technical_Overview.pdf |
| checklist | COMPLETENESS.md | Sudoo.sh_for_Odoo_Completeness_Checklist.pdf |

## Run

    pip install reportlab arabic-reshaper python-bidi
    # fonts: DejaVu Sans and Noto Naskh Arabic (Debian: apt install fonts-dejavu-core fonts-noto-core)
    python3 docs/tools/make_pdfs.py            # all four
    python3 docs/tools/make_pdfs.py user-en    # one

Run it from anywhere; it finds `docs/` from its own path and writes the PDFs there.

## Notes

- Pictures are looked up in `docs/images/clickthrough/` by file name first, then by the path in the Markdown.
  Those are screenshots of a throwaway Odoo 20.0 with sample data (real panel 3.8.x, stubbed engine).
  The images under `static/description/screenshots/` in the modules are for the Apps store and are not touched.
- Arabic is laid out line by line (ReportLab has no right-to-left layout). Bold and monospace inside Arabic
  paragraphs are dropped; headings and table heads stay bold.
- `USER_MANUAL_AR_FULL.md` is a translation of `USER_MANUAL.md` and needs a native reader before it is
  published. The older `Sudoo.sh_for_Odoo_User_Manual_AR.pdf` is left as it was.
- Font folders are listed in `FONT_DIRS` at the top of the script.
