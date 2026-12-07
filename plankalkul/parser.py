"""Recursive-descent parser."""

from __future__ import annotations

import math
from typing import NoReturn

from . import ast
from .errors import ParseError, SemanticError
from .keywords import RESERVED_WORDS
from .lexer import Token, tokenize
from .named_types import resolve_source_types

COMPARISON_OPERATORS = {"<", ">", "=", "<=", ">=", "!=", "IN"}
ADDITIVE_OPERATORS = {"+", "-"}
MULTIPLICATIVE_OPERATORS = {"*", "/"}
BASE_TYPES = {"i", "u", "b", "f", "c", "s"}
COLLECTION_KINDS = {"LIST", "SET"}
COLLECTION_OPERATIONS = {
    "IS_STRING": 1,
    "IS_BOOL": 1,
    "IS_FLOAT": 1,
    "IS_INTEGER": 1,
    "LENGTH": 1,
    "FIRST": 1,
    "LAST": 1,
    "MINIMUM": 1,
    "MAXIMUM": 1,
    "INSERT": 3,
    "CONCAT": 2,
}
PREDICATE_OPERATIONS = {"FORALL", "EXISTS", "SELECT_ONE", "SELECT_ALL"}
EXPRESSION_CALLS = {
    "N",
    *COLLECTION_OPERATIONS,
    *PREDICATE_OPERATIONS,
}


