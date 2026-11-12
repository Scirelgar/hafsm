"""Identify functional processes using source syntax, without importing code."""

import ast
import builtins
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from qosmic._scope import discover_files, parse_files
from qosmic.models import (
    AnalysisResult,
    CallEvidence,
    FunctionalProcess,
    SourceLocation,
    UnresolvedCall,
)

_BUILTIN_CALLABLES = {name for name, value in vars(builtins).items() if callable(value)}
# Reviewed constructor provenance, not a claim that external members are verified.
# https://quantum.cloud.ibm.com/docs/en/api/qiskit/qiskit.circuit.QuantumCircuit
_EXTERNAL_CONSTRUCTORS = frozenset(
    {"qiskit.QuantumCircuit", "qiskit.circuit.QuantumCircuit"}
)


@dataclass(eq=False)
class _Scope:
    path: Path
    name: str
    kind: str
    parent: _Scope | None = None
    bindings: dict[str, list[_Binding]] = field(
        default_factory=lambda: defaultdict(list)
    )
    declarations: set[str] = field(default_factory=set)
    nonlocals: set[str] = field(default_factory=set)
    imported_modules: dict[str, list[_Binding]] = field(
        default_factory=lambda: defaultdict(list)
    )
    wildcard_import: bool = False
    node: ast.AST | None = None


@dataclass(frozen=True)
class _Origin:
    scope: _Scope
    node: ast.AST
    unconditional: bool


@dataclass(frozen=True)
class _Use:
    scope: _Scope
    node: ast.expr
    inference: bool = False


@dataclass(frozen=True)
class _Binding:
    kind: str
    target: str = ""
    scope: _Scope | None = None
    level: int = 0
    module: str = ""
    value: ast.Call | None = None
    # Locations must not change equality/deduplication of repeated imports.
    origin: _Origin | None = field(default=None, compare=False)


@dataclass(frozen=True)
class _Call:
    scope: _Scope
    target: ast.expr
    evidence: CallEvidence


def _location(path: Path, node: ast.AST) -> SourceLocation:
    return SourceLocation(path, node.lineno, node.col_offset)


