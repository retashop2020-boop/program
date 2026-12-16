from __future__ import annotations

import json
import re
from pathlib import Path, PurePosixPath
from typing import Any, Callable

from jsonschema import Draft202012Validator, FormatChecker

from .canonical import canonical_json


_SCHEMA_DIR = Path(__file__).with_name("schemas")
_MANIFEST_SCHEMA = json.loads((_SCHEMA_DIR / "manifest-v2.schema.json").read_text(encoding="utf-8"))
_INVENTORY_SCHEMA = json.loads(
    (_SCHEMA_DIR / "python-runtime-inventory-v1.schema.json").read_text(encoding="utf-8")
)
Draft202012Validator.check_schema(_MANIFEST_SCHEMA)
Draft202012Validator.check_schema(_INVENTORY_SCHEMA)
_MANIFEST_VALIDATOR = Draft202012Validator(_MANIFEST_SCHEMA, format_checker=FormatChecker())
_INVENTORY_VALIDATOR = Draft202012Validator(_INVENTORY_SCHEMA, format_checker=FormatChecker())
_PEP503_SEPARATORS = re.compile(r"[-_.]+")


class ManifestV2ValidationError(ValueError):
    """Manifest v2 validation failure with a stable machine-readable code."""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


class PythonRuntimeInventoryValidationError(ValueError):
    """Python Runtime Inventory validation failure with a stable error code."""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


def parse_manifest_v2_json(raw: bytes | str) -> dict[str, Any]:
    value = _parse_json_object(raw, ManifestV2ValidationError, "SCH-001", "Manifest")
    validate_manifest_v2(value)
    return value


