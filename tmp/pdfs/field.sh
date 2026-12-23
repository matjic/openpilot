set -eu
~/.cache/codex-runtimes/*/dependencies/python/bin/python3 tmp/pdfs/field.py
pdftoppm -scale-to 820 -png output/pdf/outback-field-guide.pdf tmp/pdfs/field
