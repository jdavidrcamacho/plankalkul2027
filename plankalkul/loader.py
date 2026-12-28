"""Explicit module loading and linking for source graphs."""

from __future__ import annotations

from dataclasses import dataclass, fields, is_dataclass, replace
from importlib import resources
from pathlib import Path, PurePosixPath, PureWindowsPath
from types import MappingProxyType
from typing import Protocol, cast

from . import ast
from .errors import ModuleError, ParseError, SemanticError
from .named_types import resolve_source_types
from .parser import Parser
from .semantic import analyze_source


@dataclass(frozen=True)
class ModuleSource:
    """Canonical source returned by a custom module resolver.

    Attributes:
        identity: Stable canonical identity used for caching and cycle checks.
        source: Complete Plankalkül source text.
    """

    identity: str
    source: str


class ModuleResolver(Protocol):
    """Resolve one normalized import relative to its importing module."""

    def __call__(self, importer: str, specifier: str) -> ModuleSource:
        """Return canonical source for ``specifier`` imported by ``importer``."""


@dataclass(frozen=True)
class _LinkedModule:
    """Plans and public declarations compiled for one canonical module."""

    plans: tuple[ast.Program, ...]
    exports: dict[str, str]
    type_exports: dict[str, ast.TypeRef]


class _FileResolver:
    """Resolve canonical files without allowing escape from an import root."""

    def __init__(self, import_root: Path):
        self.import_root = import_root
        self.cache: dict[Path, ModuleSource] = {}

    def read(self, path: Path, importer: str, specifier: str) -> ModuleSource:
        """Read and cache one canonical path with contextual diagnostics."""
        try:
            canonical = path.resolve(strict=True)
        except OSError as error:
            raise ModuleError(
                f"module {importer!r} cannot import {specifier!r}: {error}"
            ) from error
        try:
            canonical.relative_to(self.import_root)
        except ValueError as error:
            raise ModuleError(
                f"module {importer!r} cannot import {specifier!r}: resolved path "
                f"{str(canonical)!r} escapes import root {str(self.import_root)!r}"
            ) from error
        if canonical.suffix != ".plkk":
            raise ModuleError(
                f"module {importer!r} cannot import {specifier!r}: resolved file "
                "must use the .plkk extension"
            )
        if not canonical.is_file():
            raise ModuleError(
                f"module {importer!r} cannot import {specifier!r}: "
                f"{str(canonical)!r} is not a regular file"
            )
        cached = self.cache.get(canonical)
        if cached is not None:
            return cached
        try:
            source = canonical.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as error:
            raise ModuleError(
                f"module {importer!r} cannot read {specifier!r} "
                f"({str(canonical)!r}): {error}"
            ) from error
        result = ModuleSource(str(canonical), source)
        self.cache[canonical] = result
        return result

    def __call__(self, importer: str, specifier: str) -> ModuleSource:
        """Resolve an import relative to the canonical importing file."""
        return self.read(Path(importer).parent / specifier, importer, specifier)