def validate_manifest_v2(manifest: dict[str, Any]) -> None:
    if not isinstance(manifest, dict):
        _fail(ManifestV2ValidationError, "SCH-001", "Manifest root must be an object")
    try:
        canonical_json(manifest)
    except (TypeError, ValueError) as exc:
        _fail(ManifestV2ValidationError, "SCH-001", f"Manifest is not RFC 8785 canonicalizable: {exc}")

    _schema_errors(_MANIFEST_VALIDATOR, manifest, ManifestV2ValidationError, "SCH-001")
    runtime_identity = manifest["python_runtime"]["identity"]
    for field in ("executable", "prefix"):
        value = runtime_identity[field]
        path = PurePosixPath(value)
        parts = value.split("/")[1:]
        if (
            not path.is_absolute()
            or str(path) != value
            or not parts
            or any(part in {"", ".", ".."} for part in parts)
            or value.endswith("/")
        ):
            _fail(
                ManifestV2ValidationError,
                "PYR-002",
                f"Python Runtime {field} must be a canonical absolute POSIX path",
            )
    artifacts = manifest["artifacts"]
    artifact_by_id = _unique_map(
        artifacts, "artifact_id", "DUP-001", "artifact ID", ManifestV2ValidationError
    )
    paths = [item["path"] for item in artifacts]
    _unique(paths, "DUP-001", "artifact path", ManifestV2ValidationError)
    for path in paths:
        _validate_relative_path(path, ManifestV2ValidationError, "REL-001")
    _reject_file_directory_conflicts(paths, ManifestV2ValidationError)

    components = _unique_map(
        manifest["shared_components"], "component_id", "DUP-001",
        "shared component ID", ManifestV2ValidationError
    )
    environments = _unique_map(
        manifest["environments"], "environment_id", "DUP-001",
        "environment ID", ManifestV2ValidationError
    )
    tools = _unique_map(
        manifest["tools"], "name", "DUP-001", "tool name", ManifestV2ValidationError
    )

    runtime = manifest["python_runtime"]
    _unique([runtime["runtime_id"]], "DUP-001", "runtime ID", ManifestV2ValidationError)
    environment = environments.get(runtime["environment_id"])
    if environment is None or environment["kind"] != "python":
        _fail(ManifestV2ValidationError, "PYR-001",
              "python_runtime.environment_id must reference an Environment with kind=python")

    module_records = runtime["modules"]
    module_by_name = _unique_map(
        module_records, "module_name", "DUP-001", "module/package name", ManifestV2ValidationError
    )
    _validate_module_hierarchy(module_by_name, ManifestV2ValidationError)
    for record in module_records:
        artifact = artifact_by_id.get(record["artifact_id"])
        if artifact is None:
            _fail(ManifestV2ValidationError, "REF-001",
                  f"Module {record['module_name']} references unknown Artifact {record['artifact_id']}")
        expected = record["module_name"].replace(".", "/")
        expected += "/__init__.py" if record["kind"] == "package" else ".py"
        if artifact["path"] != expected:
            _fail(ManifestV2ValidationError, "MOD-001",
                  f"{record['module_name']} maps to {artifact['path']!r}; expected {expected!r}")
        if artifact["path"].endswith((".pyc", ".so", ".pyd")):
            _fail(ManifestV2ValidationError, "MOD-002",
                  f"Unsupported Python artifact type: {artifact['path']}")

    for name in module_by_name:
        parent = name.rpartition(".")[0]
        while parent:
            parent_record = module_by_name.get(parent)
            if parent_record and parent_record["kind"] != "package":
                _fail(ManifestV2ValidationError, "MOD-001",
                      f"Module {parent!r} cannot be a parent of {name!r}")
            parent = parent.rpartition(".")[0]

    resource_keys: set[tuple[str, str]] = set()
    for resource in runtime["resources"]:
        package = resource["package_name"]
        package_record = module_by_name.get(package)
        if package_record is None or package_record["kind"] != "package":
            _fail(ManifestV2ValidationError, "RES-001",
                  f"Resource references unknown Package {package!r}")
        key = (package, resource["relative_path"])
        if key in resource_keys:
            _fail(ManifestV2ValidationError, "DUP-001",
                  f"Duplicate resource mapping: {package}/{resource['relative_path']}")
        resource_keys.add(key)
        artifact = artifact_by_id.get(resource["artifact_id"])
        if artifact is None:
            _fail(ManifestV2ValidationError, "REF-001",
                  f"Resource references unknown Artifact {resource['artifact_id']}")
        expected = package.replace(".", "/") + "/" + resource["relative_path"]
        if artifact["path"] != expected:
            _fail(ManifestV2ValidationError, "RES-001",
                  f"Resource path {artifact['path']!r}; expected {expected!r}")

    external = runtime["external_dependencies"]
    external_by_id = _unique_map(
        external, "dependency_id", "DUP-001", "external dependency ID",
        ManifestV2ValidationError
    )
    normalized_names: dict[str, str] = {}
    import_owners: dict[str, str] = {}
    for dependency in external:
        normalized = _PEP503_SEPARATORS.sub("-", dependency["distribution_name"]).lower()
        if normalized in normalized_names:
            _fail(ManifestV2ValidationError, "DEP-001",
                  f"Distribution names collide after PEP 503 normalization: "
                  f"{normalized_names[normalized]!r} and {dependency['distribution_name']!r}")
        normalized_names[normalized] = dependency["distribution_name"]
        wheel = artifact_by_id.get(dependency["wheel_artifact_id"])
        if wheel is None:
            _fail(ManifestV2ValidationError, "REF-001",
                  f"Unknown Wheel Artifact {dependency['wheel_artifact_id']}")
        if wheel["sha256"] != dependency["wheel_sha256"]:
            _fail(ManifestV2ValidationError, "DEP-002",
                  f"Wheel Artifact hash mismatch for {dependency['dependency_id']}")
        for import_name in dependency["import_names"]:
            if import_name in import_owners:
                _fail(ManifestV2ValidationError, "IMP-001",
                      f"Import {import_name!r} is claimed by multiple external distributions")
            import_owners[import_name] = dependency["dependency_id"]

    for stdlib_name in runtime["stdlib_allowlist"]:
        if stdlib_name in import_owners:
            _fail(ManifestV2ValidationError, "IMP-001",
                  f"Import {stdlib_name!r} is claimed by both stdlib and an external distribution")
    for module_name in module_by_name:
        top_level = module_name.split(".", 1)[0]
        if top_level in import_owners or top_level in runtime["stdlib_allowlist"]:
            _fail(ManifestV2ValidationError, "IMP-001",
                  f"Ilan module namespace {top_level!r} conflicts with another import source")

    inventory_artifact = artifact_by_id.get(runtime["inventory_artifact_id"])
    if inventory_artifact is None:
        _fail(ManifestV2ValidationError, "REF-001",
              f"Unknown Inventory Artifact {runtime['inventory_artifact_id']}")

    dependency_nodes = _unique_map(
        manifest["dependencies"], "tool_name", "DUP-001", "dependency tool name",
        ManifestV2ValidationError
    )
    if set(dependency_nodes) != set(tools):
        _fail(ManifestV2ValidationError, "REF-001",
              "Dependency graph must contain exactly one node for each Tool")
    runtime_dependency_ids = runtime.get("runtime_dependency_ids", [])
    _check_refs(runtime_dependency_ids, set(external_by_id), "DEP-003",
                "Python Runtime external dependency", ManifestV2ValidationError)
    runtime_dependency_set = set(runtime_dependency_ids)
    referenced_external_dependencies: set[str] = set()
    for tool_name, node in dependency_nodes.items():
        _check_refs(node["artifact_ids"], set(artifact_by_id), "REF-001",
                    f"{tool_name} Artifact", ManifestV2ValidationError)
        _check_refs(node["shared_component_ids"], set(components), "REF-001",
                    f"{tool_name} shared component", ManifestV2ValidationError)
        _check_refs(node["environment_ids"], set(environments), "REF-001",
                    f"{tool_name} Environment", ManifestV2ValidationError)
        _check_refs(node["external_dependency_ids"], set(external_by_id), "DEP-003",
                    f"{tool_name} external dependency", ManifestV2ValidationError)
        referenced_external_dependencies.update(node["external_dependency_ids"])
        if set(node["artifact_ids"]) != set(tools[tool_name]["artifact_ids"]):
            _fail(ManifestV2ValidationError, "REF-001",
                  f"Tool and dependency Artifact lists disagree for {tool_name!r}")
    overlap = runtime_dependency_set & referenced_external_dependencies
    if overlap:
        _fail(ManifestV2ValidationError, "DEP-003",
              f"External dependencies have multiple ownership scopes: {sorted(overlap)}")
    assigned_external = runtime_dependency_set | referenced_external_dependencies
    unused_external = set(external_by_id) - assigned_external
    if unused_external:
        _fail(ManifestV2ValidationError, "DEP-003",
              f"External dependencies have no Runtime or Tool owner: {sorted(unused_external)}")


