"""Semantic analyzer and Symbol Table builder for OptiForge-OS."""

from typing import Any, Dict, List, Optional

BUILTIN_FUNCTIONS = {
    "printf", "scanf", "fprintf", "fscanf", "sprintf", "snprintf", "sscanf",
    "vprintf", "vfprintf", "vsprintf", "vsnprintf",
    "puts", "gets", "fgets", "fputs", "putchar", "getchar", "fputc", "fgetc", "ungetc",
    "fopen", "freopen", "fclose", "fflush", "fread", "fwrite", "fseek", "ftell",
    "rewind", "feof", "ferror", "clearerr", "perror", "remove", "rename",
    "malloc", "calloc", "realloc", "free", "exit", "abort", "atexit", "system", "getenv",
    "strlen", "strcpy", "strncpy", "strcat", "strncat", "strcmp", "strncmp",
    "strchr", "strrchr", "strstr", "strtok", "strdup", "strerror", "strspn", "strcspn",
    "memcpy", "memmove", "memset", "memcmp", "memchr",
    "abs", "labs", "llabs", "fabs", "fabsf", "sqrt", "sqrtf", "cbrt", "pow", "powf",
    "sin", "cos", "tan", "asin", "acos", "atan", "atan2", "sinh", "cosh", "tanh",
    "log", "log2", "log10", "log1p", "exp", "exp2", "floor", "floorf", "ceil", "ceilf",
    "round", "roundf", "trunc", "fmod", "fmax", "fmin", "hypot", "isnan", "isinf",
    "atoi", "atof", "atol", "atoll", "strtol", "strtoul", "strtoll", "strtoull", "strtof", "strtod",
    "rand", "srand", "time", "difftime", "mktime", "clock",
    "qsort", "bsearch", "assert",
    "isdigit", "isalpha", "isalnum", "isspace", "islower", "isupper", "isprint", "ispunct", "isxdigit", "iscntrl",
    "tolower", "toupper",
}

BUILTIN_CONSTANTS = {
    "NULL", "nullptr", "EOF", "true", "false", "stdin", "stdout", "stderr", "errno",
    "INT_MAX", "INT_MIN", "UINT_MAX", "LONG_MAX", "LONG_MIN", "ULONG_MAX", "LLONG_MAX", "LLONG_MIN", "ULLONG_MAX",
    "INT8_MAX", "INT8_MIN", "INT16_MAX", "INT16_MIN", "INT32_MAX", "INT32_MIN", "INT64_MAX", "INT64_MIN",
    "UINT8_MAX", "UINT16_MAX", "UINT32_MAX", "UINT64_MAX", "CHAR_BIT", "SHRT_MAX", "SHRT_MIN",
    "FLT_MAX", "FLT_MIN", "DBL_MAX", "DBL_MIN", "M_PI", "M_E", "M_SQRT2",
    "EXIT_SUCCESS", "EXIT_FAILURE", "SIZE_MAX", "RAND_MAX", "CLOCKS_PER_SEC",
    "SEEK_SET", "SEEK_CUR", "SEEK_END", "BUFSIZ",
}


