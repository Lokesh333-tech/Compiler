"""Recursive-descent parser for C source code in OptiForge-OS."""

import re
from typing import Any, Dict, List, Optional
from ast_generator import make_node, ast_stats, expr_to_c
from lexer import tokenize

TYPE_KEYWORDS = {
    "int", "float", "double", "char", "void", "long", "short",
    "unsigned", "signed", "bool", "_Bool", "size_t",
}
QUALIFIERS = {"const", "static", "volatile", "inline", "extern", "register"}


class ParseError(Exception):
    def __init__(self, message: str, line: int, column: int):
        super().__init__(message)
        self.message = message
        self.line = line
        self.column = column


class Parser:
    def __init__(self, raw_tokens: List[Dict[str, Any]]):
        self.includes: List[str] = []
        self.defines: List[str] = []
        self._macros: Dict[str, List[Dict[str, Any]]] = {}
        filtered: List[Dict[str, Any]] = []
        for t in raw_tokens:
            if t["type"] == "COMMENT":
                continue
            if t["type"] == "PREPROCESSOR":
                val = t["value"]
                self.includes.append(val)
                m = re.match(r"^#\s*define\s+([A-Za-z_][A-Za-z0-9_]*)(.*)$", val)
                if m:
                    name = m.group(1)
                    rest = m.group(2)
                    self.defines.append(name)
                    # Object-like macro if NOT immediately followed by '(' with no whitespace
                    if rest and not rest.startswith("("):
                        body = rest.strip()
                        if body:
                            sub = tokenize(body, "c")
                            if not sub["errors"]:
                                body_toks = [
                                    st for st in sub["tokens"]
                                    if st["type"] not in ("COMMENT", "PREPROCESSOR")
                                ]
                                if body_toks:
                                    self._macros[name] = body_toks
                continue
            filtered.append(t)

        # Expand simple object-like macros with cycle guard
        self.tokens: List[Dict[str, Any]] = self._expand_macros(filtered)
        self.pos = 0
        self.errors: List[Dict[str, Any]] = []
        self.custom_types: set = set()

    def _expand_macros(self, tokens: List[Dict[str, Any]], depth: int = 0, active: Optional[set] = None) -> List[Dict[str, Any]]:
        if not self._macros or depth > 8:
            return tokens
        seen = active or set()
        out: List[Dict[str, Any]] = []
        for t in tokens:
            if t["type"] == "IDENTIFIER" and t["value"] in self._macros and t["value"] not in seen:
                sub_toks = [
                    {**st, "line": t["line"], "column": t["column"]}
                    for st in self._macros[t["value"]]
                ]
                out.extend(self._expand_macros(sub_toks, depth + 1, seen | {t["value"]}))
            else:
                out.append(t)
        return out

    def current(self) -> Optional[Dict[str, Any]]:
        if self.pos < len(self.tokens):
            return self.tokens[self.pos]
        return None

    def peek(self, offset: int = 1) -> Optional[Dict[str, Any]]:
        idx = self.pos + offset
        if idx < len(self.tokens):
            return self.tokens[idx]
        return None

    def advance(self) -> Dict[str, Any]:
        tok = self.tokens[self.pos]
        self.pos += 1
        return tok

    def match_val(self, val: str) -> bool:
        tok = self.current()
        if tok and tok["value"] == val:
            self.pos += 1
            return True
        return False

    def expect_val(self, val: str, msg: Optional[str] = None) -> Dict[str, Any]:
        tok = self.current()
        if not tok:
            last_line = self.tokens[-1]["line"] if self.tokens else 1
            last_col = self.tokens[-1]["column"] if self.tokens else 1
            raise ParseError(msg or f"Expected '{val}' before end of file", last_line, last_col)
        if tok["value"] != val:
            raise ParseError(msg or f"Expected '{val}', got '{tok['value']}'", tok["line"], tok["column"])
        self.pos += 1
        return tok

    def expect_type(self, ttype: str, msg: Optional[str] = None) -> Dict[str, Any]:
        tok = self.current()
        if not tok:
            last_line = self.tokens[-1]["line"] if self.tokens else 1
            last_col = self.tokens[-1]["column"] if self.tokens else 1
            raise ParseError(msg or f"Expected {ttype} before end of file", last_line, last_col)
        if tok["type"] != ttype:
            raise ParseError(msg or f"Expected {ttype}, got '{tok['value']}'", tok["line"], tok["column"])
        self.pos += 1
        return tok

    def is_type_start(self, tok: Optional[Dict[str, Any]]) -> bool:
        if not tok:
            return False
        if tok["type"] == "KEYWORD" and (
            tok["value"] in TYPE_KEYWORDS or tok["value"] in QUALIFIERS or tok["value"] in ("struct", "union", "enum")
        ):
            return True
        if tok["type"] == "IDENTIFIER" and tok["value"] in self.custom_types:
            return True
        return False

    def parse_type_specifier(self) -> str:
        parts: List[str] = []
        while self.current():
            tok = self.current()
            if tok["type"] == "KEYWORD" and (tok["value"] in TYPE_KEYWORDS or tok["value"] in QUALIFIERS):
                parts.append(self.advance()["value"])
            elif tok["type"] == "KEYWORD" and tok["value"] in ("struct", "union", "enum"):
                parts.append(self.advance()["value"])
                if self.current() and self.current()["type"] == "IDENTIFIER":
                    parts.append(self.advance()["value"])
            elif tok["type"] == "IDENTIFIER" and tok["value"] in self.custom_types and not parts:
                parts.append(self.advance()["value"])
            elif tok["value"] == "*" and parts:
                parts.append(self.advance()["value"])
            else:
                break
        if not parts:
            tok = self.current()
            line = tok["line"] if tok else 1
            col = tok["column"] if tok else 1
            raise ParseError("Expected type specifier", line, col)
        return " ".join(parts)

    def parse_program(self) -> Dict[str, Any]:
        declarations: List[Dict[str, Any]] = []
        while self.current() is not None:
            try:
                tok = self.current()
                if tok["value"] == "typedef":
                    declarations.append(self.parse_typedef())
                elif tok["value"] in ("struct", "union") and (
                    (self.peek(1) and self.peek(1)["value"] == "{")
                    or (self.peek(2) and self.peek(2)["value"] == "{")
                ):
                    declarations.extend(self.parse_struct_decl())
                elif tok["value"] == "enum" and (
                    (self.peek(1) and self.peek(1)["value"] == "{")
                    or (self.peek(2) and self.peek(2)["value"] == "{")
                ):
                    declarations.extend(self.parse_enum_decl())
                elif self.is_type_start(tok):
                    decls = self.parse_top_level_decl()
                    declarations.extend(decls)
                elif tok["value"] == ";":
                    self.advance()
                else:
                    raise ParseError(
                        f"Unexpected token '{tok['value']}' at top level",
                        tok["line"],
                        tok["column"],
                    )
            except ParseError as err:
                self.errors.append({
                    "stage": "parser",
                    "message": err.message,
                    "line": err.line,
                    "column": err.column,
                    "severity": "error"
                })
                while self.current() and self.current()["value"] not in (";", "}"):
                    self.advance()
                if self.current():
                    self.advance()

        return make_node(
            "Program",
            line=1,
            includes=self.includes,
            defines=self.defines,
            declarations=declarations
        )

    def parse_typedef(self) -> Dict[str, Any]:
        tok = self.expect_val("typedef")
        raw_parts: List[str] = ["typedef"]
        brace_depth = 0
        last_ident: Optional[str] = None
        is_enum = self.current() and self.current()["value"] == "enum"
        enum_constants: List[str] = []
        expect_enum_ident = True
        while self.current():
            t = self.advance()
            if t["value"] == "{":
                brace_depth += 1
                expect_enum_ident = True
            elif t["value"] == "}":
                brace_depth = max(0, brace_depth - 1)
            elif t["value"] == ";" and brace_depth == 0:
                break
            elif is_enum and brace_depth == 1:
                if t["value"] == ",":
                    expect_enum_ident = True
                elif expect_enum_ident and t["type"] == "IDENTIFIER":
                    enum_constants.append(t["value"])
                    expect_enum_ident = False
            if brace_depth == 0 and t["type"] == "IDENTIFIER":
                last_ident = t["value"]
            raw_parts.append(t["value"])
        if last_ident:
            self.custom_types.add(last_ident)
        return make_node("TypedefDecl", line=tok["line"], raw=" ".join(raw_parts), enumConstants=enum_constants)

    def parse_struct_decl(self) -> List[Dict[str, Any]]:
        kw_tok = self.advance()
        kw = kw_tok["value"]
        name = ""
        if self.current() and self.current()["type"] == "IDENTIFIER":
            name = self.advance()["value"]
        fields: Optional[List[Dict[str, Any]]] = None
        if self.match_val("{"):
            fields = []
            while self.current() and self.current()["value"] != "}":
                ftype = self.parse_type_specifier()
                fields.extend(self._finish_var_decl_list(ftype, self.current()["line"]))
            self.expect_val("}", f"Expected '}}' to close {kw}")
        out: List[Dict[str, Any]] = [make_node("StructDecl", line=kw_tok["line"], kind=kw, name=name, fields=fields)]
        if self.current() and self.current()["value"] != ";":
            vtype = f"{kw} {name}".strip()
            out.extend(self._finish_var_decl_list(vtype, kw_tok["line"]))
        else:
            self.expect_val(";", f"Expected ';' after {kw} declaration")
        return out

    def parse_enum_decl(self) -> List[Dict[str, Any]]:
        tok = self.expect_val("enum")
        name = ""
        if self.current() and self.current()["type"] == "IDENTIFIER":
            name = self.advance()["value"]
        constants: List[Dict[str, Any]] = []
        if self.match_val("{"):
            while self.current() and self.current()["value"] != "}":
                c_ident = self.expect_type("IDENTIFIER", "Expected enum constant name")
                c_val = None
                if self.match_val("="):
                    c_val = self.parse_conditional()
                constants.append({"name": c_ident["value"], "value": c_val, "line": c_ident["line"]})
                if not self.match_val(","):
                    break
            self.expect_val("}", "Expected '}' to close enum")
        out: List[Dict[str, Any]] = [make_node("EnumDecl", line=tok["line"], name=name, constants=constants)]
        if self.current() and self.current()["value"] != ";":
            vtype = f"enum {name}".strip()
            out.extend(self._finish_var_decl_list(vtype, tok["line"]))
        else:
            self.expect_val(";", "Expected ';' after enum declaration")
        return out

    def parse_top_level_decl(self) -> List[Dict[str, Any]]:
        start_tok = self.current()
        line = start_tok["line"] if start_tok else 1
        vtype = self.parse_type_specifier()
        ident = self.expect_type("IDENTIFIER", "Expected identifier name in declaration")

        if self.current() and self.current()["value"] == "(":
            self.advance()
            params: List[Dict[str, Any]] = []
            if self.current() and self.current()["value"] != ")":
                if (
                    self.current()["value"] == "void"
                    and self.peek()
                    and self.peek()["value"] == ")"
                ):
                    self.advance()
                else:
                    while True:
                        if self.current() and self.current()["value"] == "...":
                            self.advance()
                            break
                        p_tok = self.current()
                        p_type = self.parse_type_specifier()
                        p_name = ""
                        if self.current() and self.current()["type"] == "IDENTIFIER":
                            p_name = self.advance()["value"]
                        arr_suffix = ""
                        while self.match_val("["):
                            sz = ""
                            if self.current() and self.current()["value"] != "]":
                                sz = expr_to_c(self.parse_expression())
                            self.expect_val("]", "Expected ']' in parameter array")
                            arr_suffix += f"[{sz}]"
                        params.append({
                            "nodeType": "Param",
                            "varType": p_type,
                            "name": p_name,
                            "arraySuffix": arr_suffix,
                            "line": p_tok["line"] if p_tok else line,
                        })
                        if not self.match_val(","):
                            break
            self.expect_val(")", "Expected ')' after function parameter list")
            if self.match_val(";"):
                return [make_node(
                    "FunctionProto",
                    line=line,
                    returnType=vtype,
                    name=ident["value"],
                    params=params,
                )]
            body = self.parse_block()
            return [make_node(
                "FunctionDecl",
                line=line,
                returnType=vtype,
                name=ident["value"],
                params=params,
                body=body,
            )]

        return self._finish_var_decl_list(vtype, line, first_ident=ident)

    def _finish_var_decl_list(
        self, vtype: str, line: int, first_ident: Optional[Dict[str, Any]] = None
    ) -> List[Dict[str, Any]]:
        decls: List[Dict[str, Any]] = []
        idx = 0
        while True:
            cur_type = vtype
            if idx > 0:
                ptr_stars = []
                while self.current() and self.current()["value"] == "*":
                    ptr_stars.append(self.advance()["value"])
                if ptr_stars:
                    base = vtype.rstrip("* ").strip()
                    cur_type = f"{base} {' '.join(ptr_stars)}"
            ident = first_ident if (idx == 0 and first_ident is not None) else self.expect_type("IDENTIFIER", "Expected variable name")
            dims: List[str] = []
            while self.match_val("["):
                if self.current() and self.current()["value"] != "]":
                    sz_expr = self.parse_expression()
                    dims.append(expr_to_c(sz_expr))
                else:
                    dims.append("")
                self.expect_val("]", "Expected ']' after array size")
            array_size = "][".join(dims) if dims else None
            init_expr = None
            if self.match_val("="):
                if self.current() and self.current()["value"] == "{":
                    init_expr = self.parse_array_init()
                else:
                    init_expr = self.parse_assignment()
            decls.append(
                make_node(
                    "VarDecl",
                    line=line,
                    varType=cur_type,
                    name=ident["value"],
                    arraySize=array_size,
                    init=init_expr,
                )
            )
            idx += 1
            if not self.match_val(","):
                break
        self.expect_val(";", "Expected ';' after variable declaration")
        return decls

    def parse_array_init(self) -> Dict[str, Any]:
        tok = self.expect_val("{")
        elements: List[Dict[str, Any]] = []
        if self.current() and self.current()["value"] != "}":
            while True:
                if self.current() and self.current()["value"] == "}":
                    break
                if self.current() and self.current()["value"] == "{":
                    elements.append(self.parse_array_init())
                else:
                    elements.append(self.parse_assignment())
                if not self.match_val(","):
                    break
        self.expect_val("}")
        return make_node("ArrayInit", line=tok["line"], elements=elements)

    def parse_block(self) -> Dict[str, Any]:
        open_tok = self.expect_val("{", "Expected '{' to open block")
        statements: List[Dict[str, Any]] = []
        while self.current() and self.current()["value"] != "}":
            statements.extend(self.parse_statement_list())
        self.expect_val("}", "Expected '}' to close block")
        return make_node("Block", line=open_tok["line"], statements=statements)

    def parse_statement_list(self) -> List[Dict[str, Any]]:
        tok = self.current()
        if not tok:
            raise ParseError("Unexpected end of input while parsing statement", 1, 1)
        line = tok["line"]

        if tok["value"] == ";":
            self.advance()
            return [make_node("EmptyStmt", line=line)]

        if tok["value"] == "{":
            return [self.parse_block()]

        if tok["value"] == "return":
            self.advance()
            val = None
            if self.current() and self.current()["value"] != ";":
                val = self.parse_expression()
            self.expect_val(";", "Expected ';' after return statement")
            return [make_node("ReturnStmt", line=line, value=val)]

        if tok["value"] == "if":
            self.advance()
            self.expect_val("(", "Expected '(' after 'if'")
            cond = self.parse_expression()
            self.expect_val(")", "Expected ')' after if condition")
            then_b = self.parse_single_statement()
            else_b = None
            if self.match_val("else"):
                else_b = self.parse_single_statement()
            return [make_node("IfStmt", line=line, condition=cond, thenBranch=then_b, elseBranch=else_b)]

        if tok["value"] == "while":
            self.advance()
            self.expect_val("(", "Expected '(' after 'while'")
            cond = self.parse_expression()
            self.expect_val(")", "Expected ')' after while condition")
            body = self.parse_single_statement()
            return [make_node("WhileStmt", line=line, condition=cond, body=body)]

        if tok["value"] == "do":
            self.advance()
            body = self.parse_single_statement()
            self.expect_val("while", "Expected 'while' after do-loop body")
            self.expect_val("(", "Expected '(' after 'while'")
            cond = self.parse_expression()
            self.expect_val(")", "Expected ')' after do-while condition")
            self.expect_val(";", "Expected ';' after do-while statement")
            return [make_node("DoWhileStmt", line=line, condition=cond, body=body)]

        if tok["value"] == "for":
            return [self.parse_for_statement()]

        if tok["value"] == "switch":
            return [self.parse_switch_statement()]

        if tok["value"] == "break":
            self.advance()
            self.expect_val(";", "Expected ';' after break")
            return [make_node("BreakStmt", line=line)]

        if tok["value"] == "continue":
            self.advance()
            self.expect_val(";", "Expected ';' after continue")
            return [make_node("ContinueStmt", line=line)]

        if tok["value"] == "goto":
            self.advance()
            lbl = self.expect_type("IDENTIFIER", "Expected label name after goto")
            self.expect_val(";", "Expected ';' after goto statement")
            return [make_node("GotoStmt", line=line, label=lbl["value"])]

        if tok["type"] == "IDENTIFIER" and self.peek() and self.peek()["value"] == ":":
            lbl = self.advance()
            self.advance()
            return [make_node("LabelStmt", line=line, label=lbl["value"])]

        if tok["value"] == "enum" and (
            (self.peek(1) and self.peek(1)["value"] == "{")
            or (self.peek(2) and self.peek(2)["value"] == "{")
        ):
            return self.parse_enum_decl()

        if tok["value"] in ("struct", "union") and (
            (self.peek(1) and self.peek(1)["value"] == "{")
            or (self.peek(2) and self.peek(2)["value"] == "{")
        ):
            return self.parse_struct_decl()

        if self.is_type_start(tok):
            vtype = self.parse_type_specifier()
            return self._finish_var_decl_list(vtype, line)

        expr = self.parse_expression()
        self.expect_val(";", "Expected ';' after expression")
        if expr.get("nodeType") == "AssignExpr":
            return [make_node(
                "AssignStmt",
                line=line,
                target=expr["target"],
                operator=expr["operator"],
                value=expr["value"],
            )]
        return [make_node("ExprStmt", line=line, expression=expr)]

    def parse_single_statement(self) -> Dict[str, Any]:
        stmts = self.parse_statement_list()
        if len(stmts) == 1:
            return stmts[0]
        return make_node("Block", line=stmts[0]["line"], statements=stmts)

    def parse_switch_statement(self) -> Dict[str, Any]:
        sw_tok = self.expect_val("switch")
        self.expect_val("(", "Expected '(' after 'switch'")
        cond = self.parse_expression()
        self.expect_val(")", "Expected ')' after switch expression")
        self.expect_val("{", "Expected '{' to open switch body")
        cases: List[Dict[str, Any]] = []
        while self.current() and self.current()["value"] != "}":
            tok = self.current()
            if tok["value"] == "case":
                c_tok = self.advance()
                val = self.parse_conditional()
                self.expect_val(":", "Expected ':' after case label")
                stmts: List[Dict[str, Any]] = []
                while self.current() and self.current()["value"] not in ("case", "default", "}"):
                    stmts.extend(self.parse_statement_list())
                cases.append(make_node("CaseStmt", line=c_tok["line"], value=val, statements=stmts))
            elif tok["value"] == "default":
                d_tok = self.advance()
                self.expect_val(":", "Expected ':' after default")
                stmts = []
                while self.current() and self.current()["value"] not in ("case", "default", "}"):
                    stmts.extend(self.parse_statement_list())
                cases.append(make_node("CaseStmt", line=d_tok["line"], value=None, statements=stmts))
            else:
                # Statement before first case
                self.parse_statement_list()
        self.expect_val("}", "Expected '}' to close switch body")
        return make_node("SwitchStmt", line=sw_tok["line"], condition=cond, cases=cases)

    def parse_for_statement(self) -> Dict[str, Any]:
        for_tok = self.expect_val("for")
        line = for_tok["line"]
        self.expect_val("(", "Expected '(' after 'for'")

        init_node = None
        if self.current() and self.current()["value"] != ";":
            if self.is_type_start(self.current()):
                vtype = self.parse_type_specifier()
                decls = self._finish_var_decl_list(vtype, line)
                init_node = decls[0] if len(decls) == 1 else make_node("Block", line=line, statements=decls)
            else:
                expr = self.parse_expression()
                self.expect_val(";", "Expected ';' after for-loop initializer")
                if expr.get("nodeType") == "AssignExpr":
                    init_node = make_node("AssignStmt", line=line, target=expr["target"], operator=expr["operator"], value=expr["value"])
                else:
                    init_node = make_node("ExprStmt", line=line, expression=expr)
        else:
            self.expect_val(";", "Expected ';' after for-loop initializer")

        cond_node = None
        if self.current() and self.current()["value"] != ";":
            cond_node = self.parse_expression()
        self.expect_val(";", "Expected ';' after for-loop condition")

        update_node = None
        if self.current() and self.current()["value"] != ")":
            update_node = self.parse_expression()
        self.expect_val(")", "Expected ')' after for-loop header")

        body = self.parse_single_statement()
        return make_node("ForStmt", line=line, init=init_node, condition=cond_node, update=update_node, body=body)

    def parse_expression(self) -> Dict[str, Any]:
        first = self.parse_assignment()
        if self.current() and self.current()["value"] == ",":
            exprs = [first]
            while self.match_val(","):
                exprs.append(self.parse_assignment())
            return make_node("CommaExpr", line=first.get("line", 0), expressions=exprs)
        return first

    def parse_assignment(self) -> Dict[str, Any]:
        left = self.parse_conditional()
        tok = self.current()
        if tok and tok["value"] in ("=", "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "<<=", ">>="):
            op = self.advance()["value"]
            right = self.parse_assignment()
            return make_node(
                "AssignExpr",
                line=tok["line"],
                target=left,
                operator=op,
                value=right,
            )
        return left

    def parse_conditional(self) -> Dict[str, Any]:
        cond = self.parse_logical_or()
        if self.match_val("?"):
            then_e = self.parse_expression()
            self.expect_val(":", "Expected ':' in ternary expression")
            else_e = self.parse_conditional()
            return make_node("TernaryExpr", line=cond.get("line", 0), condition=cond, thenExpr=then_e, elseExpr=else_e)
        return cond

    def parse_logical_or(self) -> Dict[str, Any]:
        node = self.parse_logical_and()
        while self.current() and self.current()["value"] == "||":
            op_tok = self.advance()
            node = make_node("BinaryExpr", line=op_tok["line"], operator="||", left=node, right=self.parse_logical_and())
        return node

    def parse_logical_and(self) -> Dict[str, Any]:
        node = self.parse_bitwise_or()
        while self.current() and self.current()["value"] == "&&":
            op_tok = self.advance()
            node = make_node("BinaryExpr", line=op_tok["line"], operator="&&", left=node, right=self.parse_bitwise_or())
        return node

    def parse_bitwise_or(self) -> Dict[str, Any]:
        node = self.parse_bitwise_xor()
        while self.current() and self.current()["value"] == "|":
            op_tok = self.advance()
            node = make_node("BinaryExpr", line=op_tok["line"], operator="|", left=node, right=self.parse_bitwise_xor())
        return node

    def parse_bitwise_xor(self) -> Dict[str, Any]:
        node = self.parse_bitwise_and()
        while self.current() and self.current()["value"] == "^":
            op_tok = self.advance()
            node = make_node("BinaryExpr", line=op_tok["line"], operator="^", left=node, right=self.parse_bitwise_and())
        return node

    def parse_bitwise_and(self) -> Dict[str, Any]:
        node = self.parse_equality()
        while self.current() and self.current()["value"] == "&":
            op_tok = self.advance()
            node = make_node("BinaryExpr", line=op_tok["line"], operator="&", left=node, right=self.parse_equality())
        return node

    def parse_equality(self) -> Dict[str, Any]:
        node = self.parse_relational()
        while self.current() and self.current()["value"] in ("==", "!="):
            op_tok = self.advance()
            node = make_node("BinaryExpr", line=op_tok["line"], operator=op_tok["value"], left=node, right=self.parse_relational())
        return node

    def parse_relational(self) -> Dict[str, Any]:
        node = self.parse_shift()
        while self.current() and self.current()["value"] in ("<", "<=", ">", ">="):
            op_tok = self.advance()
            node = make_node("BinaryExpr", line=op_tok["line"], operator=op_tok["value"], left=node, right=self.parse_shift())
        return node

    def parse_shift(self) -> Dict[str, Any]:
        node = self.parse_additive()
        while self.current() and self.current()["value"] in ("<<", ">>"):
            op_tok = self.advance()
            node = make_node("BinaryExpr", line=op_tok["line"], operator=op_tok["value"], left=node, right=self.parse_additive())
        return node

    def parse_additive(self) -> Dict[str, Any]:
        node = self.parse_multiplicative()
        while self.current() and self.current()["value"] in ("+", "-"):
            op_tok = self.advance()
            node = make_node("BinaryExpr", line=op_tok["line"], operator=op_tok["value"], left=node, right=self.parse_multiplicative())
        return node

    def parse_multiplicative(self) -> Dict[str, Any]:
        node = self.parse_unary()
        while self.current() and self.current()["value"] in ("*", "/", "%"):
            op_tok = self.advance()
            node = make_node("BinaryExpr", line=op_tok["line"], operator=op_tok["value"], left=node, right=self.parse_unary())
        return node

    def parse_unary(self) -> Dict[str, Any]:
        tok = self.current()
        if tok and tok["value"] == "sizeof":
            op_tok = self.advance()
            if self.match_val("("):
                if self.is_type_start(self.current()):
                    tname = self.parse_type_specifier()
                    self.expect_val(")", "Expected ')' after sizeof type")
                    return make_node("SizeofExpr", line=op_tok["line"], targetType=tname, operand=None)
                expr = self.parse_expression()
                self.expect_val(")", "Expected ')' after sizeof expression")
                return make_node("SizeofExpr", line=op_tok["line"], targetType=None, operand=expr)
            return make_node("SizeofExpr", line=op_tok["line"], targetType=None, operand=self.parse_unary())

        if tok and tok["value"] == "(" and self.is_type_start(self.peek()):
            open_tok = self.advance()
            tname = self.parse_type_specifier()
            self.expect_val(")", "Expected ')' after cast type")
            operand = self.parse_unary()
            return make_node("CastExpr", line=open_tok["line"], targetType=tname, operand=operand)

        if tok and tok["value"] in ("-", "+", "!", "~", "++", "--", "&", "*"):
            op_tok = self.advance()
            operand = self.parse_unary()
            return make_node("UnaryExpr", line=op_tok["line"], operator=op_tok["value"], operand=operand, prefix=True)

        return self.parse_postfix()

    def parse_postfix(self) -> Dict[str, Any]:
        node = self.parse_primary()
        while self.current():
            tok = self.current()
            if tok["value"] in ("++", "--"):
                op_tok = self.advance()
                node = make_node("UnaryExpr", line=op_tok["line"], operator=op_tok["value"], operand=node, prefix=False)
            elif tok["value"] == "[":
                self.advance()
                idx = self.parse_expression()
                self.expect_val("]", "Expected ']' in array access")
                name = node["name"] if node.get("nodeType") == "Identifier" else ""
                node = make_node("ArrayAccess", line=tok["line"], name=name, target=node, index=idx)
            elif tok["value"] in (".", "->"):
                op_tok = self.advance()
                mem = self.expect_type("IDENTIFIER", "Expected member name")
                node = make_node("MemberAccess", line=op_tok["line"], object=node, operator=op_tok["value"], member=mem["value"])
            else:
                break
        return node

    def parse_primary(self) -> Dict[str, Any]:
        tok = self.current()
        if not tok:
            raise ParseError("Unexpected end of expression", 1, 1)

        if tok["type"] in ("INT_LITERAL", "FLOAT_LITERAL", "STRING_LITERAL", "CHAR_LITERAL"):
            self.advance()
            val: Any = tok["value"]
            lit_type = "string"
            if tok["type"] == "INT_LITERAL":
                clean = val.rstrip("uUlL")
                if clean.lower().startswith("0x"):
                    val = int(clean, 16)
                elif clean.lower().startswith("0b"):
                    val = int(clean, 2)
                else:
                    val = int(clean)
                lit_type = "int"
            elif tok["type"] == "FLOAT_LITERAL":
                clean = val.rstrip("fFlL")
                val = float(clean)
                lit_type = "float"
            elif tok["type"] == "CHAR_LITERAL":
                lit_type = "char"
            elif tok["type"] == "STRING_LITERAL":
                # Concatenate adjacent C string literals: "hello " "world"
                while self.current() and self.current()["type"] == "STRING_LITERAL":
                    nxt = self.advance()["value"]
                    val = val[:-1] + nxt[1:]
            return make_node("Literal", line=tok["line"], value=val, literalType=lit_type)

        if tok["type"] == "IDENTIFIER":
            self.advance()
            # Handle adjacent string literals or function calls
            if self.current() and self.current()["value"] == "(":
                self.advance()
                args: List[Dict[str, Any]] = []
                if self.current() and self.current()["value"] != ")":
                    while True:
                        args.append(self.parse_assignment())
                        if not self.match_val(","):
                            break
                self.expect_val(")", "Expected ')' after function arguments")
                return make_node("CallExpr", line=tok["line"], callee=tok["value"], arguments=args)
            return make_node("Identifier", line=tok["line"], name=tok["value"])

        if tok["value"] == "(":
            self.advance()
            expr = self.parse_expression()
            self.expect_val(")", "Expected ')' after grouped expression")
            return expr

        raise ParseError(f"Unexpected token '{tok['value']}' in expression", tok["line"], tok["column"])


def parse(tokens: List[Dict[str, Any]]) -> Dict[str, Any]:
    parser = Parser(tokens)
    ast = parser.parse_program()
    return {
        "ast": ast,
        "stats": ast_stats(ast),
        "errors": parser.errors,
    }
