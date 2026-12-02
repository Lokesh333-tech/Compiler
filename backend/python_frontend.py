"""Python compiler front-end, AST/IR lowering, optimization, and disassembly for OptiForge-OS."""

import ast
import copy
import dis
import io
import tokenize as py_tokenize
from typing import Any, Dict, List, Optional, Set, Tuple

from ast_generator import ast_stats, make_node
from ir_generator import generate_ir


def _py_tokens(source: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    tokens: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []
    tid = 1
    try:
        reader = io.StringIO(source).readline
        for tok in py_tokenize.generate_tokens(reader):
            tname = py_tokenize.tok_name.get(tok.type, "TOKEN")
            if tname in ("ENCODING", "ENDMARKER", "NL"):
                continue
            if not tok.string and tname not in ("NEWLINE", "INDENT", "DEDENT"):
                continue
            val = tok.string if tok.string else f"<{tname}>"
            tokens.append({
                "id": tid,
                "type": tname,
                "value": val,
                "line": tok.start[0],
                "column": tok.start[1] + 1,
            })
            tid += 1
    except py_tokenize.TokenError as exc:
        msg = exc.args[0] if exc.args else str(exc)
        pos = exc.args[1] if len(exc.args) > 1 and isinstance(exc.args[1], tuple) else (1, 0)
        errors.append({
            "stage": "lexer",
            "message": msg,
            "line": pos[0],
            "column": pos[1] + 1,
            "severity": "error",
        })
    return tokens, errors


def _convert_expr(expr: Optional[ast.expr]) -> Dict[str, Any]:
    if expr is None:
        return make_node("Literal", 0, value=0, literalType="int")
    line = getattr(expr, "lineno", 0)
    if isinstance(expr, ast.Constant):
        v = expr.value
        if isinstance(v, bool):
            return make_node("Literal", line, value=1 if v else 0, literalType="bool")
        if isinstance(v, int):
            return make_node("Literal", line, value=v, literalType="int")
        if isinstance(v, float):
            return make_node("Literal", line, value=v, literalType="float")
        if isinstance(v, str):
            return make_node("Literal", line, value=repr(v), literalType="string")
        return make_node("Literal", line, value=str(v), literalType="string")
    if isinstance(expr, ast.Name):
        return make_node("Identifier", line, name=expr.id)
    if isinstance(expr, ast.BinOp):
        op_map = {
            ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/",
            ast.FloorDiv: "//", ast.Mod: "%", ast.BitAnd: "&",
            ast.BitOr: "|", ast.BitXor: "^", ast.LShift: "<<", ast.RShift: ">>",
            ast.Pow: "**",
        }
        return make_node(
            "BinaryExpr", line,
            operator=op_map.get(type(expr.op), "+"),
            left=_convert_expr(expr.left),
            right=_convert_expr(expr.right),
        )
    if isinstance(expr, ast.Compare) and expr.ops and expr.comparators:
        cmp_map = {
            ast.Eq: "==", ast.NotEq: "!=", ast.Lt: "<",
            ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">=",
        }
        return make_node(
            "BinaryExpr", line,
            operator=cmp_map.get(type(expr.ops[0]), "=="),
            left=_convert_expr(expr.left),
            right=_convert_expr(expr.comparators[0]),
        )
    if isinstance(expr, ast.BoolOp) and expr.values:
        op = "&&" if isinstance(expr.op, ast.And) else "||"
        node = _convert_expr(expr.values[0])
        for v in expr.values[1:]:
            node = make_node("BinaryExpr", line, operator=op, left=node, right=_convert_expr(v))
        return node
    if isinstance(expr, ast.UnaryOp):
        u_map = {ast.USub: "-", ast.UAdd: "+", ast.Not: "!", ast.Invert: "~"}
        return make_node("UnaryExpr", line, operator=u_map.get(type(expr.op), "-"), operand=_convert_expr(expr.operand), prefix=True)
    if isinstance(expr, ast.IfExp):
        return make_node("TernaryExpr", line, condition=_convert_expr(expr.test), thenExpr=_convert_expr(expr.body), elseExpr=_convert_expr(expr.orelse))
    if isinstance(expr, ast.Call):
        callee = expr.func.id if isinstance(expr.func, ast.Name) else ast.unparse(expr.func)
        return make_node("CallExpr", line, callee=callee, arguments=[_convert_expr(a) for a in expr.args])
    if isinstance(expr, ast.Subscript):
        return make_node("ArrayAccess", line, name=expr.value.id if isinstance(expr.value, ast.Name) else "arr", target=_convert_expr(expr.value), index=_convert_expr(expr.slice))
    if isinstance(expr, ast.Attribute):
        return make_node("MemberAccess", line, object=_convert_expr(expr.value), operator=".", member=expr.attr)
    if isinstance(expr, ast.List):
        return make_node("ArrayInit", line, elements=[_convert_expr(e) for e in expr.elts])
    return make_node("Literal", line, value=0, literalType="int")


def _convert_stmt_list(stmts: List[ast.stmt]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for s in stmts:
        line = getattr(s, "lineno", 0)
        if isinstance(s, ast.FunctionDef):
            params = [
                make_node("Param", line, varType="auto", name=a.arg, arraySuffix="")
                for a in s.args.args
            ]
            out.append(make_node(
                "FunctionDecl", line,
                returnType="auto",
                name=s.name,
                params=params,
                body=make_node("Block", line, statements=_convert_stmt_list(s.body)),
            ))
        elif isinstance(s, ast.Assign) and s.targets and isinstance(s.targets[0], ast.Name):
            out.append(make_node(
                "VarDecl", line,
                varType="auto",
                name=s.targets[0].id,
                arraySize=None,
                init=_convert_expr(s.value),
            ))
        elif isinstance(s, ast.AugAssign):
            op_map = {ast.Add: "+=", ast.Sub: "-=", ast.Mult: "*=", ast.Div: "/=", ast.Mod: "%="}
            out.append(make_node(
                "AssignStmt", line,
                operator=op_map.get(type(s.op), "="),
                target=_convert_expr(s.target),
                value=_convert_expr(s.value),
            ))
        elif isinstance(s, ast.Return):
            out.append(make_node("ReturnStmt", line, value=_convert_expr(s.value) if s.value else None))
        elif isinstance(s, ast.If):
            out.append(make_node(
                "IfStmt", line,
                condition=_convert_expr(s.test),
                thenBranch=make_node("Block", line, statements=_convert_stmt_list(s.body)),
                elseBranch=make_node("Block", line, statements=_convert_stmt_list(s.orelse)) if s.orelse else None,
            ))
        elif isinstance(s, ast.While):
            out.append(make_node(
                "WhileStmt", line,
                condition=_convert_expr(s.test),
                body=make_node("Block", line, statements=_convert_stmt_list(s.body)),
            ))
        elif isinstance(s, ast.For):
            var_name = s.target.id if isinstance(s.target, ast.Name) else "i"
            init_decl = make_node("VarDecl", line, varType="int", name=var_name, arraySize=None, init=make_node("Literal", line, value=0, literalType="int"))
            cond = None
            if isinstance(s.iter, ast.Call) and isinstance(s.iter.func, ast.Name) and s.iter.func.id == "range" and s.iter.args:
                bound = s.iter.args[-1] if len(s.iter.args) >= 2 else s.iter.args[0]
                if len(s.iter.args) >= 2:
                    init_decl["init"] = _convert_expr(s.iter.args[0])
                cond = make_node("BinaryExpr", line, operator="<", left=make_node("Identifier", line, name=var_name), right=_convert_expr(bound))
            upd = make_node("UnaryExpr", line, operator="++", operand=make_node("Identifier", line, name=var_name), prefix=False)
            out.append(make_node("ForStmt", line, init=init_decl, condition=cond, update=upd, body=make_node("Block", line, statements=_convert_stmt_list(s.body))))
        elif isinstance(s, ast.Expr):
            out.append(make_node("ExprStmt", line, expression=_convert_expr(s.value)))
        elif isinstance(s, ast.Break):
            out.append(make_node("BreakStmt", line))
        elif isinstance(s, ast.Continue):
            out.append(make_node("ContinueStmt", line))
    return out


def compile_python_pipeline(source_code: str) -> Dict[str, Any]:
    tokens, lex_errors = _py_tokens(source_code)
    if lex_errors:
        return {
            "success": False,
            "errors": lex_errors,
            "warnings": [],
            "tokens": tokens,
            "ast": None,
            "symbols": [],
            "ir": None,
            "output": f"Python lexical error: {lex_errors[0]['message']}",
        }

    try:
        py_ast = ast.parse(source_code)
    except SyntaxError as exc:
        return {
            "success": False,
            "errors": [{
                "stage": "parser",
                "message": exc.msg or "Python syntax error",
                "line": exc.lineno or 1,
                "column": exc.offset or 1,
                "severity": "error",
            }],
            "warnings": [],
            "tokens": tokens,
            "ast": None,
            "symbols": [],
            "ir": None,
            "output": f"SyntaxError on line {exc.lineno or 1}: {exc.msg}",
        }

    decls = _convert_stmt_list(py_ast.body)
    top_stmts = [d for d in decls if d.get("nodeType") != "FunctionDecl"]
    func_decls = [d for d in decls if d.get("nodeType") == "FunctionDecl"]
    if top_stmts:
        func_decls.append(make_node(
            "FunctionDecl", 1,
            returnType="void",
            name="__module__",
            params=[],
            body=make_node("Block", 1, statements=top_stmts),
        ))
    unified_ast = make_node("Program", 1, includes=[], defines=[], declarations=func_decls)
    stats = ast_stats(unified_ast)

    # Extract symbols using real Python AST scope walk
    symbols: List[Dict[str, Any]] = []
    seen_sym: Dict[Tuple[str, str], Dict[str, Any]] = {}
    warnings: List[Dict[str, Any]] = []

    def record_sym(name: str, kind: str, scope: str, line: int, is_write: bool) -> None:
        key = (scope, name)
        if key not in seen_sym:
            entry = {
                "name": name,
                "dataType": "function" if kind == "function" else "dynamic",
                "kind": kind,
                "scope": scope,
                "line": line,
                "initialized": is_write or kind in ("function", "parameter"),
                "reads": 0 if is_write else 1,
                "writes": 1 if is_write else 0,
            }
            seen_sym[key] = entry
            symbols.append(entry)
        else:
            if is_write:
                seen_sym[key]["writes"] += 1
                seen_sym[key]["initialized"] = True
            else:
                seen_sym[key]["reads"] += 1

    def walk_py(node: ast.AST, scope: str) -> None:
        if isinstance(node, ast.FunctionDef):
            record_sym(node.name, "function", scope, node.lineno, True)
            fn_scope = f"{scope}.{node.name}"
            for a in node.args.args:
                record_sym(a.arg, "parameter", fn_scope, node.lineno, True)
            for child in node.body:
                walk_py(child, fn_scope)
            return
        if isinstance(node, ast.Name):
            if node.id not in dir(__builtins__):
                is_w = isinstance(node.ctx, ast.Store)
                record_sym(node.id, "variable", scope, node.lineno, is_w)
            return
        for child in ast.iter_child_nodes(node):
            walk_py(child, scope)

    walk_py(py_ast, "module")
    for s in symbols:
        if s["kind"] == "variable" and s["reads"] == 0 and not s["name"].startswith("_"):
            warnings.append({
                "stage": "semantic",
                "message": f"Variable '{s['name']}' is assigned but never read",
                "line": s["line"],
                "column": 1,
                "severity": "warning",
            })

    ir_res = generate_ir(unified_ast)
    asm_text = generate_python_bytecode(source_code)
    diag = [
        f"Compilation succeeded (CPython AST): {len(tokens)} tokens, {stats['total_nodes']} AST nodes, {len(symbols)} symbol(s), {ir_res['instruction_count']} IR instruction(s).",
        *[f"[WARNING] Line {w['line']}: {w['message']}" for w in warnings],
    ]
    return {
        "success": True,
        "errors": [],
        "warnings": warnings,
        "tokens": tokens,
        "ast": unified_ast,
        "ast_stats": stats,
        "symbols": symbols,
        "ir": ir_res,
        "assembly": asm_text,
        "output": "\n".join(diag),
    }


def generate_python_bytecode(source_code: str) -> str:
    try:
        code_obj = compile(source_code, "<optiforge.py>", "exec")
        buf = io.StringIO()
        dis.dis(code_obj, file=buf)
        return buf.getvalue() or "; Empty Python module"
    except Exception as exc:
        return f"; Disassembly error: {exc}"


def optimize_python_program(
    source_code: str,
    selected_passes: Optional[List[str]] = None,
) -> Dict[str, Any]:
    from optimizer import PASS_CATALOG

    if selected_passes is None:
        selected_passes = list(PASS_CATALOG.keys())

    orig_comp = compile_python_pipeline(source_code)
    tree = ast.parse(source_code)

    fold_changes: List[Tuple[str, str]] = []
    prop_changes: List[Tuple[str, str]] = []
    dce_removed: List[str] = []
    cse_changes: List[Tuple[str, str]] = []
    licm_changes: List[Tuple[str, str]] = []

    class Folder(ast.NodeTransformer):
        def visit_BinOp(self, node: ast.BinOp) -> ast.AST:
            self.generic_visit(node)
            if isinstance(node.left, ast.Constant) and isinstance(node.right, ast.Constant):
                lv, rv = node.left.value, node.right.value
                if isinstance(lv, (int, float)) and isinstance(rv, (int, float)):
                    try:
                        val: Any = None
                        if isinstance(node.op, ast.Add): val = lv + rv
                        elif isinstance(node.op, ast.Sub): val = lv - rv
                        elif isinstance(node.op, ast.Mult): val = lv * rv
                        elif isinstance(node.op, ast.Div) and rv != 0: val = lv / rv
                        elif isinstance(node.op, ast.FloorDiv) and rv != 0: val = lv // rv
                        elif isinstance(node.op, ast.Mod) and rv != 0: val = lv % rv
                        elif isinstance(node.op, ast.Pow) and abs(rv) <= 16: val = lv ** rv
                        if val is not None:
                            before = ast.unparse(node)
                            fold_changes.append((before, repr(val)))
                            return ast.copy_location(ast.Constant(value=val), node)
                    except Exception:
                        pass
            return node

    if "constant_folding" in selected_passes:
        tree = Folder().visit(tree)
        ast.fix_missing_locations(tree)

    if "constant_propagation" in selected_passes:
        def prop_stmts(stmts: List[ast.stmt], env: Dict[str, Any]) -> None:
            class Subst(ast.NodeTransformer):
                def visit_Name(self, n: ast.Name) -> ast.AST:
                    if isinstance(n.ctx, ast.Load) and n.id in env:
                        prop_changes.append((n.id, repr(env[n.id])))
                        return ast.copy_location(ast.Constant(value=env[n.id]), n)
                    return n

            for s in stmts:
                if isinstance(s, ast.FunctionDef):
                    prop_stmts(s.body, {})
                elif isinstance(s, ast.Assign) and len(s.targets) == 1 and isinstance(s.targets[0], ast.Name):
                    s.value = Subst().visit(s.value)
                    if "constant_folding" in selected_passes:
                        s.value = Folder().visit(s.value)
                    name = s.targets[0].id
                    if isinstance(s.value, ast.Constant) and isinstance(s.value.value, (int, float, bool)):
                        env[name] = s.value.value
                    else:
                        env.pop(name, None)
                elif isinstance(s, ast.AugAssign) and isinstance(s.target, ast.Name):
                    s.value = Subst().visit(s.value)
                    env.pop(s.target.id, None)
                elif isinstance(s, ast.Return) and s.value is not None:
                    s.value = Subst().visit(s.value)
                    if "constant_folding" in selected_passes:
                        s.value = Folder().visit(s.value)
                elif isinstance(s, ast.Expr):
                    s.value = Subst().visit(s.value)
                elif isinstance(s, (ast.If, ast.For, ast.While)):
                    env.clear()
        prop_stmts(tree.body, {})
        ast.fix_missing_locations(tree)

    if "common_subexpression_elimination" in selected_passes:
        def cse_stmts(stmts: List[ast.stmt]) -> None:
            avail: Dict[str, Tuple[str, Set[str]]] = {}
            for s in stmts:
                if isinstance(s, ast.FunctionDef):
                    cse_stmts(s.body)
                elif isinstance(s, ast.Assign) and len(s.targets) == 1 and isinstance(s.targets[0], ast.Name):
                    tgt = s.targets[0].id
                    if isinstance(s.value, ast.BinOp):
                        key = ast.unparse(s.value)
                        deps = {n.id for n in ast.walk(s.value) if isinstance(n, ast.Name)}
                        if key in avail and avail[key][0] != tgt:
                            holder = avail[key][0]
                            cse_changes.append((key, holder))
                            s.value = ast.copy_location(ast.Name(id=holder, ctx=ast.Load()), s.value)
                        elif deps and tgt not in deps:
                            avail[key] = (tgt, deps)
                    for k in [k for k, (h, deps) in avail.items() if h == tgt or tgt in deps]:
                        avail.pop(k, None)
                elif isinstance(s, (ast.If, ast.For, ast.While)):
                    avail.clear()
        cse_stmts(tree.body)
        ast.fix_missing_locations(tree)

    if "loop_optimization" in selected_passes:
        licm_counter = 0
        def licm_block(stmts: List[ast.stmt]) -> List[ast.stmt]:
            nonlocal licm_counter
            new_stmts: List[ast.stmt] = []
            for s in stmts:
                if isinstance(s, ast.FunctionDef):
                    s.body = licm_block(s.body)
                elif isinstance(s, (ast.For, ast.While)):
                    s.body = licm_block(s.body)
                    mod_vars: Set[str] = set()
                    if isinstance(s, ast.For) and isinstance(s.target, ast.Name):
                        mod_vars.add(s.target.id)
                    for n in ast.walk(s):
                        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                            mod_vars.add(n.id)
                    hoisted: List[ast.stmt] = []
                    for bs in s.body:
                        if isinstance(bs, ast.Assign) and isinstance(bs.value, ast.BinOp):
                            deps = {n.id for n in ast.walk(bs.value) if isinstance(n, ast.Name)}
                            has_call = any(isinstance(n, ast.Call) for n in ast.walk(bs.value))
                            if deps and not (deps & mod_vars) and not has_call:
                                licm_counter += 1
                                tmp = f"_licm_{licm_counter}"
                                before = ast.unparse(bs.value)
                                hoisted.append(ast.Assign(targets=[ast.Name(id=tmp, ctx=ast.Store())], value=copy.deepcopy(bs.value)))
                                bs.value = ast.Name(id=tmp, ctx=ast.Load())
                                licm_changes.append((before, f"{tmp} = {before}"))
                    new_stmts.extend(hoisted)
                new_stmts.append(s)
            return new_stmts
        tree.body = licm_block(tree.body)
        ast.fix_missing_locations(tree)

    if "dead_code_elimination" in selected_passes:
        def dce_block(stmts: List[ast.stmt], is_fn: bool = False) -> List[ast.stmt]:
            cleaned: List[ast.stmt] = []
            returned = False
            for s in stmts:
                if returned:
                    dce_removed.append(ast.unparse(s))
                    continue
                if isinstance(s, ast.FunctionDef):
                    s.body = dce_block(s.body, True)
                elif isinstance(s, ast.If) and isinstance(s.test, ast.Constant):
                    if not s.test.value:
                        dce_removed.append(f"if {ast.unparse(s.test)}: ...")
                        cleaned.extend(dce_block(s.orelse, False))
                        continue
                    else:
                        if s.orelse:
                            dce_removed.append("Dead else branch eliminated")
                        cleaned.extend(dce_block(s.body, False))
                        continue
                elif isinstance(s, ast.While) and isinstance(s.test, ast.Constant) and not s.test.value:
                    dce_removed.append("while False: ...")
                    continue
                cleaned.append(s)
                if isinstance(s, ast.Return):
                    returned = True

            if is_fn:
                changed = True
                while changed:
                    changed = False
                    reads = {
                        n.id for st in cleaned for n in ast.walk(st)
                        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)
                    }
                    nxt: List[ast.stmt] = []
                    for st in cleaned:
                        if (
                            isinstance(st, ast.Assign)
                            and len(st.targets) == 1
                            and isinstance(st.targets[0], ast.Name)
                            and st.targets[0].id not in reads
                            and not any(isinstance(n, ast.Call) for n in ast.walk(st.value))
                        ):
                            dce_removed.append(ast.unparse(st))
                            changed = True
                            continue
                        nxt.append(st)
                    cleaned = nxt
            return cleaned
        tree.body = dce_block(tree.body, False)
        ast.fix_missing_locations(tree)

    optimized_code = ast.unparse(tree) + "\n"
    opt_comp = compile_python_pipeline(optimized_code)

    results_map = {
        "constant_folding": (fold_changes, f"Folded {len(fold_changes)} Python constant expression(s)."),
        "constant_propagation": (prop_changes, f"Propagated {len(prop_changes)} constant variable reference(s)."),
        "common_subexpression_elimination": (cse_changes, f"Reused {len(cse_changes)} common subexpression(s)."),
        "loop_optimization": (licm_changes, f"Hoisted {len(licm_changes)} loop-invariant computation(s)."),
        "dead_code_elimination": ([(x, "# removed") for x in dce_removed], f"Eliminated {len(dce_removed)} dead statement(s)."),
    }

    pass_results = []
    for pid, meta in PASS_CATALOG.items():
        enabled = pid in selected_passes
        chgs, expl = results_map[pid]
        applied = enabled and len(chgs) > 0
        pass_results.append({
            "id": pid,
            "name": meta["name"],
            "description": meta["description"],
            "estimated_benefit": meta["estimated_benefit"],
            "enabled": enabled,
            "applied": applied,
            "changes_count": len(chgs) if enabled else 0,
            "before_snippet": chgs[0][0] if applied else ("Pass disabled" if not enabled else "No matching pattern"),
            "after_snippet": chgs[0][1] if applied else ("Pass disabled" if not enabled else "No change"),
            "explanation": expl if applied else ("Pass disabled." if not enabled else "No matching transformation sites found."),
        })

    orig_ir = orig_comp["ir"]
    opt_ir = opt_comp["ir"]
    oc = orig_ir["instruction_count"] if orig_ir else 0
    nc = opt_ir["instruction_count"] if opt_ir else 0
    red = round(((oc - nc) / oc) * 100, 1) if oc > 0 else 0.0

    return {
        "original_code": source_code,
        "optimized_code": optimized_code,
        "optimized_ast": opt_comp["ast"],
        "original_ir": orig_ir,
        "optimized_ir": opt_ir,
        "pass_results": pass_results,
        "total_transformations": sum(p["changes_count"] for p in pass_results),
        "ir_instruction_delta": {"original": oc, "optimized": nc, "reduction_percent": red},
    }