def analyze_semantics(ast: Dict[str, Any]) -> Dict[str, Any]:
    symbols: List[Dict[str, Any]] = []
    diagnostics: List[Dict[str, Any]] = []
    scope_stack: List[Dict[str, Dict[str, Any]]] = [{}]
    scope_names: List[str] = ["global"]
    define_set = set(ast.get("defines", []))

    def current_scope_name() -> str:
        return ".".join(scope_names)

    def lookup(name: str) -> Optional[Dict[str, Any]]:
        for scope in reversed(scope_stack):
            if name in scope:
                return scope[name]
        return None

    def declare(name: str, sym_type: str, kind: str, line: int, initialized: bool = False) -> Dict[str, Any]:
        top = scope_stack[-1]
        if name in top and top[name]["kind"] != "prototype":
            diagnostics.append({
                "stage": "semantic",
                "message": f"Redeclaration of '{name}' in scope '{current_scope_name()}'",
                "line": line,
                "column": 1,
                "severity": "error"
            })
        entry = {
            "name": name,
            "dataType": sym_type,
            "kind": kind,
            "scope": current_scope_name(),
            "line": line,
            "initialized": initialized,
            "reads": 0,
            "writes": 1 if initialized else 0,
        }
        top[name] = entry
        symbols.append(entry)
        return entry

    def eval_const(node: Optional[Dict[str, Any]]) -> Optional[Any]:
        if not node:
            return None
        nt = node.get("nodeType")
        if nt == "Literal" and node.get("literalType") in ("int", "float"):
            return node["value"]
        if nt == "BinaryExpr":
            l = eval_const(node.get("left"))
            r = eval_const(node.get("right"))
            if l is None or r is None:
                return None
            op = node["operator"]
            if op == "+":
                return l + r
            if op == "-":
                return l - r
            if op == "*":
                return l * r
            if op == "/":
                return l / r if r != 0 else None
        return None

    def visit_expr(node: Optional[Dict[str, Any]], is_write_target: bool = False) -> None:
        if not node:
            return
        nt = node.get("nodeType")

        if nt == "Identifier":
            name = node["name"]
            if name in BUILTIN_CONSTANTS or name in define_set:
                return
            sym = lookup(name)
            if not sym:
                diagnostics.append({
                    "stage": "semantic",
                    "message": f"Undeclared identifier '{name}'",
                    "line": node.get("line", 0),
                    "column": 1,
                    "severity": "error"
                })
            else:
                if is_write_target:
                    sym["writes"] += 1
                    sym["initialized"] = True
                else:
                    sym["reads"] += 1

        elif nt == "ArrayAccess":
            if node.get("name"):
                sym = lookup(node["name"])
                if not sym:
                    diagnostics.append({
                        "stage": "semantic",
                        "message": f"Undeclared array '{node['name']}'",
                        "line": node.get("line", 0),
                        "column": 1,
                        "severity": "error"
                    })
                else:
                    if is_write_target:
                        sym["writes"] += 1
                    else:
                        sym["reads"] += 1
            elif node.get("target"):
                visit_expr(node["target"], is_write_target)
            visit_expr(node.get("index"), False)

        elif nt == "MemberAccess":
            visit_expr(node.get("object"), is_write_target)

        elif nt == "BinaryExpr":
            visit_expr(node.get("left"), False)
            visit_expr(node.get("right"), False)
            if node.get("operator") in ("/", "%"):
                r_val = eval_const(node.get("right"))
                if r_val == 0:
                    diagnostics.append({
                        "stage": "semantic",
                        "message": "Division or modulo by constant zero detected",
                        "line": node.get("line", 0),
                        "column": 1,
                        "severity": "error"
                    })

        elif nt == "UnaryExpr":
            op = node.get("operator")
            if op == "&":
                visit_expr(node.get("operand"), True)
                visit_expr(node.get("operand"), False)
            else:
                is_mut = op in ("++", "--")
                visit_expr(node.get("operand"), is_mut)

        elif nt == "TernaryExpr":
            visit_expr(node.get("condition"), False)
            visit_expr(node.get("thenExpr"), False)
            visit_expr(node.get("elseExpr"), False)

        elif nt == "CastExpr":
            visit_expr(node.get("operand"), False)

        elif nt == "SizeofExpr":
            if node.get("operand"):
                visit_expr(node.get("operand"), False)

        elif nt == "CommaExpr":
            for e in node.get("expressions", []):
                visit_expr(e, False)

        elif nt == "AssignExpr":
            visit_expr(node.get("value"), False)
            visit_expr(node.get("target"), True)

        elif nt == "CallExpr":
            callee = node["callee"]
            sym = lookup(callee)
            if sym:
                sym["reads"] += 1
            elif callee not in BUILTIN_FUNCTIONS and callee not in define_set:
                diagnostics.append({
                    "stage": "semantic",
                    "message": f"Call to implicitly declared function '{callee}'",
                    "line": node.get("line", 0),
                    "column": 1,
                    "severity": "warning"
                })
            for arg in node.get("arguments", []):
                visit_expr(arg, False)

        elif nt == "ArrayInit":
            for el in node.get("elements", []):
                visit_expr(el, False)

    def visit_stmt(node: Dict[str, Any]) -> None:
        nt = node.get("nodeType")
        if nt == "Block":
            scope_stack.append({})
            scope_names.append(f"block@{node.get('line', 0)}")
            returned = False
            for stmt in node.get("statements", []):
                if returned:
                    diagnostics.append({
                        "stage": "semantic",
                        "message": "Unreachable statement detected after return",
                        "line": stmt.get("line", 0),
                        "column": 1,
                        "severity": "warning"
                    })
                visit_stmt(stmt)
                if stmt.get("nodeType") == "ReturnStmt":
                    returned = True
            scope_stack.pop()
            scope_names.pop()

        elif nt == "VarDecl":
            if node.get("init") is not None:
                visit_expr(node["init"], False)
            declare(
                node["name"],
                node["varType"],
                "variable",
                node.get("line", 0),
                initialized=node.get("init") is not None or node.get("arraySize") is not None
            )

        elif nt == "AssignStmt":
            visit_expr(node.get("value"), False)
            visit_expr(node.get("target"), True)

        elif nt == "ReturnStmt":
            if node.get("value") is not None:
                visit_expr(node["value"], False)

        elif nt == "IfStmt":
            visit_expr(node.get("condition"), False)
            cond_val = eval_const(node.get("condition"))
            if cond_val == 0:
                diagnostics.append({
                    "stage": "semantic",
                    "message": "Constant false condition in 'if' statement (dead branch candidate)",
                    "line": node.get("line", 0),
                    "column": 1,
                    "severity": "warning"
                })
            visit_stmt(node["thenBranch"])
            if node.get("elseBranch"):
                visit_stmt(node["elseBranch"])

        elif nt in ("WhileStmt", "DoWhileStmt"):
            visit_expr(node.get("condition"), False)
            visit_stmt(node["body"])

        elif nt == "ForStmt":
            scope_stack.append({})
            scope_names.append(f"for@{node.get('line', 0)}")
            if node.get("init"):
                init_node = node["init"]
                if init_node.get("nodeType") == "Block":
                    for s in init_node.get("statements", []):
                        visit_stmt(s)
                else:
                    visit_stmt(init_node)
            if node.get("condition"):
                visit_expr(node["condition"], False)
            if node.get("update"):
                visit_expr(node["update"], False)
            visit_stmt(node["body"])
            scope_stack.pop()
            scope_names.pop()

        elif nt == "SwitchStmt":
            visit_expr(node.get("condition"), False)
            for c in node.get("cases", []):
                if c.get("value") is not None:
                    visit_expr(c["value"], False)
                for s in c.get("statements", []):
                    visit_stmt(s)

        elif nt == "EnumDecl":
            for c in node.get("constants", []):
                if c.get("value") is not None:
                    visit_expr(c["value"], False)
                declare(c["name"], "int", "enum", c.get("line", node.get("line", 0)), True)

        elif nt == "ExprStmt":
            visit_expr(node.get("expression"), False)

    # First register top-level functions, prototypes, and enum constants
    for decl in ast.get("declarations", []):
        if decl["nodeType"] == "FunctionProto":
            if not lookup(decl["name"]):
                declare(decl["name"], decl["returnType"], "prototype", decl.get("line", 0), True)
        elif decl["nodeType"] == "FunctionDecl":
            declare(decl["name"], decl["returnType"], "function", decl.get("line", 0), True)
        elif decl["nodeType"] == "EnumDecl":
            visit_stmt(decl)
        elif decl["nodeType"] == "TypedefDecl":
            for ec in decl.get("enumConstants", []):
                declare(ec, "int", "enum", decl.get("line", 0), True)

    for decl in ast.get("declarations", []):
        if decl["nodeType"] == "FunctionDecl":
            scope_stack.append({})
            scope_names.append(decl["name"])
            for p in decl.get("params", []):
                if p.get("name"):
                    declare(p["name"], p["varType"], "parameter", p.get("line", 0), True)
            body = decl.get("body", {})
            returned = False
            for stmt in body.get("statements", []):
                if returned:
                    diagnostics.append({
                        "stage": "semantic",
                        "message": "Unreachable statement detected after return",
                        "line": stmt.get("line", 0),
                        "column": 1,
                        "severity": "warning"
                    })
                visit_stmt(stmt)
                if stmt.get("nodeType") == "ReturnStmt":
                    returned = True
            scope_stack.pop()
            scope_names.pop()
        elif decl["nodeType"] == "VarDecl":
            visit_stmt(decl)

    for sym in symbols:
        if sym["kind"] == "variable" and sym["reads"] == 0:
            diagnostics.append({
                "stage": "semantic",
                "message": f"Variable '{sym['name']}' is assigned or declared but never read (dead code candidate)",
                "line": sym["line"],
                "column": 1,
                "severity": "warning"
            })

    errors = [d for d in diagnostics if d["severity"] == "error"]
    warnings = [d for d in diagnostics if d["severity"] == "warning"]

    return {
        "symbols": symbols,
        "errors": errors,
        "warnings": warnings,
        "diagnostics": diagnostics,
    }