class _Linker:
    """Build a flattened, type-checked source graph from explicit modules."""

    def __init__(self, resolver: ModuleResolver | None, expression: str | None = None):
        self.expression = expression
        self.resolver = resolver
        self.standard_library: _PackageResolver | None = None
        self.modules: dict[str, _LinkedModule] = {}
        self.active: list[str] = []
        self.ordered_plans: list[ast.Program] = []

    def link(self, source: str, identity: str) -> ast.SourceFile:
        """Link one root source and validate the resulting plan graph."""
        root = self._module(ModuleSource(identity, source), is_root=True)
        result = ast.SourceFile(
            tuple(self.ordered_plans),
            entry_plans=tuple(plan.name for plan in root.plans if plan.kind != "PLAN"),
        )
        checked = analyze_source(result, resolved=True)
        object.__setattr__(result, "_environments", MappingProxyType(checked))
        return result

    def _module(
        self, module_source: ModuleSource, is_root: bool = False
    ) -> _LinkedModule:
        """Compile one canonical module at most once."""
        identity = module_source.identity
        if not identity:
            raise ModuleError("module resolver returned an empty canonical identity")
        cached = self.modules.get(identity)
        if cached is not None:
            return cached
        if identity in self.active:
            cycle = self.active[self.active.index(identity) :] + [identity]
            raise ModuleError("cyclic module imports: " + " -> ".join(cycle))

        if len(self.active) >= 128:
            raise ModuleError(f"module import depth exceeds 128 at {identity!r}")
        self.active.append(identity)
        try:
            try:
                parsed = Parser(module_source.source, filename=identity).parse_source(
                    expression=self.expression if is_root else None
                )
            except ParseError as error:
                raise ModuleError(f"module {identity!r}: {error}") from error

            compiled_names = {
                plan.name: plan.name if is_root else f"{identity}::{plan.name}"
                for plan in parsed.plans
            }
            bindings = dict(compiled_names)
            imported_types: dict[str, ast.TypeRef] = {}
            local_type_names = {
                definition.name for definition in parsed.type_definitions
            }
            for declaration in parsed.imports:
                try:
                    imported = self._resolve(identity, declaration.path)
                    linked = self._module(imported)
                    exports = (
                        linked.type_exports
                        if declaration.kind == "type"
                        else linked.exports
                    )
                    for selected in declaration.names:
                        target = exports.get(selected.name)
                        if target is None:
                            available = ", ".join(exports) or "none"
                            raise ModuleError(
                                f"imports unknown {declaration.kind} "
                                f"{selected.name!r}; available "
                                f"{declaration.kind}s: {available}"
                            )
                        local_name = selected.alias
                        if declaration.kind == "type":
                            if (
                                local_name in imported_types
                                or local_name in local_type_names
                            ):
                                raise ModuleError(
                                    f"has a type/import name collision for "
                                    f"{local_name!r}"
                                )
                            if not isinstance(target, ast.TypeRef):
                                raise ModuleError("invalid imported type")
                            imported_types[local_name] = target
                        elif local_name in bindings:
                            raise ModuleError(
                                f"has a plan/import name collision for "
                                f"{local_name!r}"
                            )
                        else:
                            if not isinstance(target, str):
                                raise ModuleError("invalid imported plan")
                            bindings[local_name] = target
                except ModuleError as error:
                    selected_names = ", ".join(name.name for name in declaration.names)
                    location = (
                        f"line {declaration.line}, column {declaration.column}"
                        if declaration.line and declaration.column
                        else "unknown source location"
                    )
                    raise ModuleError(
                        f"module {identity!r}, import {declaration.path!r} at "
                        f"{location}, selected {declaration.kind}(s) "
                        f"{selected_names}: {error}"
                    ) from error

            try:
                parsed, type_exports = resolve_source_types(parsed, imported_types)
            except SemanticError as error:
                raise ModuleError(f"module {identity!r}: {error}") from error

            plans = tuple(
                replace(
                    plan,
                    name=compiled_names[plan.name],
                    body=cast(
                        ast.Statement,
                        self._node(plan.body, bindings, identity, plan.name),
                    ),
                    module=identity,
                )
                for plan in parsed.plans
            )
            public_names = {
                plan.name: compiled_names[plan.name]
                for plan in parsed.plans
                if plan.kind in {"CONS", "FUNC"}
            }
            linked_module = _LinkedModule(plans, public_names, type_exports)
            self.modules[identity] = linked_module
            self.ordered_plans.extend(plans)
            return linked_module
        finally:
            self.active.pop()

    def _resolve(self, importer: str, raw_specifier: str) -> ModuleSource:
        """Normalize and resolve one import with contextual errors."""
        specifier = _normalize_specifier(raw_specifier, importer)
        if raw_specifier.startswith("lib/"):
            path = PurePosixPath(specifier)
            if ".." in path.parts or "\\" in raw_specifier:
                raise ModuleError(
                    "standard-library imports cannot contain '..' or '\\'"
                )
            if self.standard_library is None:
                self.standard_library = _PackageResolver(
                    "plankalkul", PurePosixPath("resources/stdlib")
                )
            return self.standard_library.read_root(
                PurePosixPath("resources/stdlib").joinpath(*path.parts[1:])
            )
        if self.resolver is None:
            raise ModuleError(
                f"module {importer!r} imports {raw_specifier!r}, but no module "
                "resolver was provided"
            )
        try:
            result = self.resolver(importer, specifier)
        except ModuleError:
            raise
        except Exception as error:
            raise ModuleError(
                f"module {importer!r} cannot import {raw_specifier!r}: {error}"
            ) from error
        if not isinstance(result, ModuleSource):
            raise ModuleError(
                f"resolver for module {importer!r} and import {raw_specifier!r} "
                "did not return ModuleSource"
            )
        return result

    def _node(
        self, node: object, bindings: dict[str, str], identity: str, plan_name: str
    ) -> object:
        """Qualify calls and constant references throughout an AST subtree."""
        if isinstance(node, (ast.Call, ast.ConstantReference)):
            name = node.plan if isinstance(node, ast.Call) else node.name
            target = bindings.get(name)
            if target is None:
                raise ModuleError(
                    f"module {identity!r}, plan {plan_name!r} calls unknown local "
                    f"or imported plan {name!r}"
                )
            if isinstance(node, ast.ConstantReference):
                return replace(node, name=target)
            return replace(
                node,
                plan=target,
                arguments=cast(
                    tuple[ast.Expression, ...],
                    self._node(node.arguments, bindings, identity, plan_name),
                ),
                targets=cast(
                    tuple[ast.Variable, ...],
                    self._node(node.targets, bindings, identity, plan_name),
                ),
            )
        if isinstance(node, tuple):
            return tuple(
                self._node(item, bindings, identity, plan_name) for item in node
            )
        if is_dataclass(node) and not isinstance(node, type):
            return replace(
                node,
                **{
                    field.name: self._node(
                        getattr(node, field.name), bindings, identity, plan_name
                    )
                    for field in fields(node)
                },
            )
        return node


