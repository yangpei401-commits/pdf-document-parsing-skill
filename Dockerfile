FROM python:3.12-slim

# The parser is standard-library only. The optional packages below are used
# exclusively by the test fixtures / optional fallback backend:
#   pillow  -> rasterising the scanned fixture
#   pymupdf -> optional alternate backend, never required
RUN pip install --no-cache-dir --quiet pillow

WORKDIR /w
COPY . /w

# Smoke test at build time: parse a fixture and check the result is consistent.
RUN python3 tests/make_corpus.py /tmp/corpus \
 && python3 scripts/parse_pdf.py --input /tmp/corpus/two_column.pdf \
        --case examples/minimal_case/case.json --out /tmp/result.json \
 && python3 scripts/selfcheck.py /tmp/result.json

# Default: run the benchmark and write the summary.
CMD ["python3", "src/reproduce.py", "--out", "/w/results"]