class _Collector(ast.NodeVisitor):
    """Collect definitions, lexical bindings, and pending call evidence."""

    def __init__(self, path: Path, source: str) -> None:
        self.source = source
        self.scope = _Scope(path, "<module>", "module")
        self.module = self.scope
        self.scopes = [self.scope]
        self.processes: dict[str, FunctionalProcess] = {}
        self.calls: list[_Call] = []
        self.receivers: list[tuple[_Scope, str, _Scope, list[ast.expr]]] = []
        self.nodes: list[ast.AST] = []

    def visit(self, node: ast.AST) -> None:
        self.nodes.append(node)
        try:
            super().visit(node)
        finally:
            self.nodes.pop()

    def visit_Module(self, node: ast.Module) -> None:
        self.module.node = node
        self.generic_visit(node)

    def invalidate_enclosing_writes(self) -> None:
        for scope in self.scopes:
            for name in scope.declarations & scope.bindings.keys():
                target = self.module
                if name in scope.nonlocals:
                    target = scope.parent
                    while target is not None:
                        if (
                            target.kind == "function"
                            and name in target.bindings
                            and name not in target.declarations
                        ):
                            break
                        target = target.parent
                if target is not None:
                    target.bindings[name].append(
                        _Binding("unknown", "Enclosing binding may be mutated")
                    )

    def _bind(self, name: str, binding: _Binding) -> None:
        origin = _Origin(
            self.scope,
            self.nodes[-1],
            len(self.nodes) > 1 and self.nodes[-2] is self.scope.node,
        )
        self.scope.bindings[name].append(replace(binding, origin=origin))

    def _child_scope(self, name: str, kind: str, node: ast.AST) -> _Scope:
        qualified = name if self.scope.kind == "module" else f"{self.scope.name}.{name}"
        child = _Scope(self.scope.path, qualified, kind, self.scope, node=node)
        self.scopes.append(child)
        return child

    def _record(self, target: ast.expr, node: ast.expr, kind: str = "call") -> None:
        self.calls.append(
            _Call(
                self.scope,
                target,
                CallEvidence(
                    _location(self.scope.path, node),
                    ast.get_source_segment(self.source, node) or ast.unparse(node),
                    self.scope.name,
                    kind,
                ),
            )
        )

    def _decorators(self, decorators: list[ast.expr]) -> None:
        for decorator in decorators:
            if isinstance(decorator, ast.Call):
                self._record(decorator.func, decorator, "decorator")
                # The outer call was recorded above; nested expressions are ordinary calls.
                self.generic_visit(decorator)
            else:
                self._record(decorator, decorator, "decorator")
                self.visit(decorator)

    def _defaults(self, arguments: ast.arguments) -> None:
        for default in [*arguments.defaults, *arguments.kw_defaults]:
            if default is not None:
                self.visit(default)

    def _parameters(self, arguments: ast.arguments) -> None:
        parameters = [
            *arguments.posonlyargs,
            *arguments.args,
            *arguments.kwonlyargs,
        ]
        if arguments.vararg:
            parameters.append(arguments.vararg)
        if arguments.kwarg:
            parameters.append(arguments.kwarg)
        for parameter in parameters:
            self._bind(
                parameter.arg, _Binding("unknown", "Parameter target is unknown")
            )

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self._decorators(node.decorator_list)
        self._defaults(node.args)
        child = self._child_scope(node.name, "function", node)
        location = _location(self.scope.path, node)
        identity = f"implemented:{location.path}:{location.line}:{location.column}"
        self.processes[identity] = FunctionalProcess(
            identity, child.name, "implemented", location, (), True
        )
        self._bind(node.name, _Binding("implemented", identity))
        enclosing = self.scope
        self.scope = child
        self._parameters(node.args)
        positional = [*node.args.posonlyargs, *node.args.args]
        if enclosing.kind == "class" and positional:
            receiver = positional[0].arg
            if receiver in {"self", "cls"}:
                self.receivers.append((child, receiver, enclosing, node.decorator_list))
        for statement in node.body:
            self.visit(statement)
        self.scope = enclosing

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._decorators(node.decorator_list)
        for expression in [*node.bases, *(item.value for item in node.keywords)]:
            self.visit(expression)
        child = self._child_scope(node.name, "class", node)
        self._bind(node.name, _Binding("class", scope=child))
        enclosing, self.scope = self.scope, child
        for statement in node.body:
            self.visit(statement)
        self.scope = enclosing

    def visit_Lambda(self, node: ast.Lambda) -> None:
        self._defaults(node.args)
        child = self._child_scope(
            f"<lambda@{node.lineno}:{node.col_offset}>", "function", node
        )
        enclosing, self.scope = self.scope, child
        self._parameters(node.args)
        self.visit(node.body)
        self.scope = enclosing

    def visit_Call(self, node: ast.Call) -> None:
        if not isinstance(node.func, ast.Lambda):
            self._record(node.func, node)
        self.generic_visit(node)

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            name = alias.asname or alias.name.split(".")[0]
            target = alias.name if alias.asname else name
            self._bind(name, _Binding("import", target, self.scope))
            self.scope.imported_modules[alias.name].append(
                self.scope.bindings[name][-1]
            )

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        for alias in node.names:
            if alias.name == "*":
                self.scope.wildcard_import = True
            else:
                target = ".".join(part for part in (node.module, alias.name) if part)
                self._bind(
                    alias.asname or alias.name,
                    _Binding(
                        "import", target, self.scope, node.level, node.module or ""
                    ),
                )

    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, (ast.Store, ast.Del)):
            self._bind(
                node.id, _Binding("unknown", "Assignment or deletion obscures target")
            )

    def _assignment(self, target: ast.expr, value: ast.expr | None) -> None:
        if (
            isinstance(target, ast.Name)
            and isinstance(value, ast.Call)
            and self.scope.kind in {"module", "function"}
            and self.nodes[-2] is self.scope.node
        ):
            self._bind(
                target.id, _Binding("construction", scope=self.scope, value=value)
            )
        else:
            self.visit(target)
        if value is not None:
            self.visit(value)

    def visit_Assign(self, node: ast.Assign) -> None:
        if len(node.targets) == 1:
            self._assignment(node.targets[0], node.value)
        else:
            self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self._assignment(node.target, node.value)

    def visit_TypeAlias(self, node: ast.TypeAlias) -> None:
        # Alias values and type parameters are lazy annotation expressions.
        self.visit(node.name)

    def visit_Global(self, node: ast.Global | ast.Nonlocal) -> None:
        self.scope.declarations.update(node.names)

    def visit_Nonlocal(self, node: ast.Nonlocal) -> None:
        self.scope.declarations.update(node.names)
        self.scope.nonlocals.update(node.names)

    def visit_NamedExpr(self, node: ast.NamedExpr) -> None:
        self.visit(node.value)
        enclosing = self.scope
        while self.scope.kind == "comprehension":
            self.scope = self.scope.parent
        self.visit(node.target)
        self.scope = enclosing

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        if node.name:
            self._bind(
                node.name, _Binding("unknown", "Exception binding obscures target")
            )
        self.generic_visit(node)

    def visit_MatchAs(self, node: ast.MatchAs) -> None:
        if node.name:
            self._bind(
                node.name, _Binding("unknown", "Pattern binding obscures target")
            )
        self.generic_visit(node)

    visit_MatchStar = visit_MatchAs

    def visit_MatchMapping(self, node: ast.MatchMapping) -> None:
        if node.rest:
            self._bind(
                node.rest, _Binding("unknown", "Pattern binding obscures target")
            )
        self.generic_visit(node)

    def _comprehension(
        self, node: ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp
    ) -> None:
        self.visit(node.generators[0].iter)
        child = self._child_scope(
            f"<comprehension@{node.lineno}:{node.col_offset}>", "comprehension", node
        )
        enclosing, self.scope = self.scope, child
        for index, generator in enumerate(node.generators):
            if index:
                self.visit(generator.iter)
            self.visit(generator.target)
            for condition in generator.ifs:
                self.visit(condition)
        if isinstance(node, ast.DictComp):
            self.visit(node.key)
            self.visit(node.value)
        else:
            self.visit(node.elt)
        self.scope = enclosing

    visit_ListComp = _comprehension
    visit_SetComp = _comprehension
    visit_DictComp = _comprehension
    visit_GeneratorExp = _comprehension


