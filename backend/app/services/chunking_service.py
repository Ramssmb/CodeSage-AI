import hashlib
from dataclasses import dataclass
from functools import lru_cache

from app.services.code_processing_service import detect_language

STRUCTURAL_NODES: dict[str, set[str]] = {
    "Python": {"function_definition", "class_definition", "decorated_definition"},
    "C": {"function_definition", "struct_specifier", "enum_specifier"},
    "C++": {
        "function_definition",
        "class_specifier",
        "struct_specifier",
        "enum_specifier",
        "namespace_definition",
    },
    "Java": {
        "method_declaration",
        "constructor_declaration",
        "class_declaration",
        "interface_declaration",
        "enum_declaration",
        "record_declaration",
    },
    "JavaScript": {
        "function_declaration",
        "generator_function_declaration",
        "method_definition",
        "class_declaration",
    },
    "TypeScript": {
        "function_declaration",
        "generator_function_declaration",
        "method_definition",
        "class_declaration",
        "interface_declaration",
        "enum_declaration",
    },
    "SQL": {
        "create_function",
        "create_procedure",
        "create_table",
        "create_view",
    },
    "HTML": {"element"},
    "CSS": {"rule_set", "at_rule"},
}


@dataclass(frozen=True)
class CodeChunkDraft:
    file_path: str
    language: str
    start_line: int
    end_line: int
    source_text: str
    content_hash: str


@lru_cache(maxsize=9)
def _parser(language: str):
    from tree_sitter_language_pack import get_parser

    parser_language = {
        "C++": "cpp",
        "JavaScript": "javascript",
        "TypeScript": "typescript",
        "Python": "python",
        "C": "c",
        "Java": "java",
        "SQL": "sql",
        "HTML": "html",
        "CSS": "css",
    }[language]
    return get_parser(parser_language)


def _is_structural(node, language: str) -> bool:
    if node.type in STRUCTURAL_NODES[language]:
        return True
    if language in {"JavaScript", "TypeScript"} and node.type == "lexical_declaration":
        pending = list(node.named_children)
        while pending:
            descendant = pending.pop()
            if descendant.type == "arrow_function":
                return True
            pending.extend(descendant.named_children)
    if language in {"JavaScript", "TypeScript"} and node.type == "variable_declarator":
        return any(descendant.type == "arrow_function" for descendant in node.named_children)
    return False


def _structural_ranges(root, language: str, raw: bytes, max_chars: int) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []

    def visit(node) -> None:
        if _is_structural(node, language):
            start, end = node.start_byte, node.end_byte
            text = raw[start:end].decode("utf-8")
            if len(text) <= max_chars:
                ranges.append((start, end))
                return
        for child in node.named_children:
            visit(child)

    visit(root)
    return sorted(ranges)


def _is_empty_comment(comment: bytes, language: str) -> bool:
    text = comment.decode("utf-8")
    if language == "Python" and text.startswith("#"):
        body = text[1:]
    elif language == "SQL" and text.startswith("--"):
        body = text[2:]
    elif language == "HTML" and text.startswith("<!--") and text.endswith("-->"):
        body = text[4:-3]
    elif text.startswith("//"):
        body = text[2:]
    elif text.startswith("/*") and text.endswith("*/"):
        body = text[2:-2]
    else:
        return False
    return not body.strip(" \t\r\n*/")


def _empty_comment_ranges(root, language: str, raw: bytes) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    pending = [root]
    while pending:
        node = pending.pop()
        if node.type == "comment" and _is_empty_comment(
            raw[node.start_byte : node.end_byte], language
        ):
            ranges.append((node.start_byte, node.end_byte))
        else:
            pending.extend(node.named_children)
    return ranges


def _line_number(raw: bytes, offset: int) -> int:
    prefix = raw[:offset]
    return prefix.count(b"\n") + prefix.count(b"\r") - prefix.count(b"\r\n") + 1


