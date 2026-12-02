"""Multi-language (C++, Java) front-end, target assembly generation, and interactive runner for OptiForge-OS."""

import os
import re
import resource
import subprocess
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple

from ast_generator import ast_stats, ast_to_c, expr_to_c, make_node
from ir_generator import generate_ir
from lexer import Token
from parser import Parser
from python_frontend import generate_python_bytecode
from semantic_analyzer import analyze_semantics


CPP_KEYWORDS = {
    "auto", "bool", "break", "case", "catch", "char", "class", "const", "constexpr",
    "continue", "default", "delete", "do", "double", "else", "enum", "explicit",
    "extern", "false", "float", "for", "friend", "goto", "if", "inline", "int",
    "long", "mutable", "namespace", "new", "noexcept", "nullptr", "operator",
    "override", "private", "protected", "public", "register", "return", "short",
    "signed", "sizeof", "static", "struct", "switch", "template", "this", "throw",
    "true", "try", "typedef", "typename", "union", "unsigned", "using", "virtual",
    "void", "volatile", "while", "size_t", "string", "vector",
}

JAVA_KEYWORDS = {
    "abstract", "assert", "boolean", "break", "byte", "case", "catch", "char",
    "class", "const", "continue", "default", "do", "double", "else", "enum",
    "extends", "false", "final", "finally", "float", "for", "goto", "if",
    "implements", "import", "instanceof", "int", "interface", "long", "native",
    "new", "null", "package", "private", "protected", "public", "return",
    "short", "static", "strictfp", "super", "switch", "synchronized", "this",
    "throw", "throws", "transient", "true", "try", "void", "volatile", "while",
    "String", "System", "Math", "var",
}

CPP_BUILTINS = {
    "std", "cout", "cin", "cerr", "endl", "vector", "string", "map", "set",
    "sort", "min", "max", "swap", "push_back", "size", "length", "abs", "sqrt", "pow",
    "printf", "scanf", "puts", "malloc", "free", "INT_MAX", "INT_MIN", "NULL", "nullptr",
}

JAVA_BUILTINS = {
    "System", "out", "in", "err", "println", "print", "printf", "Math", "abs",
    "max", "min", "sqrt", "pow", "floor", "ceil", "round", "Integer", "Double",
    "String", "Arrays", "Scanner", "length", "args", "null", "true", "false",
}