class _Resolver:
    """Resolve references only against lexical bindings and selected modules."""

    def __init__(self, modules: dict[Path, _Scope]) -> None:
        self.modules = modules
        self.index: dict[str, list[_Scope]] = defaultdict(list)
        for path, module in modules.items():
            parts = [path.stem] if path.stem != "__init__" else []
            if parts:
                self.index[".".join(parts)].append(module)
            for parent in path.parents:
                if not parent.name.isidentifier():
                    break
                parts.insert(0, parent.name)
                self.index[".".join(parts)].append(module)

    def _lookup(self, scope: _Scope, name: str, use: _Use | None = None) -> _Binding:
        current = scope
        while current is not None:
            if name in current.declarations:
                return _Binding(
                    "unknown", "Global or nonlocal binding requires data flow"
                )
            if current.wildcard_import:
                return _Binding(
                    "unknown", "Wildcard import may supply or shadow this name"
                )
            bindings = self._bindings(current, name, use)
            if len(bindings) > 1:
                return _Binding("unknown", "Name has multiple bindings")
            if bindings:
                return bindings[0]
            current = current.parent
            while current is not None and current.kind == "class":
                current = current.parent
        if name in _BUILTIN_CALLABLES:
            return _Binding("builtin", name)
        return _Binding("unknown", "No unambiguous source binding")

    def _available(self, binding: _Binding, use: _Use) -> bool:
        origin = binding.origin
        if origin is None:
            return True
        if not origin.unconditional:
            return False
        current, boundary = use.scope, use.node
        while current is not origin.scope:
            if current.parent is None:
                # A selected module reached through an import has its own positions.
                return True
            boundary = current.node
            current = current.parent
        return (origin.node.end_lineno, origin.node.end_col_offset) <= (
            boundary.lineno,
            boundary.col_offset,
        )

    def _bindings(
        self, scope: _Scope, name: str, use: _Use | None = None
    ) -> list[_Binding]:
        bindings = []
        for binding in scope.bindings.get(name, []):
            if binding.kind != "import" or binding not in bindings:
                bindings.append(binding)
            elif use is not None and use.inference and self._available(binding, use):
                # Prefer an unconditional, preceding occurrence of the same import.
                bindings[bindings.index(binding)] = binding
        return bindings

    def _member(self, scope: _Scope, name: str, use: _Use | None = None) -> _Binding:
        if scope.wildcard_import:
            return _Binding("unknown", "Wildcard import may supply or shadow this name")
        bindings = self._bindings(scope, name, use)
        if name in scope.declarations or len(bindings) != 1:
            return _Binding("unknown", "Member is absent or has ambiguous bindings")
        return bindings[0]

    def _import(
        self,
        binding: _Binding,
        attributes: list[str],
        seen: frozenset,
        use: _Use | None = None,
    ) -> _Binding:
        parts = binding.target.split(".") + attributes
        if binding.level:
            base = binding.scope.path.parent
            for _ in range(binding.level - 1):
                base = base.parent
            for length in range(len(parts), -1, -1):
                candidate = base.joinpath(*parts[:length])
                matches = [
                    self.modules[path]
                    for path in (
                        candidate.with_suffix(".py"),
                        candidate / "__init__.py",
                    )
                    if path in self.modules
                ]
                if matches:
                    if (
                        len(matches) == 1
                        and matches[0].path.stem == "__init__"
                        and len(parts) - length > 1
                        and parts[length] not in matches[0].bindings
                        and not matches[0].wildcard_import
                    ):
                        break
                    return self._module_target(matches, parts[length:], seen, use)
            package = []
            directory = binding.scope.path.parent
            while directory / "__init__.py" in self.modules:
                package.insert(0, directory.name)
                directory = directory.parent
            if len(package) < binding.level:
                return _Binding(
                    "unknown", "Relative import lacks selected package context"
                )
            package = package[: len(package) - binding.level + 1]
            normalized = ".".join(package + binding.target.split("."))
            module = ".".join(package + ([binding.module] if binding.module else []))
            return self._import(
                _Binding(
                    "import",
                    normalized,
                    binding.scope,
                    module=module,
                    origin=binding.origin,
                ),
                attributes,
                seen,
                use,
            )
        if parts[0] == "builtins" and len(parts) == 2:
            if parts[1] in _BUILTIN_CALLABLES:
                return _Binding("builtin", parts[1])
        for length in range(len(parts), 0, -1):
            matches = self.index.get(".".join(parts[:length]), [])
            if matches:
                if (
                    len(matches) == 1
                    and matches[0].path.stem == "__init__"
                    and length < len(parts)
                    and parts[length] not in matches[0].bindings
                    and not matches[0].wildcard_import
                ):
                    prefix = ".".join(parts[: length + 1])
                    imported = {
                        name
                        for name, bindings in binding.scope.imported_modules.items()
                        if use is None
                        or not use.inference
                        or any(self._available(item, use) for item in bindings)
                    } | {binding.module}
                    if any(
                        name == prefix or name.startswith(prefix + ".")
                        for name in imported
                    ):
                        return _Binding("external", ".".join(parts))
                return self._module_target(matches, parts[length:], seen, use)
        return _Binding("external", ".".join(parts))

    def _module_target(
        self,
        matches: list[_Scope],
        attributes: list[str],
        seen: frozenset,
        use: _Use | None = None,
    ) -> _Binding:
        if len(matches) != 1:
            return _Binding("unknown", "Import matches multiple selected modules")
        return self._follow(_Binding("module", scope=matches[0]), attributes, seen, use)

    def _ordinary_class(self, scope: _Scope, seen: frozenset) -> bool:
        node = scope.node
        if (
            not isinstance(node, ast.ClassDef)
            or node.decorator_list
            or node.keywords
            or {"__new__", "__getattribute__", "__getattr__"} & scope.bindings.keys()
        ):
            return False
        return all(
            self.resolve_expression(scope.parent, base, inference=True, seen=seen)
            == _Binding("builtin", "object")
            for base in node.bases
        )

    def _construction(
        self, binding: _Binding, use: _Use | None, seen: frozenset
    ) -> _Binding:
        unknown = _Binding("unknown", "Assignment or deletion obscures target")
        if (
            use is None
            or use.inference
            or use.scope is not binding.scope
            or not self._available(binding, use)
        ):
            return unknown
        constructor = self.resolve_expression(
            binding.scope, binding.value.func, inference=True, seen=seen
        )
        if constructor.kind == "class" and self._ordinary_class(
            constructor.scope, seen
        ):
            return _Binding("instance", scope=constructor.scope)
        if (
            constructor.kind == "external"
            and constructor.target in _EXTERNAL_CONSTRUCTORS
        ):
            return _Binding("external_instance", constructor.target)
        return unknown

    def _follow(
        self,
        binding: _Binding,
        attributes: list[str],
        seen: frozenset,
        use: _Use | None = None,
    ) -> _Binding:
        key = (binding, tuple(attributes))
        if key in seen:
            return _Binding("unknown", "Cyclic source binding")
        seen = seen | {key}
        if use is not None and use.inference and not self._available(binding, use):
            return _Binding(
                "unknown", "Constructor binding is conditional or not yet defined"
            )
        if binding.kind == "construction":
            return self._follow(
                self._construction(binding, use, seen), attributes, seen, use
            )
        if binding.kind in {"instance", "external_instance"}:
            if len(attributes) != 1:
                return _Binding("unknown", "Assignment or deletion obscures target")
            if binding.kind == "external_instance":
                return _Binding("external", f"{binding.target}.{attributes[0]}")
            method_use = replace(use, inference=True)
            method = self._follow(
                self._member(binding.scope, attributes[0], method_use),
                [],
                seen,
                method_use,
            )
            if method.kind == "implemented":
                return method
            return _Binding("unknown", "Assignment or deletion obscures target")
        if binding.kind == "import":
            return self._import(binding, attributes, seen, use)
        if attributes and binding.kind in {"module", "class", "receiver"}:
            return self._follow(
                self._member(binding.scope, attributes[0], use),
                attributes[1:],
                seen,
                use,
            )
        if attributes and binding.kind != "unknown":
            return _Binding("unknown", "Attribute target requires runtime information")
        return binding

    def resolve(self, call: _Call) -> _Binding:
        return self.resolve_expression(call.scope, call.target)

    def resolve_expression(
        self,
        scope: _Scope,
        node: ast.expr,
        *,
        inference: bool = False,
        seen: frozenset = frozenset(),
    ) -> _Binding:
        use = _Use(scope, node, inference)
        attributes: list[str] = []
        while isinstance(node, ast.Attribute):
            attributes.insert(0, node.attr)
            node = node.value
        if not isinstance(node, ast.Name):
            return _Binding(
                "unknown", "Dynamic call expression requires runtime information"
            )
        return self._follow(self._lookup(scope, node.id, use), attributes, seen, use)


