"""Bundle CommonJS and ES event modules from the event's own directory."""

from __future__ import annotations

import base64

from tree_sitter import Parser

from .event_js import LANGUAGE, PluginError, children, field, string, text

FUNCTIONS = {
    "function_expression",
    "generator_function",
    "function_declaration",
    "generator_function_declaration",
    "arrow_function",
    "method_definition",
}


def operators(parser, data, root):
    """Route dynamic imports through the in-memory loader, including inside functions."""
    stack = [(root, True)]
    parts = []
    pos = 0
    asynchronous = False
    while stack:
        node, top = stack.pop()
        if node.type == "import" and node.parent.type == "call_expression":
            replacement = b"require.import"
        elif node.type == "meta_property" and node.children[0].type == "import":
            replacement = b"require.meta"
        elif node.type == "hash_bang_line":
            replacement = b""
        else:
            if top and (
                node.type == "await_expression"
                or node.type == "for_in_statement"
                and any(c.type == "await" for c in node.children)
            ):
                asynchronous = True
            nested_top = top and node.type not in FUNCTIONS
            stack.extend((child, nested_top) for child in reversed(node.named_children))
            continue
        parts.extend((data[pos : node.start_byte], replacement))
        pos = node.end_byte
    if parts:
        data = b"".join([*parts, data[pos:]])
        root = parser.parse(data).root_node
    return data, root, asynchronous


def bindings(pattern):
    """Yield the bound identifiers in an exported destructuring declaration."""
    stack = [pattern]
    while stack:
        node = stack.pop()
        if node.type in ("identifier", "shorthand_property_identifier_pattern"):
            yield text(node)
        elif node.type in ("object_pattern", "array_pattern", "rest_pattern"):
            stack.extend(reversed(children(node)))
        elif node.type == "pair_pattern":
            stack.append(field(node, "value"))
        elif node.type in ("assignment_pattern", "object_assignment_pattern"):
            stack.append(field(node, "left"))
        else:
            raise PluginError("expected a named event module export")


def transform(source: str) -> dict:
    """Lower module syntax only. QuickJS evaluates the actual JavaScript."""
    data = source.encode()
    parser = Parser(LANGUAGE)
    root = parser.parse(data).root_node
    data, root, asynchronous = operators(parser, data, root)
    pieces, imports, exports, dependencies = [], [], [], []
    start = 0
    for i, node in enumerate(children(root)):
        if node.type not in ("import_statement", "export_statement"):
            continue
        pieces.append(data[start : node.start_byte].decode())
        start = node.end_byte
        path = node.child_by_field_name("source")
        module = f"__bloodImport{i}"
        if path:
            dependencies.append(string(path))
            imports.append(f"const {module} = require.namespace({text(path)});")
        if node.type == "import_statement":
            clause = next((c for c in children(node) if c.type == "import_clause"), None)
            for entry in children(clause) if clause else ():
                if entry.type == "identifier":
                    imports.append(f"const {text(entry)} = {module}.default;")
                elif entry.type == "namespace_import":
                    imports.append(f"const {text(children(entry)[0])} = {module};")
                elif entry.type == "named_imports":
                    for spec in children(entry):
                        name = field(spec, "name")
                        local = spec.child_by_field_name("alias") or name
                        imports.append(f"const {text(local)} = {module}.{text(name)};")
                else:
                    raise PluginError("unsupported event module import")
        elif any(child.type == "default" for child in node.children):
            item = node.child_by_field_name("value") or field(node, "declaration")
            if item.type in (
                "function_declaration",
                "generator_function_declaration",
                "class_declaration",
            ):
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
                for name in bindings(field(entry, "name")):
                    exports.append(f'require.export("{name}", () => {name});')
        else:
            clause = next((c for c in children(node) if c.type == "export_clause"), None)
            if clause is None:
                if not path:
                    raise PluginError("invalid event module export")
                namespace = next((c for c in children(node) if c.type == "namespace_export"), None)
                if namespace:
                    exports.append(f"exports.{text(children(namespace)[0])} = {module};")
                else:
                    exports.append(f"require.exportAll({module});")
                continue
            for spec in children(clause):
                name = field(spec, "name")
                local = spec.child_by_field_name("alias") or name
                prefix = module + "." if path else ""
                exports.append(f'require.export("{text(local)}", () => {prefix}{text(name)});')
    result = {}
    if pieces or asynchronous:
        result["esm"] = True
        if asynchronous:
            result["async"] = True
        if dependencies:
            result["dependencies"] = dependencies
        pieces.append(data[start:].decode())
        result["module"] = "\n".join([*imports, "".join(pieces), ";", *exports])
    elif data != source.encode():
        result["module"] = data.decode()
    return result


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
                item.update(transform(source))
        files[rel.as_posix()] = item
    return files