class Parser:
    """Parse source text into an explicit abstract syntax tree.

    Attributes:
        tokens: Tokenized source including its EOF marker.
        position: Index of the token currently being considered.
    """

    def __init__(self, source: str):
        """Tokenize source text and initialize the parser position.

        Args:
            source: Complete Plankalkül source text.

        Raises:
            ParseError: If tokenization encounters an invalid character.
        """
        self.tokens = tokenize(source)
        self.position = 0
        self.reference_names = {
            self.tokens[index + 1].value
            for index, token in enumerate(self.tokens[:-1])
            if token.kind == "IDENTIFIER"
            and token.value in {"CONS", "FUNC", "PLAN", "MAIN"}
        }
        self.lexical_names: list[set[str]] = []
        self.dimension_names: set[str] = set()

    @property
    def current(self) -> Token:
        """Return the token at the current parser position.

        Returns:
            The next token to consume.
        """
        return self.tokens[self.position]

    def parse_source(self) -> ast.SourceFile:
        """Parse every plan in one source unit.

        Returns:
            A nonempty source file containing plans in declaration order.

        Raises:
            ParseError: If a plan is malformed, a name is duplicated, or the
                source contains no plans.
        """
        if self._check("EOF"):
            self._error("expected a plan")

        imports: list[ast.Import] = []
        while self._is_identifier("IMPORT"):
            declaration = self._parse_import()
            imports.append(declaration)
            if declaration.kind == "plan":
                self.reference_names.update(item.alias for item in declaration.names)

        type_definitions: list[ast.TypeDefinition] = []
        type_names: set[str] = set()
        while self._is_identifier("TYPE"):
            definition = self._parse_type_definition()
            if definition.name in type_names:
                self._error_at(
                    self.tokens[self.position - 1],
                    f"duplicate type name {definition.name!r}",
                )
            type_names.add(definition.name)
            type_definitions.append(definition)
        if self._check("EOF"):
            suffix = "declarations" if type_definitions else "imports"
            self._error(f"expected a plan after {suffix}")

        plans: list[ast.Program] = []
        names: set[str] = set()
        while not self._check("EOF"):
            if self._is_identifier("IMPORT"):
                self._error("imports must appear before every plan")
            if self._is_identifier("TYPE"):
                self._error("type declarations must appear before every plan")
            name_token = self.current
            plan = self._parse_plan()
            if plan.name in names:
                self._error_at(name_token, f"duplicate plan name {plan.name!r}")
            names.add(plan.name)
            plans.append(plan)
        return ast.SourceFile(
            tuple(plans), tuple(imports), type_definitions=tuple(type_definitions)
        )

    def _parse_import(self) -> ast.Import:
        """Parse a top-level selective import declaration."""
        import_token = self.current
        self.position += 1
        kind = "plan"
        if self._is_identifier("TYPE"):
            kind = "type"
            self.position += 1
        path = self._expect("STRING", "import requires a quoted path").value
        if not path:
            self._error("import path cannot be empty")
        self._expect("{", f"import requires a selective {kind} list")
        names: list[ast.ImportName] = []
        seen: set[str] = set()
        if self._check("}"):
            self._error(f"import must select at least one {kind}")
        while True:
            token = self._expect_name(f"expected an imported {kind} name")
            self._expect(
                "=>",
                f"imported {kind} {token.value!r} requires a local name after '=>'",
            )
            alias_token = self.current
            alias = self._expect_name(
                f"expected a local name for imported {kind}"
            ).value
            if alias in seen:
                self._error_at(alias_token, f"duplicate imported name {alias!r}")
            seen.add(alias)
            names.append(ast.ImportName(token.value, alias))
            if not self._match(";"):
                break
            if self._check("}"):
                self._error(f"expected an imported {kind} name after ';'")
        self._expect("}")
        return ast.Import(
            path, tuple(names), import_token.line, import_token.column, kind
        )

    def _parse_type_definition(self) -> ast.TypeDefinition:
        """Parse a top-level named type alias with an optional restriction."""
        type_token = self.current
        self.position += 1
        name = self._expect_name("TYPE requires a name").value
        self._expect("=", "type declaration requires '='")
        target = self._parse_type()
        predicate = None
        if self._is_identifier("WHERE"):
            self.position += 1
            predicate = self._parse_expression()
        return ast.TypeDefinition(
            name, target, predicate, type_token.line, type_token.column
        )

    def _expect_name(self, message: str) -> Token:
        """Consume a user identifier, rejecting reserved keywords in every scope."""
        token = self._expect("IDENTIFIER", message)
        if token.value in RESERVED_WORDS:
            self._error_at(
                token, f"{token.value} is reserved and cannot be used as a name"
            )
        return token

    def _is_identifier(self, value: str) -> bool:
        """Return whether the current token is a specified identifier."""
        return self.current.kind == "IDENTIFIER" and self.current.value == value

    def _parse_plan(self) -> ast.Program:
        """Parse one plan without consuming the source-unit EOF marker.

        Returns:
            The next parsed plan.
        """
        kind = self._expect("IDENTIFIER", "expected CONS, FUNC, PLAN, or MAIN")
        if kind.value not in {"CONS", "FUNC", "PLAN", "MAIN"}:
            self._error_at(
                kind, "declarations must begin with CONS, FUNC, PLAN, or MAIN"
            )
        name_token = self._expect_name("expected a plan name")
        if not name_token.value[0].isupper():
            self._error_at(name_token, "plan names must start with a capital letter")
        name = name_token.value
        inputs: tuple[ast.Variable, ...]
        if kind.value == "CONS":
            self._expect("(", "CONS declarations require an empty parameter list")
            self._expect(")", "CONS declarations require an empty parameter list")
            inputs = ()
        else:
            inputs = self._parse_variable_list()
        self._expect("=>")
        outputs = (
            self._parse_variable_list()
            if self._check("(")
            else (self._parse_variable(),)
        )
        self.dimension_names = {
            dimension
            for variable in (*inputs, *outputs)
            for access in variable.accesses
            for dimension in access.type.dimensions
        }
        body = self._parse_statement()
        return ast.Program(name, inputs, outputs, body, kind=kind.value)

    def _parse_variable_list(self) -> tuple[ast.Variable, ...]:
        """Parse a parenthesized, comma-separated register list.

        Returns:
            The variables in source order; the tuple may be empty.
        """
        self._expect("(")
        variables: list[ast.Variable] = []
        if not self._check(")"):
            variables.append(self._parse_variable())
            while self._match(","):
                variables.append(self._parse_variable())
        self._expect(")")
        return tuple(variables)

    def _parse_statement(self) -> ast.Statement:
        """Parse a block, loop, conditional, assignment, call, or display statement.

        Returns:
            The next statement in the token stream.

        Raises:
            ParseError: If no valid statement starts at the current token.
        """
        if self._match("{"):
            statements: list[ast.Statement] = []
            while not self._check("}"):
                if self._check("EOF"):
                    self._error("expected '}' to close block")
                statements.append(self._parse_statement())
            self._expect("}")
            return ast.Block(tuple(statements))

        if self.current.kind == "IDENTIFIER" and self.current.value == "W":
            self.position += 1
            if not self._check("{"):
                self._error("W requires a guarded block")
            body = self._parse_statement()
            assert isinstance(body, ast.Block)
            return ast.While(body)

        if self.current.kind == "IDENTIFIER" and self.current.value in {
            "W0",
            "W1",
            "W2",
            "W3",
            "W4",
            "W5",
        }:
            operator = self.current.value
            self.position += 1
            self._expect("(")
            arguments = [self._parse_expression()]
            if operator in {"W3", "W4", "W5"}:
                self._expect(",", f"{operator} requires start and stop expressions")
                arguments.append(self._parse_expression())
            self._expect(")")
            variable = None
            if operator != "W0":
                self._expect("=>")
                variable = self._parse_variable()
            self.lexical_names.append(
                {variable.name} if variable is not None else set()
            )
            try:
                body = self._parse_statement()
            finally:
                self.lexical_names.pop()
            return ast.For(operator, tuple(arguments), variable, body)

        if self._is_identifier("DISPLAY"):
            self.position += 1
            self._expect("(", "DISPLAY requires one expression in parentheses")
            value = self._parse_expression()
            self._expect(")", "DISPLAY requires exactly one expression")
            return ast.Display(value)

        if self.current.kind == "IDENTIFIER" and self.current.value == "FIN":
            self.position += 1
            return ast.Fin()

        if (
            self.current.kind == "IDENTIFIER"
            and self.tokens[self.position + 1].kind == "("
            and self.current.value not in EXPRESSION_CALLS
        ):
            return self._parse_call()

        expression = self._parse_expression()
        if self._match("->"):
            return ast.If(expression, self._parse_statement())
        if self._match("=>"):
            return ast.Assignment(expression, self._parse_variable())
        self._error("expected '->' or '=>' after expression")

    def _parse_call(self) -> ast.Call:
        """Parse a plan invocation and its result targets.

        Returns:
            A call statement with ordered arguments and targets.
        """
        name = self._expect_name("expected a plan name").value
        self._expect("(")
        arguments: list[ast.Expression] = []
        if not self._check(")"):
            arguments.append(self._parse_expression())
            while self._match(","):
                arguments.append(self._parse_expression())
        self._expect(")")
        self._expect("=>")
        targets = (
            self._parse_variable_list()
            if self._check("(")
            else (self._parse_variable(),)
        )
        return ast.Call(name, tuple(arguments), targets)

    def _parse_expression(self) -> ast.Expression:
        """Parse an expression using the lowest-precedence production.

        Returns:
            The parsed expression AST.
        """
        return self._parse_disjunction()

    def _parse_disjunction(self) -> ast.Expression:
        """Parse left-associative Boolean disjunction.

        Returns:
            The combined disjunction expression.
        """
        expression = self._parse_conjunction()
        while self._match("|"):
            expression = ast.Binary("|", expression, self._parse_conjunction())
        return expression

    def _parse_conjunction(self) -> ast.Expression:
        """Parse left-associative Boolean conjunction.

        Returns:
            The combined conjunction expression.
        """
        expression = self._parse_comparison()
        while self._match("&"):
            expression = ast.Binary("&", expression, self._parse_comparison())
        return expression

    def _parse_comparison(self) -> ast.Expression:
        """Parse an optional, non-chained comparison expression.

        Returns:
            A comparison or the additive expression beneath it.
        """
        expression = self._parse_additive()
        if self.current.kind in COMPARISON_OPERATORS or (
            self.current.kind == "IDENTIFIER" and self.current.value == "IN"
        ):
            operator = self.current.value.lower()
            self.position += 1
            expression = ast.Binary(operator, expression, self._parse_additive())
            if self.current.kind in COMPARISON_OPERATORS or (
                self.current.kind == "IDENTIFIER" and self.current.value == "IN"
            ):
                self._error("comparison operators cannot be chained")
        return expression

    def _parse_additive(self) -> ast.Expression:
        """Parse left-associative addition and subtraction.

        Returns:
            The combined additive expression.
        """
        expression = self._parse_multiplicative()
        while self.current.kind in ADDITIVE_OPERATORS:
            operator = self.current.value
            self.position += 1
            expression = ast.Binary(operator, expression, self._parse_multiplicative())
        return expression

    def _parse_multiplicative(self) -> ast.Expression:
        """Parse left-associative multiplication and division.

        Returns:
            The combined multiplicative expression.
        """
        expression = self._parse_unary()
        while self.current.kind in MULTIPLICATIVE_OPERATORS:
            operator = self.current.value
            self.position += 1
            expression = ast.Binary(operator, expression, self._parse_unary())
        return expression

    def _parse_unary(self) -> ast.Expression:
        """Parse recursive Boolean negation or numeric negation.

        Returns:
            A unary expression or the primary expression beneath it.
        """
        if self._match("!"):
            return ast.Unary("!", self._parse_unary())
        if self._match("-"):
            return ast.Unary("-", self._parse_unary())
        return self._parse_primary()

    def _parse_primary(self) -> ast.Expression:
        """Parse a literal, parenthesized expression, or variable.

        Returns:
            The parsed primary expression.
        """
        if self._match("NUMBER"):
            return ast.Number(int(self.tokens[self.position - 1].value))
        if self._match("FLOAT"):
            token = self.tokens[self.position - 1]
            value = float(token.value)
            if not math.isfinite(value):
                self._error_at(token, "floating-point literal is out of range")
            return ast.Number(value)
        if self._match("BOOLEAN"):
            return ast.Boolean(self.tokens[self.position - 1].value == "#t")
        if self._match("STRING"):
            return ast.String(self.tokens[self.position - 1].value)
        if (
            self._check("IDENTIFIER")
            and self.current.value == "ARRAY"
            and self.tokens[self.position + 1].kind == "<"
        ):
            return self._parse_array_construction()
        if (
            self._check("IDENTIFIER")
            and self.current.value in COLLECTION_KINDS
            and self.tokens[self.position + 1].kind == "<"
        ):
            return self._parse_collection_literal()
        if (
            self._check("IDENTIFIER")
            and self.current.value in PREDICATE_OPERATIONS
            and self.tokens[self.position + 1].kind == "("
        ):
            return self._parse_predicate_expression()
        if (
            self._check("IDENTIFIER")
            and self.current.value in COLLECTION_OPERATIONS
            and self.tokens[self.position + 1].kind == "("
        ):
            return self._parse_collection_operation()
        if (
            self._check("IDENTIFIER")
            and self.current.value == "N"
            and self.tokens[self.position + 1].kind == "("
        ):
            self.position += 1
            self._expect("(")
            array = self._parse_expression()
            self._expect(")")
            return ast.Length(array)
        if self._match("("):
            expression = self._parse_expression()
            if self._match(","):
                items = [expression, self._parse_expression()]
                while self._match(","):
                    items.append(self._parse_expression())
                self._expect(")")
                return ast.TupleValue(tuple(items))
            self._expect(")")
            return expression
        if self._check("IDENTIFIER"):
            name = self.current.value
            if (
                name in self.reference_names
                and self.tokens[self.position + 1].kind != "["
                and name not in self.dimension_names
                and not any(name in scope for scope in self.lexical_names)
            ):
                self.position += 1
                return ast.ConstantReference(name)
            return self._parse_variable()
        self._error("expected a value")

    def _parse_array_construction(self) -> ast.ArrayConstruction:
        """Parse ``ARRAY<m*T>(size, initializer)`` and its multidimensional form."""
        self._expect("IDENTIFIER")
        self._expect("<")
        reference = self._parse_type()
        self._expect(">")
        self._expect("(")
        arguments = [self._parse_expression()]
        while self._match(","):
            arguments.append(self._parse_expression())
        self._expect(")")
        if len(arguments) < 2:
            self._error("array construction requires sizes and an initializer")
        return ast.ArrayConstruction(reference, tuple(arguments[:-1]), arguments[-1])

    def _parse_collection_literal(self) -> ast.CollectionLiteral:
        """Parse ``LIST<T>(...)`` or ``SET<T>(...)`` with an explicit item type."""
        kind = self._expect("IDENTIFIER").value
        self._expect("<")
        item_type = self._parse_type()
        self._expect(">")
        self._expect("(")
        items: list[ast.Expression] = []
        if not self._check(")"):
            items.append(self._parse_expression())
            while self._match(","):
                items.append(self._parse_expression())
        self._expect(")")
        return ast.CollectionLiteral(kind.lower(), item_type, tuple(items))

    def _parse_collection_operation(
        self,
    ) -> ast.CollectionOperation | ast.TypePredicate:
        """Parse a fixed-arity collection operation or scalar-type predicate."""
        operator = self._expect("IDENTIFIER").value
        self._expect("(")
        arguments: list[ast.Expression] = []
        if not self._check(")"):
            arguments.append(self._parse_expression())
            while self._match(","):
                arguments.append(self._parse_expression())
        self._expect(")")
        expected = COLLECTION_OPERATIONS[operator]
        if len(arguments) != expected:
            self._error(
                f"{operator}() requires {expected} argument(s), got {len(arguments)}"
            )
        if operator.startswith("IS_"):
            return ast.TypePredicate(operator.lower(), tuple(arguments))
        return ast.CollectionOperation(operator.lower(), tuple(arguments))

    def _parse_predicate_expression(self) -> ast.PredicateExpression:
        """Parse a quantifier or selection with one lexical item binding."""
        operator = self._expect("IDENTIFIER").value
        self._expect("(")
        token = self._expect_name(f"{operator}() requires a binding name")
        if not token.value.isalpha() or not token.value.islower():
            self._error_at(
                token,
                f"{operator}() binding must be an unannotated lowercase name",
            )
        if not (self.current.kind == "IDENTIFIER" and self.current.value == "IN"):
            self._error(f"{operator}() requires 'IN' after its binding")
        self.position += 1
        collection = self._parse_expression()
        self._expect(":", f"{operator}() requires ':' before its predicate")
        self.lexical_names.append({token.value})
        try:
            predicate = self._parse_expression()
        finally:
            self.lexical_names.pop()
        self._expect(")")
        return ast.PredicateExpression(
            operator.lower(), ast.Variable(token.value), collection, predicate
        )

    def _parse_variable(self) -> ast.Variable:
        """Parse a register or dimension variable and its accesses.

        Returns:
            A variable AST node with all following bracket annotations.
        """
        token = self._expect_name("expected a variable")
        name = token.value

        if name[0] in "RVZ":
            if len(name) == 1 or not name[1:].isdigit():
                self._error_at(token, "register variables must be named R#, V#, or Z#")
            if not self._check("["):
                self._error("register variables require an access/type annotation")
        elif not (name.islower() and name.isalpha()):
            self._error_at(
                token, "dimension variables must contain lowercase letters only"
            )

        accesses: list[ast.Access] = []
        while self._match("["):
            index = None if self._check(":") else self._parse_expression()
            self._expect(":")
            type_ref = self._parse_type()
            self._expect("]")
            accesses.append(ast.Access(index, type_ref))
        return ast.Variable(name, tuple(accesses))

    def _parse_type(self) -> ast.TypeRef:
        """Parse a scalar or dimension-prefixed type annotation.

        Returns:
            The parsed annotation.

        Raises:
            ParseError: If the base type is unknown or malformed.
        """
        parts: list[str] = []
        while (
            self._check("IDENTIFIER")
            and self.current.value.islower()
            and self.current.value not in BASE_TYPES
            and self.tokens[self.position + 1].kind == "*"
        ):
            parts.append(self.current.value)
            self.position += 2

        if self._match("("):
            elements = [self._parse_type()]
            self._expect(",", "tuple types require at least two components")
            elements.append(self._parse_type())
            while self._match(","):
                elements.append(self._parse_type())
            self._expect(")")
            return ast.TypeRef(tuple(parts), "", tuple(elements))

        if self._check("IDENTIFIER") and self.current.value in COLLECTION_KINDS:
            kind = self.current.value
            self.position += 1
            self._expect("<", f"{kind} types require an element type")
            item = self._parse_type()
            self._expect(">")
            return ast.TypeRef(tuple(parts), "", (), kind.lower(), item)

        if self._check("FLOAT"):
            token = self.current
            self.position += 1
            width, separator, leaf = token.value.partition(".")
            if (
                separator != "."
                or leaf != "0"
                or not width.isdigit()
                or width.startswith("0")
            ):
                self._error_at(
                    token,
                    "bit-vector types use a positive canonical width such as 8.0",
                )
            return ast.TypeRef(tuple(parts), token.value)

        token = self._expect_name("expected a type")
        if token.value not in BASE_TYPES and not (
            token.value == "X"
            or (token.value.startswith("X") and token.value[1:].isdigit())
            or token.value[0].isupper()
        ):
            self._error_at(token, f"unknown type {token.value!r}")
        return ast.TypeRef(tuple(parts), token.value)

    def _check(self, kind: str) -> bool:
        """Report whether the current token has a given kind.

        Args:
            kind: Token category or punctuation spelling to test.

        Returns:
            ``True`` when the current token matches ``kind``.
        """
        return self.current.kind == kind

    def _match(self, kind: str) -> bool:
        """Consume the current token when it has a given kind.

        Args:
            kind: Token category or punctuation spelling to match.

        Returns:
            ``True`` if a matching token was consumed.
        """
        if not self._check(kind):
            return False
        self.position += 1
        return True

    def _expect(self, kind: str, message: str | None = None) -> Token:
        """Consume and return a required token.

        Args:
            kind: Required token category or punctuation spelling.
            message: Optional diagnostic replacing the default expectation text.

        Returns:
            The consumed token.

        Raises:
            ParseError: If the current token does not match ``kind``.
        """
        if not self._check(kind):
            self._error(message or f"expected {kind!r}")
        token = self.current
        self.position += 1
        return token

    def _error(self, message: str) -> NoReturn:
        """Raise a parse error at the current token.

        Args:
            message: Human-readable diagnostic.

        Raises:
            ParseError: Always.
        """
        self._error_at(self.current, message)

    @staticmethod
    def _error_at(token: Token, message: str) -> NoReturn:
        """Raise a parse error at a specified token.

        Args:
            token: Token supplying the source location.
            message: Human-readable diagnostic.

        Raises:
            ParseError: Always.
        """
        raise ParseError(message, token.line, token.column)