def parse_python_runtime_inventory_v1_json(raw: bytes | str) -> dict[str, Any]:
    value = _parse_json_object(
        raw, PythonRuntimeInventoryValidationError, "SCH-002", "Inventory"
    )
    validate_python_runtime_inventory_v1(value)
    return value


def validate_python_runtime_inventory_v1(
    inventory: dict[str, Any],
    manifest: dict[str, Any] | None = None,
) -> None:
    if not isinstance(inventory, dict):
        _fail(PythonRuntimeInventoryValidationError, "SCH-002",
              "Inventory root must be an object")
    _schema_errors(_INVENTORY_VALIDATOR, inventory,
                   PythonRuntimeInventoryValidationError, "SCH-002")
    files = inventory["files"]
    roots = inventory["scan_roots"]
    paths = [item["path"] for item in files]
    _unique(paths, "INV-002", "Inventory file path", PythonRuntimeInventoryValidationError)
    for path in paths:
        _validate_relative_path(path, PythonRuntimeInventoryValidationError, "INV-003")
    for root in roots:
        _validate_relative_path(root, PythonRuntimeInventoryValidationError, "INV-003")
    _reject_file_directory_conflicts(roots, PythonRuntimeInventoryValidationError, "INV-004")
    for index, left in enumerate(roots):
        for right in roots[index + 1:]:
            if left.startswith(right + "/") or right.startswith(left + "/"):
                _fail(PythonRuntimeInventoryValidationError, "INV-004",
                      f"Overlapping scan roots: {left!r}, {right!r}")

    owner_by_path: dict[str, str] = {}
    for item in files:
        path, owner = item["path"], item["distribution_id"]
        matches = [root for root in roots if path.startswith(root.rstrip("/") + "/")]
        if len(matches) > 1:
            _fail(PythonRuntimeInventoryValidationError, "INV-003",
                  f"Inventory path {path!r} belongs to overlapping scan roots")
        # A path outside Scan Roots is permitted only as an exact Inventory
        # entry. The scanner opens it without following symlinks, and the
        # DistributionOwnershipVerifier must prove its RECORD ownership.
        if path in owner_by_path:
            _fail(PythonRuntimeInventoryValidationError, "INV-004",
                  f"Ambiguous file ownership for {path!r}")
        owner_by_path[path] = owner

    if manifest is not None:
        runtime = manifest["python_runtime"]
        if inventory["environment_id"] != runtime["environment_id"]:
            _fail(PythonRuntimeInventoryValidationError, "INV-001",
                  "Inventory environment_id does not match Python Runtime")
        dependencies = {item["dependency_id"] for item in runtime["external_dependencies"]}
        owners = {item["distribution_id"] for item in files}
        unknown = owners - dependencies
        missing = dependencies - owners
        if unknown:
            _fail(PythonRuntimeInventoryValidationError, "INV-004",
                  f"Inventory contains unknown Distribution owners: {sorted(unknown)}")
        if missing:
            _fail(PythonRuntimeInventoryValidationError, "INV-002",
                  f"External dependencies have no installed files in Inventory: {sorted(missing)}")


