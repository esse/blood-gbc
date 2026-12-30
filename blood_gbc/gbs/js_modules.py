"""Bundle CommonJS and ES event modules from the event's own directory."""

from __future__ import annotations

import base64
import json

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


def module_name(node):
    return string(node) if node.type == "string" else text(node)


def imports(root):
    """Local name -> (module, exported name). None denotes the whole namespace."""
    names = {}
    for node in children(root):
        if node.type != "import_statement":
            continue
        path = string(field(node, "source"))
        clause = next((child for child in children(node) if child.type == "import_clause"), None)
        for item in children(clause) if clause else ():
            if item.type == "identifier":
                specs = [(text(item), "default")]
            elif item.type == "namespace_import":
                specs = [(text(children(item)[0]), None)]
            elif item.type == "named_imports":
                specs = []
                for spec in children(item):
                    name = field(spec, "name")
                    local = spec.child_by_field_name("alias") or name
                    specs.append((text(local), module_name(name)))
            else:
                raise PluginError("unsupported event module import")
            for local, key in specs:
                if local in names:
                    raise PluginError(f"duplicate JavaScript import {local}")
                names[local] = (path, key)
    return names


def called_directly(node):
    parent = node.parent
    while parent.type == "parenthesized_expression":
        node, parent = parent, parent.parent
    return parent.type == "call_expression" and parent.child_by_field_name("function") == node


def operators(parser, data, root, names):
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
        elif names and node.type == "identifier" and text(node) in names and called_directly(node):
            # Drop the receiver of the loader's accessor environment. A bare
            # call to an imported function has undefined `this` in ES modules.
            replacement = b"(0," + node.text + b")"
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


def declared_names(node):
    if node.type in ("lexical_declaration", "variable_declaration"):
        for entry in children(node):
            yield from bindings(field(entry, "name"))
    elif node.type in (
        "function_declaration",
        "generator_function_declaration",
        "class_declaration",
    ):
        yield text(field(node, "name"))


def transform(source: str) -> dict:
    """Lower module syntax only. QuickJS evaluates the actual JavaScript."""
    data = source.encode()
    parser = Parser(LANGUAGE)
    root = parser.parse(data).root_node
    names = imports(root)
    data, root, asynchronous = operators(parser, data, root, names)
    pieces, exports, dependencies, stars = [], [], [], []
    start = 0
    for node in children(root):
        if names:
            declaration = node.child_by_field_name("declaration") or node
            for name in declared_names(declaration):
                if name in names:
                    raise PluginError(f"redeclaration of JavaScript import {name}")
        if node.type not in ("import_statement", "export_statement"):
            continue
        pieces.append(data[start : node.start_byte].decode())
        start = node.end_byte
        path = node.child_by_field_name("source")
        module = f"require.dependency({len(dependencies)})"
        if path:
            dependencies.append(string(path))
        if node.type == "import_statement":
            continue
        if any(child.type == "default" for child in node.children):
            item = node.child_by_field_name("value") or field(node, "declaration")
            if item.type in (
                "function_declaration",
                "generator_function_declaration",
                "class_declaration",
            ):
                pieces.append(text(item))
                exports.append(f'require.export("default", () => {text(field(item, "name"))});')
            else:
                pieces.append("exports.default = (" + text(item) + ");")
        elif decl := node.child_by_field_name("declaration"):
            pieces.append(text(decl) + ";")
            for name in declared_names(decl):
                exports.append(f'require.export("{name}", () => {name});')
        else:
            clause = next((c for c in children(node) if c.type == "export_clause"), None)
            if clause is None:
                if not path:
                    raise PluginError("invalid event module export")
                namespace = next((c for c in children(node) if c.type == "namespace_export"), None)
                if namespace:
                    key = json.dumps(module_name(children(namespace)[0]))
                    exports.append(f"require.export({key}, () => {module});")
                else:
                    stars.append(module)
                continue
            for spec in children(clause):
                name = field(spec, "name")
                local = spec.child_by_field_name("alias") or name
                key = json.dumps(module_name(local))
                if path:
                    source_key = json.dumps(module_name(name))
                    exports.append(f"require.reexport({key}, {module}, {source_key});")
                else:
                    exports.append(f"require.export({key}, () => {text(name)});")
    result = {}
    if pieces or asynchronous:
        result["esm"] = True
        if asynchronous:
            result["async"] = True
        if dependencies:
            result["dependencies"] = dependencies
        if names:
            # Share the dependency table with re-exports. A long specifier
            # should occur only once in the worker message for a grouped import.
            ids = {path: i for i, path in enumerate(dependencies)}
            result["bindings"] = {local: (ids[path], key) for local, (path, key) in names.items()}
        if stars:
            exports.append(f"require.exportAll({', '.join(stars)});")
        pieces.append(data[start:].decode())
        result["module"] = "\n".join(["".join(pieces), ";", *exports])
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
