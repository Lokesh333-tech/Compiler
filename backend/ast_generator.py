"""AST node representations and structural helpers for OptiForge-OS."""

from typing import Any, Dict, List, Optional


def make_node(node_type: str, line: int = 0, **kwargs: Any) -> Dict[str, Any]:
    node: Dict[str, Any] = {
        "nodeType": node_type,
        "line": line,
    }
    for key, val in kwargs.items():
        node[key] = val
    return node


def ast_stats(ast: Dict[str, Any]) -> Dict[str, int]:
    """Compute structural counts across an AST tree for telemetry and analysis."""
    counts = {
        "total_nodes": 0,
        "functions": 0,
        "variables": 0,
        "loops": 0,
        "conditionals": 0,
        "binary_ops": 0,
        "calls": 0,
        "returns": 0,
    }

    def visit(node: Any) -> None:
        if isinstance(node, dict) and "nodeType" in node:
            counts["total_nodes"] += 1
            nt = node["nodeType"]
            if nt == "FunctionDecl":
                counts["functions"] += 1
            elif nt == "VarDecl":
                counts["variables"] += 1
            elif nt in ("ForStmt", "WhileStmt", "DoWhileStmt"):
                counts["loops"] += 1
            elif nt in ("IfStmt", "SwitchStmt"):
                counts["conditionals"] += 1
            elif nt == "BinaryExpr":
                counts["binary_ops"] += 1
            elif nt == "CallExpr":
                counts["calls"] += 1
            elif nt == "ReturnStmt":
                counts["returns"] += 1

            for v in node.values():
                if isinstance(v, (dict, list)):
                    visit(v)
        elif isinstance(node, list):
            for item in node:
                visit(item)

    visit(ast)
    return counts


def ast_to_c(node: Dict[str, Any], indent: int = 0) -> str:
    """Pretty-print an AST back to clean C source code."""
    pad = "    " * indent
    nt = node.get("nodeType")

    if nt == "Program":
        parts: List[str] = []
        for inc in node.get("includes", []):
            parts.append(inc)
        if node.get("includes"):
            parts.append("")
        for decl in node.get("declarations", []):
            rendered = ast_to_c(decl, 0)
            if rendered:
                parts.append(rendered)
                parts.append("")
        return "\n".join(parts).strip() + "\n"

    if nt == "FunctionProto":
        params = ", ".join(
            f"{p['varType']}{' ' + p['name'] if p.get('name') else ''}{p.get('arraySuffix', '')}"
            for p in node.get("params", [])
        )
        return f"{node['returnType']} {node['name']}({params});"

    if nt == "FunctionDecl":
        params = ", ".join(
            f"{p['varType']} {p['name']}{p.get('arraySuffix', '')}" for p in node.get("params", [])
        )
        body = ast_to_c(node["body"], indent)
        return f"{node['returnType']} {node['name']}({params}) {body}"

    if nt == "StructDecl":
        kw = node.get("kind", "struct")
        if node.get("fields") is not None:
            fields_str = "\n".join(ast_to_c(f, indent + 1) for f in node["fields"])
            name_part = f" {node['name']}" if node.get("name") else ""
            return f"{pad}{kw}{name_part} {{\n{fields_str}\n{pad}}};"
        return f"{pad}{kw} {node.get('name', '')};"

    if nt == "EnumDecl":
        name_part = f" {node['name']}" if node.get("name") else ""
        entries = []
        for c in node.get("constants", []):
            if c.get("value") is not None:
                entries.append(f"{c['name']} = {expr_to_c(c['value'])}")
            else:
                entries.append(c["name"])
        return f"{pad}enum{name_part} {{ {', '.join(entries)} }};"

    if nt == "TypedefDecl":
        return f"{pad}{node.get('raw', '')};"

    if nt == "Block":
        lines = ["{"]
        for stmt in node.get("statements", []):
            rendered = ast_to_c(stmt, indent + 1)
            if rendered:
                lines.append(rendered)
        lines.append(f"{pad}}}")
        return "\n".join(lines)

    if nt == "VarDecl":
        vtype = node["varType"]
        name = node["name"]
        arr = f"[{node['arraySize']}]" if node.get("arraySize") is not None else ""
        if node.get("init") is not None:
            return f"{pad}{vtype} {name}{arr} = {expr_to_c(node['init'])};"
        return f"{pad}{vtype} {name}{arr};"

    if nt == "AssignStmt":
        target = expr_to_c(node["target"])
        op = node.get("operator", "=")
        val = expr_to_c(node["value"])
        return f"{pad}{target} {op} {val};"

    if nt == "ReturnStmt":
        if node.get("value") is not None:
            return f"{pad}return {expr_to_c(node['value'])};"
        return f"{pad}return;"

    if nt == "IfStmt":
        cond = expr_to_c(node["condition"])
        then_b = ast_to_c(node["thenBranch"], indent)
        out = f"{pad}if ({cond}) {then_b}"
        if node.get("elseBranch") is not None:
            else_b = ast_to_c(node["elseBranch"], indent)
            out += f" else {else_b}"
        return out

    if nt == "WhileStmt":
        cond = expr_to_c(node["condition"])
        body = ast_to_c(node["body"], indent)
        return f"{pad}while ({cond}) {body}"

    if nt == "DoWhileStmt":
        cond = expr_to_c(node["condition"])
        body = ast_to_c(node["body"], indent)
        return f"{pad}do {body} while ({cond});"

    if nt == "ForStmt":
        init_s = ""
        init_node = node.get("init")
        if init_node:
            if init_node.get("nodeType") == "Block":
                stmts = init_node.get("statements", [])
                if stmts and all(s.get("nodeType") == "VarDecl" for s in stmts):
                    first_type = stmts[0]["varType"]
                    parts = []
                    for s in stmts:
                        arr = f"[{s['arraySize']}]" if s.get("arraySize") is not None else ""
                        if s.get("init") is not None:
                            parts.append(f"{s['name']}{arr} = {expr_to_c(s['init'])}")
                        else:
                            parts.append(f"{s['name']}{arr}")
                    init_s = f"{first_type} {', '.join(parts)}"
                else:
                    parts = [ast_to_c(s, 0).strip().rstrip(";") for s in stmts]
                    init_s = ", ".join(p for p in parts if p)
            else:
                init_rendered = ast_to_c(init_node, 0).strip()
                init_s = init_rendered[:-1] if init_rendered.endswith(";") else init_rendered
        cond_s = expr_to_c(node["condition"]) if node.get("condition") else ""
        upd_s = expr_to_c(node["update"]) if node.get("update") else ""
        body = ast_to_c(node["body"], indent)
        return f"{pad}for ({init_s}; {cond_s}; {upd_s}) {body}"

    if nt == "SwitchStmt":
        cond = expr_to_c(node["condition"])
        cases = "\n".join(ast_to_c(c, indent + 1) for c in node.get("cases", []))
        return f"{pad}switch ({cond}) {{\n{cases}\n{pad}}}"

    if nt == "CaseStmt":
        header = f"{pad}case {expr_to_c(node['value'])}:" if node.get("value") is not None else f"{pad}default:"
        stmts = "\n".join(ast_to_c(s, indent + 1) for s in node.get("statements", []))
        return f"{header}\n{stmts}" if stmts else header

    if nt == "ExprStmt":
        return f"{pad}{expr_to_c(node['expression'])};"

    if nt == "EmptyStmt":
        return f"{pad};"

    if nt == "BreakStmt":
        return f"{pad}break;"

    if nt == "ContinueStmt":
        return f"{pad}continue;"

    if nt == "GotoStmt":
        return f"{pad}goto {node['label']};"

    if nt == "LabelStmt":
        return f"{pad}{node['label']}:"

    return ""