def _make_chunk(
    language: str, path: str, raw: bytes, start: int, end: int
) -> CodeChunkDraft | None:
    if end <= start:
        return None
    source_text = raw[start:end].decode("utf-8")
    if not source_text.strip():
        return None
    start_line = _line_number(raw, start)
    chunk_bytes = raw[start:end]
    newlines = chunk_bytes.count(b"\n") + chunk_bytes.count(b"\r") - chunk_bytes.count(b"\r\n")
    ends_with_newline = chunk_bytes.endswith((b"\n", b"\r"))
    end_line = start_line + newlines - int(ends_with_newline)
    return CodeChunkDraft(
        file_path=path,
        language=language,
        start_line=start_line,
        end_line=max(start_line, end_line),
        source_text=source_text,
        content_hash=hashlib.sha256(source_text.encode("utf-8")).hexdigest(),
    )


def _fallback_chunks(
    language: str,
    path: str,
    lines: list[str],
    start_index: int,
    end_index: int,
    max_chars: int,
    overlap_lines: int,
) -> list[CodeChunkDraft]:
    result: list[CodeChunkDraft] = []
    cursor = start_index
    while cursor < end_index:
        fragment = lines[cursor]
        if len(fragment) > max_chars:
            for offset in range(0, len(fragment), max_chars):
                part = fragment[offset : offset + max_chars]
                if part.strip():
                    result.append(
                        CodeChunkDraft(
                            file_path=path,
                            language=language,
                            start_line=cursor + 1,
                            end_line=cursor + 1,
                            source_text=part,
                            content_hash=hashlib.sha256(part.encode("utf-8")).hexdigest(),
                        )
                    )
            cursor += 1
            continue

        chunk_start = cursor
        chunk_end = cursor
        current_size = 0
        while chunk_end < end_index:
            line_size = len(lines[chunk_end])
            if chunk_end > chunk_start and current_size + line_size > max_chars:
                break
            current_size += line_size
            chunk_end += 1
            if current_size >= max_chars:
                break

        text = "".join(lines[chunk_start:chunk_end])
        if text.strip():
            result.append(
                CodeChunkDraft(
                    file_path=path,
                    language=language,
                    start_line=chunk_start + 1,
                    end_line=max(chunk_start + 1, chunk_end),
                    source_text=text,
                    content_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                )
            )
        if chunk_end >= end_index:
            break
        cursor = max(chunk_start + 1, chunk_end - overlap_lines)
    return result


def chunk_source(
    source: str,
    path: str,
    *,
    max_chars: int = 6_000,
    overlap_lines: int = 5,
) -> list[CodeChunkDraft]:
    language = detect_language(path)
    if language is None or not source or not source.strip():
        return []
    if max_chars < 1 or overlap_lines < 0:
        raise ValueError("Chunk limits must be positive and overlap cannot be negative.")

    raw = source.encode("utf-8")
    ranges: list[tuple[int, int]] = []
    try:
        parser = _parser(language)
        tree = parser.parse(raw)
        if not tree.root_node.has_error:
            comment_ranges = _empty_comment_ranges(tree.root_node, language, raw)
            if comment_ranges:
                cleaned = bytearray(raw)
                for start, end in comment_ranges:
                    for offset in range(start, end):
                        if cleaned[offset] not in {10, 13}:
                            cleaned[offset] = 32
                raw = bytes(cleaned)
                tree = parser.parse(raw)
            ranges = _structural_ranges(tree.root_node, language, raw, max_chars)
    except (ImportError, LookupError, ValueError):
        ranges = []

    lines = raw.decode("utf-8").splitlines(keepends=True)
    if not lines:
        return []
    if not ranges:
        return _fallback_chunks(language, path, lines, 0, len(lines), max_chars, overlap_lines)

    structural_chunks = [
        chunk
        for start, end in ranges
        if (chunk := _make_chunk(language, path, raw, start, end)) is not None
    ]
    covered_lines: set[int] = set()
    for chunk in structural_chunks:
        covered_lines.update(range(chunk.start_line - 1, chunk.end_line))

    fallback: list[CodeChunkDraft] = []
    index = 0
    while index < len(lines):
        if index in covered_lines:
            index += 1
            continue
        start = index
        while index < len(lines) and index not in covered_lines:
            index += 1
        fallback.extend(
            _fallback_chunks(language, path, lines, start, index, max_chars, overlap_lines)
        )

    return sorted(
        [*structural_chunks, *fallback],
        key=lambda chunk: (chunk.start_line, chunk.end_line, chunk.content_hash),
    )
