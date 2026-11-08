"""
tools/calculate.py

Safe arithmetic evaluation. Does NOT use eval() — walks a restricted AST so
Verna can't be tricked into running arbitrary code through a "math" prompt.
"""

import ast
import math
import operator

SCHEMA = {
    "type": "function",
    "function": {
        "name": "calculate",
        "description": (
            "Evaluate a math expression and return the numeric result. "
            "Supports + - * / // % **, parentheses, pi/e/tau and math functions "
            "such as sqrt, sin, cos, log, log10, exp, floor, ceil, radians, degrees, abs and round. ONLY use this for "
            "actual arithmetic with numbers — never for definitions, "
            "conversions of terms/acronyms, or general questions (use "
            "web_search for those). Expressions and exponent sizes are bounded "
            "to prevent excessive computation."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "expression": {
                    "type": "string",
                    "description": "A math expression, e.g. '(12 + 8) * 3 / 2'",
                }
            },
            "required": ["expression"],
        },
    },
}

_ALLOWED_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}

MAX_EXPRESSION_CHARS = 512
MAX_INTEGER_BITS = 16_384
MAX_POWER_EXPONENT = 1_000
_FUNCTIONS = {name: getattr(math, name) for name in (
    "sqrt", "cbrt", "sin", "cos", "tan", "asin", "acos", "atan", "atan2",
    "sinh", "cosh", "tanh", "log", "log2", "log10", "exp", "floor", "ceil",
    "trunc", "degrees", "radians", "hypot", "fabs", "copysign") if hasattr(math, name)}
_FUNCTIONS.update(abs=abs, round=round, min=min, max=max)
_CONSTANTS = {"pi": math.pi, "e": math.e, "tau": math.tau}


def _validar_resultado(valor):
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        raise ValueError("only real numeric results are allowed")
    if isinstance(valor, int) and valor.bit_length() > MAX_INTEGER_BITS:
        raise ValueError("result is too large")
    if isinstance(valor, float) and not math.isfinite(valor):
        raise ValueError("result is not finite")
    return valor


def _eval_node(node):
    if isinstance(node, ast.Name) and node.id in _CONSTANTS:
        return _CONSTANTS[node.id]
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        if node.func.id not in _FUNCTIONS or node.keywords or len(node.args) > 10:
            raise ValueError("unsupported math function or arguments")
        return _validar_resultado(_FUNCTIONS[node.func.id](*[_eval_node(arg) for arg in node.args]))
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return _validar_resultado(node.value)
        raise ValueError("only numeric constants are allowed")

    if isinstance(node, ast.BinOp):
        op_type = type(node.op)
        if op_type not in _ALLOWED_OPS:
            raise ValueError(f"operator {op_type.__name__} not allowed")
        esquerda = _eval_node(node.left)
        direita = _eval_node(node.right)
        if op_type is ast.Pow:
            if abs(direita) > MAX_POWER_EXPONENT:
                raise ValueError(f"exponent is limited to ±{MAX_POWER_EXPONENT}")
            if isinstance(esquerda, int) and isinstance(direita, int) and direita >= 0:
                if esquerda.bit_length() * direita > MAX_INTEGER_BITS:
                    raise ValueError("result is too large")
        return _validar_resultado(_ALLOWED_OPS[op_type](esquerda, direita))

    if isinstance(node, ast.UnaryOp):
        op_type = type(node.op)
        if op_type not in _ALLOWED_OPS:
            raise ValueError(f"operator {op_type.__name__} not allowed")
        return _validar_resultado(_ALLOWED_OPS[op_type](_eval_node(node.operand)))

    raise ValueError(f"expression contains disallowed syntax: {type(node).__name__}")


def run(args: dict) -> str:
    expr = str(args.get("expression", "")).strip()
    if not expr:
        return "Error: no expression provided"
    if len(expr) > MAX_EXPRESSION_CHARS:
        return f"Error: expression is too long (limit {MAX_EXPRESSION_CHARS} characters)"

    try:
        tree = ast.parse(expr, mode="eval")
        result = _eval_node(tree.body)
    except ZeroDivisionError:
        return "Error: division by zero"
    except Exception as e:
        return f"Error: could not evaluate expression ({e})"

    if isinstance(result, float) and result.is_integer():
        result = int(result)

    return str(result)