def analyze_functional_processes(paths: Sequence[Path]) -> AnalysisResult:
    """Identify named functions, methods, and explicitly called external services.

    Args:
        paths: Python files or directories defining the complete source scope.

    Returns:
        Distinct FPs and their evidence, plus calls with unresolved targets.

    Raises:
        AnalysisError: The scope is empty or an input cannot be read or parsed.
    """
    files = discover_files(paths)
    parsed = parse_files(files)
    collectors: list[_Collector] = []
    processes: dict[str, FunctionalProcess] = {}
    for path, (source, tree) in parsed.items():
        collector = _Collector(path, source)
        collector.visit(tree)
        collector.invalidate_enclosing_writes()
        collectors.append(collector)
        processes.update(collector.processes)
    resolver = _Resolver({item.module.path: item.module for item in collectors})
    for collector in collectors:
        for scope, name, enclosing, decorators in collector.receivers:
            static_method = any(
                resolver.resolve_expression(enclosing, decorator)
                == _Binding("builtin", "staticmethod")
                for decorator in decorators
            )
            if not static_method:
                parameter = _Binding("unknown", "Parameter target is unknown")
                scope.bindings[name] = [
                    _Binding("receiver", scope=enclosing) if item == parameter else item
                    for item in scope.bindings[name]
                ]
    evidence: dict[str, list[CallEvidence]] = defaultdict(list)
    unresolved: list[UnresolvedCall] = []
    for collector in collectors:
        for call in collector.calls:
            target = resolver.resolve(call)
            if target.kind in {"builtin", "class"}:
                continue
            if target.kind == "implemented":
                identity = target.target
            elif target.kind == "external":
                identity = f"external:{target.target}"
                processes.setdefault(
                    identity,
                    FunctionalProcess(
                        identity, target.target, "external", None, (), False
                    ),
                )
            else:
                reason = (
                    target.target
                    if target.kind == "unknown"
                    else "Target is not a known function or method"
                )
                unresolved.append(UnresolvedCall(call.evidence, reason))
                continue
            evidence[identity].append(call.evidence)

    def evidence_key(item: CallEvidence) -> tuple:
        return (item.location.path, item.location.line, item.location.column, item.kind)

    return AnalysisResult(
        files,
        tuple(
            replace(
                process, evidence=tuple(sorted(evidence[identity], key=evidence_key))
            )
            for identity, process in sorted(processes.items())
        ),
        tuple(sorted(unresolved, key=lambda item: evidence_key(item.evidence))),
    )