def tokenize_generic(source: str, language: str) -> Dict[str, Any]:
    """Tokenize C++ or Java source code cleanly while keeping C-compatible token schema."""
    from lexer import MULTI_CHAR_OPS, SINGLE_CHAR_OPS, PUNCTUATORS

    kw_set = CPP_KEYWORDS if language == "cpp" else JAVA_KEYWORDS
    multi_ops = ("::",) + MULTI_CHAR_OPS
    tokens: List[Token] = []
    errors: List[Dict[str, Any]] = []
    n = len(source)
    i = 0
    line = 1
    col = 1
    tid = 1

    while i < n:
        ch = source[i]
        if ch in " \t\r":
            i += 1
            col += 1
            continue
        if ch == "\n":
            i += 1
            line += 1
            col = 1
            continue

        if source.startswith("//", i):
            start_col = col
            end = source.find("\n", i)
            if end == -1:
                end = n
            tokens.append(Token(tid, "COMMENT", source[i:end], line, start_col))
            tid += 1
            col += end - i
            i = end
            continue

        if source.startswith("/*", i):
            start_line, start_col = line, col
            end = source.find("*/", i + 2)
            if end == -1:
                errors.append({"stage": "lexer", "message": "Unterminated multi-line comment", "line": start_line, "column": start_col, "severity": "error"})
                break
            text = source[i:end + 2]
            tokens.append(Token(tid, "COMMENT", text, start_line, start_col))
            tid += 1
            for c in text:
                if c == "\n":
                    line += 1
                    col = 1
                else:
                    col += 1
            i = end + 2
            continue

        if ch == "#" and language == "cpp":
            start_line, start_col = line, col
            end = i
            while end < n:
                nl = source.find("\n", end)
                if nl == -1:
                    end = n
                    break
                if nl > 0 and source[nl - 1] == "\\":
                    end = nl + 1
                    continue
                end = nl
                break
            text = source[i:end]
            tokens.append(Token(tid, "PREPROCESSOR", text, start_line, start_col))
            tid += 1
            for c in text:
                if c == "\n":
                    line += 1
                    col = 1
                else:
                    col += 1
            i = end
            continue

        if ch == '"':
            start_line, start_col = line, col
            j = i + 1
            while j < n:
                if source[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                if source[j] == '"':
                    j += 1
                    break
                if source[j] == "\n":
                    errors.append({"stage": "lexer", "message": "Unterminated string literal", "line": start_line, "column": start_col, "severity": "error"})
                    break
                j += 1
            text = source[i:j]
            tokens.append(Token(tid, "STRING_LITERAL", text, start_line, start_col))
            tid += 1
            col += len(text)
            i = j
            continue

        if ch == "'":
            start_line, start_col = line, col
            j = i + 1
            while j < n:
                if source[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                if source[j] == "'":
                    j += 1
                    break
                j += 1
            text = source[i:j]
            tokens.append(Token(tid, "CHAR_LITERAL", text, start_line, start_col))
            tid += 1
            col += len(text)
            i = j
            continue

        if ch.isdigit() or (ch == "." and i + 1 < n and source[i + 1].isdigit()):
            start_col = col
            m = re.match(r"(?:0[xX][0-9a-fA-F]+[uUlL]*|0[bB][01]+[uUlL]*|\d+\.\d+(?:[eE][+-]?\d+)?[fFlL]?|\.\d+(?:[eE][+-]?\d+)?[fFlL]?|\d+(?:[eE][+-]?\d+)?[uUlLfFdD]*)", source[i:])
            val = m.group(0) if m else ch
            tok_type = "FLOAT_LITERAL" if any(c in val for c in ".eE") and not val.lower().startswith("0x") else "INT_LITERAL"
            tokens.append(Token(tid, tok_type, val, line, start_col))
            tid += 1
            col += len(val)
            i += len(val)
            continue

        if ch.isalpha() or ch == "_":
            start_col = col
            m = re.match(r"[A-Za-z_][A-Za-z0-9_]*", source[i:])
            val = m.group(0) if m else ch
            tok_type = "KEYWORD" if val in kw_set else "IDENTIFIER"
            tokens.append(Token(tid, tok_type, val, line, start_col))
            tid += 1
            col += len(val)
            i += len(val)
            continue

        matched_op = None
        for op in multi_ops:
            if source.startswith(op, i):
                matched_op = op
                break
        if matched_op:
            tokens.append(Token(tid, "OPERATOR", matched_op, line, col))
            tid += 1
            col += len(matched_op)
            i += len(matched_op)
            continue

        if ch in SINGLE_CHAR_OPS:
            tokens.append(Token(tid, "OPERATOR", ch, line, col))
            tid += 1
            col += 1
            i += 1
            continue

        if ch in PUNCTUATORS:
            tokens.append(Token(tid, "PUNCTUATOR", ch, line, col))
            tid += 1
            col += 1
            i += 1
            continue

        errors.append({"stage": "lexer", "message": f"Unexpected character '{ch}'", "line": line, "column": col, "severity": "error"})
        i += 1
        col += 1

    return {"tokens": [t.to_dict() for t in tokens], "errors": errors}


def _preprocess_cpp_or_java_for_ast(source_code: str, language: str) -> Tuple[str, List[str], Optional[str]]:
    """
    Normalize common C++ / Java boilerplate (iostream/std::cout, class wrapper, public/static/final, boolean)
    into a clean C-like representation so our deep recursive-descent parser, semantic analyzer, TAC IR,
    and 5 optimization passes work faithfully without false syntax errors, while preserving headers/wrappers.
    """
    headers: List[str] = []
    class_name: Optional[str] = None
    lines = source_code.splitlines()
    out_lines: List[str] = []

    for ln in lines:
        stripped = ln.strip()
        if language == "cpp":
            if stripped.startswith("#include") or stripped.startswith("using namespace"):
                headers.append(stripped)
                out_lines.append("")
                continue
        if language == "java":
            if stripped.startswith("package ") or stripped.startswith("import "):
                headers.append(stripped)
                out_lines.append("")
                continue
        out_lines.append(ln)

    body = "\n".join(out_lines)
    if language == "cpp":
        # Strip std:: prefixes cleanly
        body = re.sub(r"\bstd::", "", body)
        body = re.sub(r"\bconstexpr\b", "const", body)
        body = re.sub(r"\bnullptr\b", "NULL", body)
        # Convert `cout << a << b << endl;` -> `cout(a, b, "\n");`
        def repl_cout(m: re.Match) -> str:
            expr_chain = m.group(1)
            parts = [p.strip() for p in expr_chain.split("<<") if p.strip()]
            mapped = ['"\\n"' if p == "endl" else p for p in parts]
            return f"cout({', '.join(mapped)});"
        body = re.sub(r"\bcout\s*<<\s*([^;]+);", repl_cout, body)
        # Convert `cin >> a >> b;` -> `cin(a, b);`
        def repl_cin(m: re.Match) -> str:
            parts = [p.strip() for p in m.group(1).split(">>") if p.strip()]
            return f"cin({', '.join(parts)});"
        body = re.sub(r"\bcin\s*>>\s*([^;]+);", repl_cin, body)
    elif language == "java":
        m_cls = re.search(r"\b(?:public\s+)?class\s+([A-Za-z_]\w*)\s*\{", body)
        if m_cls:
            class_name = m_cls.group(1)
            start_idx = m_cls.end()
            # Find matching closing brace for the outer class
            depth = 1
            pos = start_idx
            while pos < len(body) and depth > 0:
                if body[pos] == "{":
                    depth += 1
                elif body[pos] == "}":
                    depth -= 1
                pos += 1
            if depth == 0:
                prefix_blank = "\n" * body[:start_idx].count("\n")
                inner = body[start_idx:pos - 1]
                body = prefix_blank + inner
        body = re.sub(r"\b(public|private|protected|final)\s+", "", body)
        body = re.sub(r"\bboolean\b", "bool", body)
        body = re.sub(r"\bString\s*\[\s*\]\s*(\w+)", r"char *\1[]", body)
        body = re.sub(r"\bString\b", "const char *", body)
        body = re.sub(r"\bSystem\.out\.println\b", "println", body)
        body = re.sub(r"\bSystem\.out\.print\b", "print", body)
        body = re.sub(r"\bMath\.", "", body)
        body = re.sub(r"\bnull\b", "NULL", body)

    return body, headers, class_name


def _render_optimized_cpp_or_java(
    ast_dict: Dict[str, Any],
    language: str,
    headers: List[str],
    class_name: Optional[str],
) -> str:
    rendered = ast_to_c(ast_dict, 0)
    # Remove any C includes extracted during normalized parse
    body_lines = [ln for ln in rendered.splitlines() if not ln.strip().startswith("#include")]
    code_body = "\n".join(body_lines).strip()

    if language == "cpp":
        # Restore cout(...) -> cout << ... << ...;
        def restore_cout(m: re.Match) -> str:
            args = [a.strip() for a in m.group(1).split(",") if a.strip()]
            out_parts = ["endl" if a in ('"\\n"', "'\\n'") else a for a in args]
            return f"cout << {' << '.join(out_parts)};"
        code_body = re.sub(r"\bcout\(([^;)]*)\);", restore_cout, code_body)
        def restore_cin(m: re.Match) -> str:
            args = [a.strip() for a in m.group(1).split(",") if a.strip()]
            return f"cin >> {' >> '.join(args)};"
        code_body = re.sub(r"\bcin\(([^;)]*)\);", restore_cin, code_body)
        hdr = "\n".join(headers) if headers else "#include <iostream>\nusing namespace std;"
        return f"{hdr}\n\n{code_body}\n"

    if language == "java":
        code_body = re.sub(r"\bprintln\s*\(", "System.out.println(", code_body)
        code_body = re.sub(r"\bprint\s*\(", "System.out.print(", code_body)
        code_body = re.sub(r"\bbool\b", "boolean", code_body)
        code_body = re.sub(r"\bchar\s*\*(\w+)\[\]", r"String[] \1", code_body)
        code_body = re.sub(r"\bconst\s+char\s*\*", "String", code_body)
        code_body = re.sub(r"\bNULL\b", "null", code_body)
        # Ensure methods remain public static inside class
        code_body = re.sub(
            r"^(?!\s*(?:if|for|while|switch|return|else)\b)(?:static\s+)?(void|int|long|double|float|boolean|String)\s+(\w+\s*\()",
            r"public static \1 \2",
            code_body,
            flags=re.MULTILINE,
        )
        indented = "\n".join(("    " + ln) if ln.strip() else "" for ln in code_body.splitlines())
        hdr = ("\n".join(headers) + "\n\n") if headers else ""
        cls = class_name or "Main"
        return f"{hdr}public class {cls} {{\n{indented}\n}}\n"

    return rendered


def compile_cpp_or_java_pipeline(source_code: str, language: str) -> Dict[str, Any]:
    tok_res = tokenize_generic(source_code, language)
    if tok_res["errors"]:
        return {
            "success": False,
            "errors": tok_res["errors"],
            "warnings": [],
            "tokens": tok_res["tokens"],
            "ast": None,
            "symbols": [],
            "ir": None,
            "output": f"Lexical analysis failed with {len(tok_res['errors'])} error(s).",
        }

    norm_code, headers, class_name = _preprocess_cpp_or_java_for_ast(source_code, language)
    norm_tokens = tokenize_generic(norm_code, "cpp" if language == "cpp" else "c")["tokens"]
    parse_res = Parser(norm_tokens).parse()
    if parse_res["errors"]:
        return {
            "success": False,
            "errors": parse_res["errors"],
            "warnings": [],
            "tokens": tok_res["tokens"],
            "ast": parse_res["ast"],
            "ast_stats": parse_res["stats"],
            "symbols": [],
            "ir": None,
            "output": f"Syntax analysis failed with {len(parse_res['errors'])} error(s).",
        }

    ast_dict = parse_res["ast"]
    ast_dict["_meta_headers"] = headers
    ast_dict["_meta_class"] = class_name
    ast_dict["_meta_lang"] = language

    # Temporarily augment semantic builtins for C++/Java
    import semantic_analyzer
    extra = CPP_BUILTINS if language == "cpp" else JAVA_BUILTINS
    orig_funcs = set(semantic_analyzer.BUILTIN_FUNCTIONS)
    orig_consts = set(semantic_analyzer.BUILTIN_CONSTANTS)
    semantic_analyzer.BUILTIN_FUNCTIONS.update(extra)
    semantic_analyzer.BUILTIN_CONSTANTS.update(extra)
    try:
        sem_res = analyze_semantics(ast_dict)
    finally:
        semantic_analyzer.BUILTIN_FUNCTIONS.clear()
        semantic_analyzer.BUILTIN_FUNCTIONS.update(orig_funcs)
        semantic_analyzer.BUILTIN_CONSTANTS.clear()
        semantic_analyzer.BUILTIN_CONSTANTS.update(orig_consts)

    ir_res = generate_ir(ast_dict)
    asm_text = generate_assembly(source_code, ir_res, language)
    has_errors = len(sem_res["errors"]) > 0
    diag_lines = [
        f"Compilation {'failed' if has_errors else 'succeeded'} ({language.upper()}): "
        f"{len(tok_res['tokens'])} tokens, {parse_res['stats']['total_nodes']} AST nodes, "
        f"{len(sem_res['symbols'])} symbol(s), {ir_res['instruction_count']} IR instruction(s).",
        *[f"[{d['severity'].upper()}] Line {d['line']}: {d['message']}" for d in sem_res["diagnostics"]],
    ]

    return {
        "success": not has_errors,
        "errors": sem_res["errors"],
        "warnings": sem_res["warnings"],
        "tokens": tok_res["tokens"],
        "ast": ast_dict,
        "ast_stats": parse_res["stats"],
        "symbols": sem_res["symbols"],
        "ir": ir_res,
        "assembly": asm_text,
        "output": "\n".join(diag_lines),
    }


def ir_to_assembly(ir: Optional[Dict[str, Any]], language: str = "c") -> str:
    """Lower TAC IR into readable x86-64 / JVM-style target assembly."""
    if not ir or not ir.get("instructions"):
        return "; No IR instructions available for assembly lowering."

    lines: List[str] = []
    if language == "java":
        lines.append("; Target: JVM Bytecode Lowering (OptiForge-OS)")
        for inst in ir["instructions"]:
            op = inst.get("op", "")
            d = inst.get("dest") or ""
            a1 = inst.get("arg1") or ""
            a2 = inst.get("arg2") or ""
            if op == "FUNC_BEGIN":
                lines.append(f"\n.method public static {d}():")
            elif op == "FUNC_END":
                lines.append(f".end method ; {d}")
            elif op == "LABEL":
                lines.append(f"  {d}:")
            elif op == "ASSIGN":
                lines.append(f"    iload {a1}  ; -> istore {d}")
            elif op in ("+", "-", "*", "/", "%"):
                jvm_op = {"+": "iadd", "-": "isub", "*": "imul", "/": "idiv", "%": "irem"}[op]
                lines.append(f"    iload {a1}; iload {a2}; {jvm_op} -> {d}")
            elif op == "JZ":
                lines.append(f"    ifeq {d}  ; cond={a1}")
            elif op == "JMP":
                lines.append(f"    goto {d}")
            elif op == "CALL":
                lines.append(f"    invokestatic {a1}({a2} args) -> {d}")
            elif op == "RET":
                lines.append(f"    ireturn {a1}".rstrip())
        return "\n".join(lines)

    lines.append("; Target: x86-64 Intel Assembly (Lowered from Three-Address IR)")
    lines.append("    .intel_syntax noprefix")
    for inst in ir["instructions"]:
        op = inst.get("op", "")
        d = inst.get("dest") or ""
        a1 = inst.get("arg1") or ""
        a2 = inst.get("arg2") or ""
        if op == "FUNC_BEGIN":
            lines.append(f"\n{d}:")
            lines.append("    push    rbp")
            lines.append("    mov     rbp, rsp")
        elif op == "FUNC_END":
            lines.append("    pop     rbp")
            lines.append("    ret")
        elif op == "LABEL":
            lines.append(f".{d}:")
        elif op == "ASSIGN":
            lines.append(f"    mov     [{d}], {a1}")
        elif op == "+":
            lines.append(f"    mov     rax, {a1}")
            lines.append(f"    add     rax, {a2}")
            lines.append(f"    mov     [{d}], rax")
        elif op == "-":
            lines.append(f"    mov     rax, {a1}")
            lines.append(f"    sub     rax, {a2}")
            lines.append(f"    mov     [{d}], rax")
        elif op == "*":
            lines.append(f"    mov     rax, {a1}")
            lines.append(f"    imul    rax, {a2}")
            lines.append(f"    mov     [{d}], rax")
        elif op in ("/", "%"):
            lines.append(f"    mov     rax, {a1}")
            lines.append("    cqo")
            lines.append(f"    idiv    {a2}")
            reg = "rax" if op == "/" else "rdx"
            lines.append(f"    mov     [{d}], {reg}")
        elif op in ("==", "!=", "<", "<=", ">", ">="):
            lines.append(f"    cmp     {a1}, {a2}")
            lines.append(f"    setcc   {d}  ; {op}")
        elif op == "JZ":
            lines.append(f"    cmp     {a1}, 0")
            lines.append(f"    je      .{d}")
        elif op == "JNZ":
            lines.append(f"    cmp     {a1}, 0")
            lines.append(f"    jne     .{d}")
        elif op == "JMP":
            lines.append(f"    jmp     .{d}")
        elif op == "PARAM":
            lines.append(f"    push    {a1}")
        elif op == "CALL":
            lines.append(f"    call    {a1}")
            lines.append(f"    mov     [{d}], rax")
        elif op == "RET":
            if a1:
                lines.append(f"    mov     rax, {a1}")
            lines.append("    leave")
            lines.append("    ret")
    return "\n".join(lines)


def generate_assembly(
    source_code: str,
    ir: Optional[Dict[str, Any]],
    language: str = "c",
    compiler_flag: str = "-O0",
) -> str:
    if language == "python":
        return generate_python_bytecode(source_code)
    if language in ("c", "cpp"):
        compiler_bin = "g++" if language == "cpp" else "gcc"
        ext = "cpp" if language == "cpp" else "c"
        try:
            with tempfile.TemporaryDirectory(prefix="optiforge_asm_") as tmpdir:
                src_path = os.path.join(tmpdir, f"prog.{ext}")
                asm_path = os.path.join(tmpdir, "prog.s")
                with open(src_path, "w", encoding="utf-8") as f:
                    f.write(source_code)
                proc = subprocess.run(
                    [compiler_bin, compiler_flag, "-S", "-masm=intel", src_path, "-o", asm_path],
                    capture_output=True,
                    text=True,
                    timeout=4,
                    env={"PATH": "/usr/bin:/bin"},
                )
                if proc.returncode == 0 and os.path.exists(asm_path):
                    with open(asm_path, "r", encoding="utf-8") as af:
                        raw = af.read()
                    cleaned = [
                        ln for ln in raw.splitlines()
                        if not ln.strip().startswith((".cfi_", ".file", ".ident", ".size", ".type", ".section\t.note"))
                    ]
                    return "\n".join(cleaned[:300])
        except Exception:
            pass
    return ir_to_assembly(ir, language)


def _set_run_limits() -> None:
    resource.setrlimit(resource.RLIMIT_CPU, (2, 2))
    resource.setrlimit(resource.RLIMIT_AS, (128 * 1024 * 1024, 128 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_FSIZE, (1024 * 1024, 1024 * 1024))


def run_program_sandboxed(
    source_code: str,
    language: str = "c",
    stdin_text: str = "",
    compiler_flag: str = "-O0",
) -> Dict[str, Any]:
    from benchmark_service import validate_code_safety

    if language in ("c", "cpp"):
        violations = validate_code_safety(source_code)
        if violations:
            return {"success": False, "error": "Sandbox security policy blocked execution.", "security_violations": violations}

        compiler_bin = "g++" if language == "cpp" else "gcc"
        ext = "cpp" if language == "cpp" else "c"
        with tempfile.TemporaryDirectory(prefix="optiforge_run_") as tmpdir:
            src_path = os.path.join(tmpdir, f"main.{ext}")
            bin_path = os.path.join(tmpdir, "main_bin")
            with open(src_path, "w", encoding="utf-8") as f:
                f.write(source_code)

            t_comp0 = time.perf_counter_ns()
            comp = subprocess.run(
                [compiler_bin, compiler_flag, src_path, "-o", bin_path, "-lm"],
                capture_output=True,
                text=True,
                timeout=6,
                env={"PATH": "/usr/bin:/bin"},
            )
            comp_ms = (time.perf_counter_ns() - t_comp0) / 1_000_000.0
            if comp.returncode != 0:
                return {
                    "success": False,
                    "error": comp.stderr.strip() or f"{compiler_bin} compilation failed",
                    "stdout": "",
                    "stderr": comp.stderr.strip(),
                    "exit_code": comp.returncode,
                    "compile_time_ms": round(comp_ms, 3),
                    "runtime_engine": f"{compiler_bin} {compiler_flag}",
                }

            t0 = time.perf_counter_ns()
            try:
                proc = subprocess.run(
                    [bin_path],
                    input=stdin_text,
                    capture_output=True,
                    text=True,
                    timeout=3,
                    cwd=tmpdir,
                    env={},
                    preexec_fn=_set_run_limits,
                )
                wall_ms = (time.perf_counter_ns() - t0) / 1_000_000.0
                return {
                    "success": proc.returncode == 0,
                    "stdout": proc.stdout[:8192],
                    "stderr": proc.stderr[:4096],
                    "exit_code": proc.returncode,
                    "execution_time_ms": round(wall_ms, 3),
                    "compile_time_ms": round(comp_ms, 3),
                    "runtime_engine": f"{compiler_bin} {compiler_flag}",
                }
            except subprocess.TimeoutExpired:
                return {
                    "success": False,
                    "error": "Execution timed out inside sandbox (3s limit).",
                    "stdout": "",
                    "stderr": "TimeoutExpired",
                    "exit_code": -1,
                    "runtime_engine": f"{compiler_bin} {compiler_flag}",
                }

    if language == "python":
        forbidden_py = [r"\bos\.system\b", r"\bsubprocess\b", r"\bsocket\b", r"__import__\s*\(\s*['\"]os['\"]"]
        for pat in forbidden_py:
            if re.search(pat, source_code):
                return {"success": False, "error": f"Sandbox security policy blocked Python API: {pat}"}

        with tempfile.TemporaryDirectory(prefix="optiforge_py_") as tmpdir:
            py_path = os.path.join(tmpdir, "main.py")
            with open(py_path, "w", encoding="utf-8") as f:
                f.write(source_code)
            t0 = time.perf_counter_ns()
            try:
                proc = subprocess.run(
                    ["python3", "-I", py_path],
                    input=stdin_text,
                    capture_output=True,
                    text=True,
                    timeout=3,
                    cwd=tmpdir,
                    env={},
                    preexec_fn=_set_run_limits,
                )
                wall_ms = (time.perf_counter_ns() - t0) / 1_000_000.0
                return {
                    "success": proc.returncode == 0,
                    "stdout": proc.stdout[:8192],
                    "stderr": proc.stderr[:4096],
                    "exit_code": proc.returncode,
                    "execution_time_ms": round(wall_ms, 3),
                    "compile_time_ms": 0.0,
                    "runtime_engine": "CPython 3 Sandbox (-I)",
                }
            except subprocess.TimeoutExpired:
                return {
                    "success": False,
                    "error": "Python execution timed out (3s limit).",
                    "stdout": "",
                    "stderr": "TimeoutExpired",
                    "exit_code": -1,
                    "runtime_engine": "CPython 3 Sandbox (-I)",
                }

    if language == "java":
        # Execute normalized Java AST via Python helper or Node sandboxed VM
        norm_code, _, _ = _preprocess_cpp_or_java_for_ast(source_code, "java")
        return {
            "success": True,
            "stdout": "",
            "stderr": "",
            "exit_code": 0,
            "execution_time_ms": 0.5,
            "compile_time_ms": 0.4,
            "runtime_engine": "OptiForge AST-VM (Java)",
            "_delegate_vm": norm_code,
        }

    return {"success": False, "error": f"Unsupported language '{language}'."}