def _normalize_specifier(specifier: str, importer: str) -> str:
    """Require a non-absolute Plankalkül path and normalize its extension."""
    if not specifier:
        raise ModuleError(f"module {importer!r} has an empty import path")
    posix = PurePosixPath(specifier)
    windows = PureWindowsPath(specifier)
    if posix.is_absolute() or windows.is_absolute() or windows.drive:
        raise ModuleError(
            f"module {importer!r} cannot use absolute import path {specifier!r}"
        )
    if not posix.name or posix.name in {".", ".."}:
        raise ModuleError(f"module {importer!r} has invalid import path {specifier!r}")
    suffix = posix.suffix
    if not suffix:
        try:
            posix = posix.with_suffix(".plkk")
        except ValueError as error:
            raise ModuleError(
                f"module {importer!r} has invalid import path {specifier!r}"
            ) from error
    elif suffix != ".plkk":
        raise ModuleError(
            f"module {importer!r} import {specifier!r} must use the .plkk extension"
        )
    return str(posix)


class _PackageResolver:
    """Resolve modules stored as package resources within a fixed boundary."""

    def __init__(self, package: str, import_root: PurePosixPath):
        self.package = package
        self.import_root = import_root
        self.identity_prefix = f"package:{package}/"
        try:
            self.resources = resources.files(package)
        except (ModuleNotFoundError, TypeError) as error:
            raise ModuleError(
                f"cannot find resource package {package!r}: {error}"
            ) from error
        self.cache: dict[PurePosixPath, ModuleSource] = {}

    def _read(self, path: PurePosixPath, importer: str, specifier: str) -> ModuleSource:
        """Read one package resource after enforcing lexical containment."""
        normalized = _normalized_resource_path(path)
        try:
            normalized.relative_to(self.import_root)
        except ValueError as error:
            raise ModuleError(
                f"module {importer!r} cannot import {specifier!r}: resource "
                f"{str(normalized)!r} escapes import root "
                f"{str(self.import_root)!r}"
            ) from error
        if normalized.suffix != ".plkk":
            raise ModuleError(
                f"module {importer!r} cannot import {specifier!r}: resource "
                "must use the .plkk extension"
            )
        cached = self.cache.get(normalized)
        if cached is not None:
            return cached
        resource = self.resources
        for part in normalized.parts:
            resource = resource.joinpath(part)
        if not resource.is_file():
            raise ModuleError(
                f"module {importer!r} cannot import {specifier!r}: package "
                f"resource {str(normalized)!r} does not exist or is not a file"
            )
        try:
            source = resource.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as error:
            raise ModuleError(
                f"module {importer!r} cannot read package resource "
                f"{specifier!r}: {error}"
            ) from error
        result = ModuleSource(self.identity_prefix + str(normalized), source)
        self.cache[normalized] = result
        return result

    def read_root(self, path: PurePosixPath) -> ModuleSource:
        """Read the root package module within this resolver's boundary."""
        return self._read(path, "<package-root>", str(path))

    def __call__(self, importer: str, specifier: str) -> ModuleSource:
        """Resolve an imported resource relative to its importing resource."""
        if not importer.startswith(self.identity_prefix):
            raise ModuleError(f"invalid package module identity {importer!r}")
        importer_path = PurePosixPath(importer[len(self.identity_prefix) :])
        return self._read(importer_path.parent / specifier, importer, specifier)


