from app.services.chunking_service import chunk_source
from app.services.code_processing_service import detect_language


def test_language_detection_supports_requested_source_formats() -> None:
    expected = {
        "src/main.py": "Python",
        "src/main.c": "C",
        "src/math.cpp": "C++",
        "src/Main.java": "Java",
        "web/app.js": "JavaScript",
        "web/app.ts": "TypeScript",
        "db/schema.sql": "SQL",
        "web/index.html": "HTML",
        "web/site.css": "CSS",
    }

    assert {path: detect_language(path) for path in expected} == expected
    assert detect_language("../outside.py") is None
    assert detect_language("docs/README.md") is None


def test_python_chunks_prefer_function_and_class_boundaries_with_line_numbers() -> None:
    source = (
        "# module comment\n"
        "\n"
        "def parse_value(value):\n"
        "    return int(value)\n"
        "\n"
        "class Parser:\n"
        "    def parse(self, value):\n"
        "        return int(value)\n"
    )

    chunks = chunk_source(source, "src/parser.py")

    assert [(chunk.start_line, chunk.end_line) for chunk in chunks] == [(1, 2), (3, 4), (6, 8)]
    assert "def parse_value" in chunks[1].source_text
    assert "class Parser" in chunks[2].source_text
    assert chunks[1].file_path == "src/parser.py"
    assert chunks[1].language == "Python"
    assert chunks[1].content_hash


def test_c_and_javascript_declarations_are_kept_as_meaningful_chunks() -> None:
    c_chunks = chunk_source(
        "#include <stdlib.h>\nint add(int left, int right) {\n    return left + right;\n}\n",
        "src/math.c",
    )
    js_chunks = chunk_source(
        "function parseValue(value) {\n  return Number(value);\n}\n",
        "web/parser.js",
    )

    assert any("int add" in chunk.source_text for chunk in c_chunks)
    assert any("function parseValue" in chunk.source_text for chunk in js_chunks)
    assert next(chunk for chunk in c_chunks if "int add" in chunk.source_text).start_line == 2
    assert (
        next(chunk for chunk in js_chunks if "function parseValue" in chunk.source_text).end_line
        == 3
    )


def test_cpp_and_java_declarations_are_kept_as_meaningful_chunks() -> None:
    cpp_chunks = chunk_source(
        "class Parser {\npublic:\n    int parse() { return 1; }\n};\n",
        "src/parser.cpp",
    )
    java_chunks = chunk_source(
        "class Parser {\n    int parse() {\n        return 1;\n    }\n}\n",
        "src/Parser.java",
    )
    ts_chunks = chunk_source(
        "function parseValue(value: string): string {\n    return value.trim();\n}\n",
        "src/parser.ts",
    )

    assert any("class Parser" in chunk.source_text for chunk in cpp_chunks)
    assert any("class Parser" in chunk.source_text for chunk in java_chunks)
    assert any("function parseValue" in chunk.source_text for chunk in ts_chunks)
    assert (
        next(chunk for chunk in cpp_chunks if "class Parser" in chunk.source_text).start_line == 1
    )
    assert next(chunk for chunk in java_chunks if "class Parser" in chunk.source_text).end_line == 5


def test_sql_html_and_css_use_language_specific_parsers() -> None:
    samples = {
        "schema.sql": "CREATE TABLE users (id INTEGER PRIMARY KEY);\n",
        "index.html": "<main>\n  <p>Hi</p>\n</main>\n",
        "site.css": ".main {\n  color: blue;\n}\n",
    }

    for path, source in samples.items():
        chunks = chunk_source(source, path)
        assert chunks
        assert chunks[0].source_text.strip() in source
        assert chunks[0].language == detect_language(path)


def test_sql_routines_and_javascript_arrow_functions_keep_declaration_context() -> None:
    sql_chunks = chunk_source(
        "CREATE FUNCTION parse_value(input TEXT)\n"
        "RETURNS TEXT AS $$\n"
        "SELECT input;\n"
        "$$ LANGUAGE SQL;\n",
        "schema.sql",
    )
    js_chunks = chunk_source(
        "const parseValue = (input) => input.trim();\n",
        "parser.js",
    )

    assert len(sql_chunks) == 1
    assert sql_chunks[0].start_line == 1
    assert "CREATE FUNCTION" in sql_chunks[0].source_text
    assert js_chunks[0].source_text.startswith("const parseValue")


def test_comments_and_source_whitespace_are_preserved() -> None:
    source = "# Keep this explanation.\n\ndef value():\n    return  1\n"

    chunks = chunk_source(source, "value.py")

    assert any("# Keep this explanation." in chunk.source_text for chunk in chunks)
    assert any("return  1" in chunk.source_text for chunk in chunks)


def test_empty_comment_markers_are_removed_without_shifting_lines() -> None:
    source = "#   \n\ndef value():\n    return 1\n"

    chunks = chunk_source(source, "value.py")

    assert all("#" not in chunk.source_text for chunk in chunks)
    function = next(chunk for chunk in chunks if "def value" in chunk.source_text)
    assert function.start_line == 3


def test_line_ranges_handle_crlf_and_legacy_cr_line_endings() -> None:
    crlf = chunk_source("def first():\r\n    return 1\r\n", "first.py")
    legacy_cr = chunk_source("def second():\r    return 2\r", "second.py")

    assert (crlf[0].start_line, crlf[0].end_line) == (1, 2)
    assert (legacy_cr[0].start_line, legacy_cr[0].end_line) == (1, 2)


def test_large_functions_use_bounded_fallback_chunks_with_line_references() -> None:
    source = "def large():\n" + "".join(f"    value_{index} = {index}\n" for index in range(60))

    chunks = chunk_source(source, "large.py", max_chars=120, overlap_lines=2)

    assert len(chunks) > 1
    assert all(len(chunk.source_text) <= 120 for chunk in chunks)
    assert chunks[0].start_line == 1
    assert chunks[-1].end_line == 61


def test_empty_and_unsupported_sources_are_skipped() -> None:
    assert chunk_source("", "src/main.py") == []
    assert chunk_source("some prose", "docs/guide.md") == []