def expr_to_c(node: Optional[Dict[str, Any]]) -> str:
    if node is None:
        return ""
    nt = node.get("nodeType")
    if nt == "Literal":
        return str(node["value"])
    if nt == "Identifier":
        return str(node["name"])
    if nt == "ArrayAccess":
        target = expr_to_c(node["target"]) if node.get("target") else str(node.get("name", ""))
        return f"{target}[{expr_to_c(node['index'])}]"
    if nt == "MemberAccess":
        return f"{expr_to_c(node['object'])}{node['operator']}{node['member']}"
    if nt == "BinaryExpr":
        left = expr_to_c(node["left"])
        right = expr_to_c(node["right"])
        op = node["operator"]
        if node["left"].get("nodeType") == "BinaryExpr":
            if _prec(node["left"].get("operator")) < _prec(op):
                left = f"({left})"
        if node["right"].get("nodeType") == "BinaryExpr":
            if _prec(node["right"].get("operator")) <= _prec(op):
                right = f"({right})"
        return f"{left} {op} {right}"
    if nt == "UnaryExpr":
        op = node["operator"]
        operand = expr_to_c(node["operand"])
        if node.get("prefix", True):
            return f"{op}{operand}"
        return f"{operand}{op}"
    if nt == "TernaryExpr":
        return f"{expr_to_c(node['condition'])} ? {expr_to_c(node['thenExpr'])} : {expr_to_c(node['elseExpr'])}"
    if nt == "CastExpr":
        return f"({node['targetType']}){expr_to_c(node['operand'])}"
    if nt == "SizeofExpr":
        if node.get("targetType"):
            return f"sizeof({node['targetType']})"
        return f"sizeof({expr_to_c(node.get('operand'))})"
    if nt == "CommaExpr":
        return ", ".join(expr_to_c(e) for e in node.get("expressions", []))
    if nt == "AssignExpr":
        return f"{expr_to_c(node['target'])} {node.get('operator', '=')} {expr_to_c(node['value'])}"
    if nt == "CallExpr":
        args = ", ".join(expr_to_c(a) for a in node.get("arguments", []))
        return f"{node['callee']}({args})"
    if nt == "ArrayInit":
        elems = ", ".join(expr_to_c(e) for e in node.get("elements", []))
        return f"{{{elems}}}"
    return ""


def _prec(op: Optional[str]) -> int:
    if op == "||":
        return 1
    if op == "&&":
        return 2
    if op == "|":
        return 3
    if op == "^":
        return 4
    if op == "&":
        return 5
    if op in ("==", "!="):
        return 6
    if op in ("<", "<=", ">", ">="):
        return 7
    if op in ("<<", ">>"):
        return 8
    if op in ("+", "-"):
        return 9
    if op in ("*", "/", "%"):
        return 10
    return 12