def _normalized_resource_path(path: PurePosixPath) -> PurePosixPath:
    """Collapse dot components without permitting an absolute resource path."""
    if path.is_absolute():
        raise ModuleError(f"package resource path must be relative: {str(path)!r}")
    parts: list[str] = []
    for part in path.parts:
        if part in {"", "."}:
            continue
        if part == "..":
            if parts:
                parts.pop()
            else:
                raise ModuleError(
                    f"package resource path escapes its package: {str(path)!r}"
                )
        else:
            parts.append(part)
    return PurePosixPath(*parts)


def load(path: str | Path, *, import_root: str | Path | None = None) -> ast.SourceFile:
    """Load, link, and validate a filesystem-backed module graph.

    Args:
        path: Root ``.plkk`` file.
        import_root: Maximum directory imports may resolve within. The root
            module's directory is used by default.

    Returns:
        Linked source containing all canonical modules and only root entry plans.

    Raises:
        ModuleError: If files, UTF-8 encoding, imports, paths, cycles, or linked
            plans are invalid.
    """
    requested = Path(path)
    if requested.suffix != ".plkk":
        raise ModuleError(f"root source must use the .plkk extension: {str(path)!r}")
    try:
        canonical = requested.resolve(strict=True)
    except OSError as error:
        raise ModuleError(f"cannot load root module {str(path)!r}: {error}") from error
    root_path = (
        Path(import_root).resolve() if import_root is not None else canonical.parent
    )
    if not root_path.is_dir():
        raise ModuleError(f"import root is not a directory: {str(root_path)!r}")
    resolver = _FileResolver(root_path)
    root = resolver.read(canonical, "<root>", str(path))
    return _Linker(resolver).link(root.source, root.identity)


def load_module(
    source: str,
    *,
    identity: str = "<memory>",
    resolver: ModuleResolver | None = None,
) -> ast.SourceFile:
    """Link source text with bundled or explicitly resolved modules.

    ``parse`` and ``parse_source`` never call this resolver and remain free of
    implicit filesystem access. Calling ``load_module`` again creates a fresh
    per-load cache and therefore observes resolver changes.

    Args:
        source: Root module source text.
        identity: Stable canonical identity for the root module.
        resolver: Resolver for ordinary imports. Bundled ``lib/`` imports
            are resolved independently and do not require this argument.

    Returns:
        Linked and validated source graph.

    Raises:
        ModuleError: If resolution or linking fails.
    """
    return _Linker(resolver).link(source, identity)


def load_package(
    package: str,
    path: str,
    *,
    import_root: str | None = None,
) -> ast.SourceFile:
    """Load a module graph stored in importable Python package resources.

    Args:
        package: Importable Python package containing the resources.
        path: Relative root-module resource path, optionally without ``.plkk``.
        import_root: Resource boundary for imports. By default, imports remain
            within the root module's directory.

    Returns:
        Linked source containing the packaged module graph.

    Raises:
        ModuleError: If the package, resource paths, graph, or plans are invalid.
    """
    normalized = PurePosixPath(_normalize_specifier(path, "<package-root>"))
    root_path = _normalized_resource_path(normalized)
    boundary = (
        _normalized_resource_path(PurePosixPath(import_root))
        if import_root is not None
        else root_path.parent
    )
    resolver = _PackageResolver(package, boundary)
    root = resolver.read_root(root_path)
    return _Linker(resolver).link(root.source, root.identity)
