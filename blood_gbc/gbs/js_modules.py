"""Bundle CommonJS and ES event modules from the event's own directory."""

from __future__ import annotations

import base64

from tree_sitter import Parser

from .event_js import LANGUAGE, PluginError, children, field, text


def transform(source: str) -> str:
    """Lower only module declarations. QuickJS evaluates the actual JavaScript."""
    data = source.encode()
    root = Parser(LANGUAGE).parse(data).root_node
    pieces, exports = [], []
    start = 0
    for i, node in enumerate(children(root)):
        if node.type not in ("import_statement", "export_statement"):
            continue
        pieces.append(data[start : node.start_byte].decode())
        start = node.end_byte
        path = node.child_by_field_name("source")
        module = f"__bloodImport{i}"
        if path:
            pieces.append(f"const {module} = require({text(path)});")
        if node.type == "import_statement":
            clause = next((c for c in children(node) if c.type == "import_clause"), None)
            for entry in children(clause) if clause else ():
                if entry.type == "identifier":
                    pieces.append(f"const {text(entry)} = {module}.default ?? {module};")
                elif entry.type == "namespace_import":
                    pieces.append(f"const {text(children(entry)[0])} = {module};")
                elif entry.type == "named_imports":
                    for spec in children(entry):
                        name = field(spec, "name")
                        local = spec.child_by_field_name("alias") or name
                        pieces.append(f"const {text(local)} = {module}.{text(name)};")
                else:
                    raise PluginError("unsupported event module import")
        elif any(child.type == "default" for child in node.children):
            item = node.child_by_field_name("value") or field(node, "declaration")
            if item.type in ("function_declaration", "class_declaration"):
                pieces.append(text(item))
                exports.append("exports.default = " + text(field(item, "name")) + ";")
            else:
                pieces.append("exports.default = (" + text(item) + ");")
        elif decl := node.child_by_field_name("declaration"):
            pieces.append(text(decl) + ";")
            names = [decl]
            if decl.type in ("lexical_declaration", "variable_declaration"):
                names = children(decl)
            for entry in names:
                name = field(entry, "name")
                if name.type != "identifier":
                    raise PluginError("expected a named event module export")
                exports.append(f"exports.{text(name)} = {text(name)};")
        else:
            clause = next((c for c in children(node) if c.type == "export_clause"), None)
            if clause is None:
                if not path:
                    raise PluginError("invalid event module export")
                exports.append(f"Object.assign(exports, {module});")
                continue
            for spec in children(clause):
                name = field(spec, "name")
                local = spec.child_by_field_name("alias") or name
                prefix = module + "." if path else ""
                exports.append(f"exports.{text(local)} = {prefix}{text(name)};")
    if not pieces:
        return source
    return "".join(pieces) + data[start:].decode() + "\n;" + "\n".join(exports)


def bundle(folder):
    """Snapshot small local dependencies once. No filesystem is exposed to JS."""
    files = {}
    total = 0
    for path in sorted(folder.rglob("*")):
        rel = path.relative_to(folder)
        if any(part.startswith(".") or part == "node_modules" for part in rel.parts):
            continue
        if not path.is_file():
            continue
        if not path.resolve().is_relative_to(folder.resolve()):
            raise PluginError(f"file outside the events directory: {rel}")
        size = path.stat().st_size
        js = path.suffix in (".js", ".cjs", ".mjs")
        if js and size > 256 * 1024:
            raise PluginError(f"event module exceeds 256 KiB: {rel}")
        total += size
        if len(files) >= 512 or total > 2 * 1024 * 1024:
            raise PluginError("event directory exceeds 512 files or 2 MiB")
        raw = path.read_bytes()
        item = {"bytes": base64.b64encode(raw).decode("ascii")}
        try:
            source = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            if js:
                raise PluginError(f"invalid UTF-8 event module: {rel}") from None
        else:
            item["text"] = source
            if js:
                converted = transform(source)
                if converted != source:
                    item["module"] = converted
        files[rel.as_posix()] = item
    return files