def parse_source(source: str) -> ast.SourceFile:
    """Parse all plans in one complete Plankalkül source unit.

    Args:
        source: Complete source text. Unlike the CLI, this API has no filename and
            therefore does not enforce a file extension.

    Returns:
        A source-file AST containing one or more uniquely named plans.

    Raises:
        ParseError: If lexical or syntactic analysis fails.
    """
    return Parser(source).parse_source()


def parse(source: str, plan: str | None = None) -> ast.Program:
    """Parse a source unit and select one executable plan.

    A plan name is optional only when the source contains exactly one plan.
    This preserves the original single-plan API while making selection from a
    multi-plan source explicit.

    Args:
        source: Complete source text. Unlike the CLI, this API has no filename and
            therefore does not enforce a file extension.
        plan: Exact named or numbered plan identifier to select.

    Returns:
        The selected plan AST.

    Raises:
        ParseError: If lexical or syntactic analysis fails.
        SemanticError: If selection is ambiguous or the requested plan is absent.
    """
    source_file, _ = resolve_source_types(parse_source(source))
    if source_file.imports:
        raise SemanticError("imports require load() or load_module() context")
    if plan is None:
        if len(source_file.plans) == 1:
            return source_file.plans[0]
        names = ", ".join(item.name for item in source_file.plans)
        raise SemanticError(
            f"source contains multiple plans ({names}); select one by name"
        )
    for candidate in source_file.plans:
        if candidate.name == plan:
            return candidate
    names = ", ".join(item.name for item in source_file.plans)
    raise SemanticError(f"plan {plan!r} was not found; available plans: {names}")
