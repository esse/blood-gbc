"""Helpers shared by the GB Studio to Blood source generators."""


def indent(lines):
    return ["    " + line for line in lines]


def function(name, params, body, result="", public=False):
    signature = ("pub " if public else "") + f"fn {name}({params})"
    if result:
        signature += f" -> {result}"
    return "\n".join(
        ["@overflow(wrap)", signature + " needs { gbc.Console } {", *indent(body), "}"]
    )
