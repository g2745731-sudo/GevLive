"""Strict lexical contract for Calculator-only approved session.
This contains no arithmetic evaluator, UIA, input, shell or network.
"""
import re
EXPR_CHARS=48
CONSENT_SECONDS=120.
REQUEST_SECONDS=12.
RESULT_RE=re.compile(r'-?[0-9]{1,40}(?:[.,][0-9]{1,40})?(?:[eE][+-]?[0-9]{1,4})?')
# No Unicode digits, implicit operands, decimals, parentheses, whitespace, scientific
# notation, keywords or control sequences in requests. 1..5 binary operations.
_EXPR=re.compile(r'[0-9]{1,8}(?:[+\-*/][0-9]{1,8}){1,5}=?')
TRANS=str.maketrans({'−':'-','×':'*','÷':'/'})
def normalize_expression(expression):
    if not isinstance(expression,str) or not 3<=len(expression)<=EXPR_CHARS:
        raise ValueError('Invalid arithmetic expression')
    expression=expression.translate(TRANS)
    if not _EXPR.fullmatch(expression):raise ValueError('Invalid arithmetic expression')
    out=expression.rstrip('=')+'='
    if len(out)>EXPR_CHARS:raise ValueError('Invalid arithmetic expression')
    return out
def normalize_result(value):
    if not isinstance(value,str) or len(value)>90:
        raise ValueError('Invalid numeric result')
    s=value.replace('−','-')
    if not RESULT_RE.fullmatch(s):raise ValueError('Invalid numeric result')
    return s.replace(',','.')