def validate_manifest_and_inventory_v2(
    manifest: dict[str, Any],
    inventory: dict[str, Any],
) -> None:
    validate_manifest_v2(manifest)
    validate_python_runtime_inventory_v1(inventory, manifest=manifest)


def _parse_json_object(
    raw: bytes | str,
    error_type: type[ValueError],
    code: str,
    label: str,
) -> dict[str, Any]:
    def pairs_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                _fail(error_type, code, f"Duplicate JSON object key: {key}")
            result[key] = value
        return result

    def reject_constant(value: str) -> None:
        _fail(error_type, code, f"Invalid JSON numeric constant: {value}")

    try:
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", errors="strict")
        if not isinstance(raw, str):
            raise TypeError("Input must be UTF-8 bytes or text")
        value = json.loads(raw, object_pairs_hook=pairs_hook, parse_constant=reject_constant)
    except (UnicodeDecodeError, json.JSONDecodeError, TypeError) as exc:
        _fail(error_type, code, f"{label} JSON cannot be parsed: {exc}")
    if not isinstance(value, dict):
        _fail(error_type, code, f"{label} root must be a JSON object")
    return value


def _schema_errors(
    validator: Draft202012Validator,
    value: dict[str, Any],
    error_type: type[ValueError],
    code: str,
) -> None:
    errors = sorted(
        validator.iter_errors(value),
        key=lambda err: (tuple(str(p) for p in err.absolute_path), err.message),
    )
    if errors:
        first = errors[0]
        location = ".".join(str(part) for part in first.absolute_path) or "$"
        _fail(error_type, code, f"{location}: {first.message}")


def _validate_relative_path(value: str, error_type: type[ValueError], code: str) -> None:
    path = PurePosixPath(value)
    if (
        not value
        or path.is_absolute()
        or str(path) != value
        or any(part in {"", ".", ".."} for part in value.split("/"))
        or "\\" in value
        or ":" in value
        or value.endswith("/")
        or value.startswith("//")
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        _fail(error_type, code, f"Path is not a canonical relative POSIX path: {value!r}")


def _reject_file_directory_conflicts(
    paths: list[str],
    error_type: type[ValueError],
    code: str = "REL-001",
) -> None:
    path_set = set(paths)
    for path in paths:
        parts = path.split("/")
        for index in range(1, len(parts)):
            parent = "/".join(parts[:index])
            if parent in path_set:
                _fail(error_type, code, f"File/directory path conflict: {parent!r} and {path!r}")


def _validate_module_hierarchy(
    modules: dict[str, dict[str, Any]],
    error_type: type[ValueError],
) -> None:
    for name, record in modules.items():
        if record["kind"] == "module":
            prefix = name + "."
            if any(other.startswith(prefix) for other in modules):
                _fail(error_type, "MOD-001",
                      f"Module {name!r} conflicts with a nested module/package")


def _unique_map(
    records: list[dict[str, Any]],
    key: str,
    code: str,
    label: str,
    error_type: type[ValueError],
) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for record in records:
        value = record[key]
        if value in result:
            _fail(error_type, code, f"Duplicate {label}: {value!r}")
        result[value] = record
    return result


def _unique(values: list[str], code: str, label: str, error_type: type[ValueError]) -> None:
    if len(values) != len(set(values)):
        _fail(error_type, code, f"Duplicate {label}")


def _check_refs(
    refs: list[str],
    known: set[str],
    code: str,
    label: str,
    error_type: type[ValueError],
) -> None:
    missing = set(refs) - known
    if missing:
        _fail(error_type, code, f"{label} references unknown IDs: {sorted(missing)}")


def _fail(error_type: type[ValueError], code: str, message: str) -> None:
    raise error_type(code, message)
