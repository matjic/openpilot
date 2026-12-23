set -eu
~/.cache/codex-runtimes/*/dependencies/python/bin/python3 tmp/pdfs/quick.py
pdftoppm -singlefile -scale-to 820 -png output/pdf/outback-quick-guide.pdf tmp/pdfs/quick
