import dataclasses
import heapq
import re
import typing

from cicerone.spec import openapi_spec as cicerone_openapi_spec
from rich import console as rich_console

from clientele.generators import cicerone_compat
from clientele.generators.shared import limits, utils

console = rich_console.Console()


# `decimal.Decimal` as a type, and the strings in a type, which stay as they are
_DECIMAL_OUTSIDE_STRINGS = re.compile(r"'[^']*'|\"[^\"]*\"|(?<![\w.])decimal\.Decimal\b")


def _json_type(schema: dict, *, use_limits: bool) -> str:
    """The type of a value inside a JSON body, where a decimal must be a number."""
    # Not inside a string, such as a `pattern`: that is the text of the document
    return _DECIMAL_OUTSIDE_STRINGS.sub(
        lambda match: match.group() if match.group()[0] in "'\"" else "DecimalNumber",
        utils.get_type(schema, use_limits=use_limits),
    )


def build_union_type_string(
    schema_options: list[typing.Dict[str, typing.Any]],
    discriminator: typing.Optional[str] = None,
    *,
    use_limits: bool,
) -> str:
    """
    Build a union type string from a list of schema options (for oneOf or anyOf).

    Args:
        schema_options: List of schema option dictionaries from oneOf or anyOf
        discriminator: Optional discriminator property name for discriminated unions
        use_limits: Whether the types have the limits of their schemas, such as `maxLength`

    Returns:
        A union type string (e.g., "Cat | Dog" or "typing.Union[Cat, Dog]")
        When discriminator is provided, returns:
        "typing.Annotated[Cat | Dog, pydantic.Field(discriminator='type')]"
    """
    union_types = []
    for schema_option in schema_options:
        if ref := schema_option.get("$ref"):
            ref_name = utils.class_name_titled(utils.schema_ref(ref))
            # Use direct reference without quotes for type aliases
            union_types.append(ref_name)
        else:
            # Inline schema - convert to type and remove forward ref quotes
            type_str = _json_type(schema_option, use_limits=use_limits)
            type_str = utils.remove_forward_ref_quotes(type_str)
            union_types.append(type_str)

    union_str = utils.union_for_py_ver(union_types)

    # Wrap with Annotated + Field(discriminator=...) if discriminator is present
    if discriminator:
        return utils.discriminated_union(union_str, schema_options, discriminator)

    return union_str


# The types whose values aren't JSON objects or arrays
SCALAR_TYPES = (
    utils.DataType.STRING,
    utils.DataType.INTEGER,
    utils.DataType.NUMBER,
    utils.DataType.BOOLEAN,
    utils.DataType.NULL,
)


def value_type(schema: dict, *, use_limits: bool) -> typing.Optional[str]:
    """
    The Python type of a schema that a model class can't represent: a scalar, a map
    (`additionalProperties` and no properties of its own), or a schema with no type at all.

    Returns None for everything else, which is generated as a class or a union alias.
    """
    if schema.get("enum") or any(schema.get(keyword) for keyword in ("allOf", "oneOf", "anyOf", "properties")):
        return None
    if schema.get("format") == "binary":
        # As the body of a response. The runtime reads that as text.
        return "str"
    if "$ref" in schema or "const" in schema or schema.get("type") in SCALAR_TYPES:
        return utils.remove_forward_ref_quotes(_json_type(schema, use_limits=use_limits))
    if values := schema.get("additionalProperties"):
        item_type = _json_type(values, use_limits=use_limits) if isinstance(values, dict) else "typing.Any"
        return f"dict[str, {utils.remove_forward_ref_quotes(item_type)}]"
    return "typing.Any" if "type" not in schema else None


def _eager_refs(schema: dict) -> set[str]:
    """
    Class names a `oneOf`/`anyOf` alias or `type: array` RootModel needs defined before it.

    These are evaluated at import time, so every `$ref` that ends up in the generated
    expression counts: the members, and anything nested in inline members or `items`
    (mirrors what `utils.get_type` renders). Other components have none: plain classes
    use forward references and `model_rebuild()`, and `allOf` inlines properties.
    """
    if not (
        schema.get("oneOf")
        or schema.get("anyOf")
        or schema.get("type") == "array"
        or value_type(schema, use_limits=False)
    ):
        return set()

    refs: set[str] = set()

    def walk(node: typing.Any) -> None:
        if not isinstance(node, dict):
            return
        if ref := node.get("$ref"):
            refs.add(utils.class_name_titled(utils.schema_ref(ref)))
        for member in (node.get("oneOf") or []) + (node.get("anyOf") or []):
            walk(member)
        walk(node.get("items"))
        walk(node.get("additionalProperties"))

    walk(schema)
    return refs


def order_by_eager_refs(schemas: dict[str, dict]) -> list[str]:
    """
    Order component keys so each alias / array model comes after the components it references.

    Stable: keeps spec order, except that a component moves just after its last eager
    dependency. Components with no eager dependencies keep their relative order, so specs
    that already imported generate the same file. A cycle among eager definitions can't be
    expressed as module-level aliases; it falls back to spec order with a warning.
    """
    keys = list(schemas)
    index_by_name: dict[str, list[int]] = {}
    for i, key in enumerate(keys):
        index_by_name.setdefault(utils.class_name_titled(key), []).append(i)

    pending: list[set[int]] = []
    dependents: list[list[int]] = [[] for _ in keys]
    for i, key in enumerate(keys):
        deps = {j for name in _eager_refs(schemas[key]) for j in index_by_name.get(name, [])}
        pending.append(deps)
        for j in deps:
            dependents[j].append(i)

    ready = [i for i, deps in enumerate(pending) if not deps]
    heapq.heapify(ready)
    emitted = [False] * len(keys)
    order: list[str] = []
    while len(order) < len(keys):
        if ready:
            i = heapq.heappop(ready)
        else:
            i = min(j for j, done in enumerate(emitted) if not done)
            cycle = sorted(keys[j] for j, done in enumerate(emitted) if not done and pending[j])
            console.log(
                f"[yellow]Warning: reference cycle among schemas {utils.terminal_text(', '.join(cycle))}; "
                f"emitting {utils.terminal_text(keys[i])} in spec order, schemas.py may not import"
            )
        if emitted[i]:
            continue
        emitted[i] = True
        order.append(keys[i])
        for d in dependents[i]:
            pending[d].discard(i)
            if not pending[d] and not emitted[d]:
                heapq.heappush(ready, d)
    return order


def _admits_null(schema: dict) -> bool:
    """True if the schema itself allows null: `type: "null"` or a null member of `anyOf`/`oneOf`."""
    if schema.get("type") == "null":
        return True
    members = schema.get("anyOf") or schema.get("oneOf") or []
    return any(member.get("type") == "null" for member in members)


@dataclasses.dataclass(frozen=True)
class ComponentWriter:
    """Writes a component that gets another class than its schema usually does."""

    write: typing.Callable[[], None]
    # The components that must be defined before this one
    refers_to: set[str]


class SchemasGenerator:
    """
    Handles all the content generated in the schemas.py file.
    Shared between api and any future generators.
    """

    spec: cicerone_openapi_spec.OpenAPISpec
    schemas: dict[str, str]
    output_dir: str
    writer: typing.Any
    base_class: typing.Optional[str]
    use_limits: bool

    def __init__(
        self,
        spec: cicerone_openapi_spec.OpenAPISpec,
        output_dir: str,
        writer: typing.Any,
        base_class: typing.Optional[str] = None,
        use_limits: bool = False,
    ) -> None:
        self.spec = spec
        self.schemas = {}
        self.output_dir = output_dir
        self.writer = writer
        # Dotted path (`my_pkg.models.Base`) of a user-supplied base class for generated models.
        # schemas_py.jinja2 imports it as `_ClienteleBase` so it can't clash with a component name.
        self.base_class = base_class
        # Whether the types have the limits of their schemas, such as `maxLength`
        self.use_limits = use_limits
        # Class names that aren't models: enums, and aliases of a plain type (see `value_type`)
        self.plain_types: set[str] = set()
        # The schema of each component and each inline class, by class name
        self.sources: dict[str, typing.Any] = {
            utils.class_name_titled(name): schema for name, schema in cicerone_compat.component_schemas(spec).items()
        }
        # The components that `make_schema_class` doesn't write, by name
        self.component_writers: dict[str, ComponentWriter] = {}
        self.discriminator_tags: dict[str, dict[str, list[str]]] = {}
        self._collect_discriminator_tags()

    def add_discriminator_tags(self, node: typing.Any) -> None:
        """
        Find the discriminator values of each component used in a discriminated union, at any depth
        of a part of the document. They go in `discriminator_tags`, as
        `{class name: {property name: [values]}}`.

        In OpenAPI the values can be in the union's `mapping`, or be the component names, while the
        component itself only says `type: string`. pydantic needs a `Literal` there, so the
        component's class is generated with these values.
        """
        if isinstance(node, list):
            for item in node:
                self.add_discriminator_tags(item)
        if not isinstance(node, dict):
            return
        discriminator, members = node.get("discriminator"), node.get("oneOf")
        if isinstance(discriminator, dict) and discriminator.get("propertyName") and isinstance(members, list):
            mapping = {tag: utils.schema_ref(target) for tag, target in (discriminator.get("mapping") or {}).items()}
            for component in utils.discriminated_components(members):
                values = [str(tag) for tag, target in mapping.items() if target == component] or [component]
                properties = self.discriminator_tags.setdefault(utils.class_name_titled(component), {})
                known = properties.setdefault(discriminator["propertyName"], [])
                known.extend(value for value in values if value not in known)
        for value in node.values():
            self.add_discriminator_tags(value)

    def _collect_discriminator_tags(self) -> None:
        if self.spec.components:
            for schema in self.spec.components.schemas.values():
                self.add_discriminator_tags(cicerone_compat.schema_to_dict(schema))
            for response in self.spec.components.responses.values():
                self.add_discriminator_tags(cicerone_compat.response_to_dict(response))
        if self.spec.paths:
            for path_item in self.spec.paths.items.values():
                self.add_discriminator_tags(cicerone_compat.path_item_to_operations_dict(path_item))

    def _with_discriminators(self, class_name: str, properties: dict, required: list) -> tuple[dict, list]:
        """Make a union member's discriminator property a required `Literal`, as pydantic needs."""
        for name, values in self.discriminator_tags.get(class_name, {}).items():
            definition = {k: v for k, v in properties.get(name, {}).items() if k != "nullable"}
            if "$ref" in definition or not ("const" in definition or "enum" in definition):
                definition = {"type": "string", "enum": values}
            properties = {**properties, name: definition}
            required = [*required, name]
        return properties, required

    @property
    def model_base(self) -> str:
        """The base class generated models subclass."""
        return "_ClienteleBase" if self.base_class else "pydantic.BaseModel"

    def generate_enum_properties(self, properties: dict[str, str]) -> str:
        """Write enum members, from a map of each member's name to the Python source of its value."""
        lines = []
        taken: set[str] = set()
        for arg, value in properties.items():
            base = utils.snake_case_prop(arg.upper())
            if base.startswith("_") and base.endswith("_"):
                # The enum module reserves names like `_A_`
                base = f"VALUE{base}"
            # Values that differ only by dropped characters (e.g. "AAA" and "AA|A") get the
            # same base name, so add a numeric suffix to keep every member unique.
            name = utils.unique_name(base, taken)
            taken.add(name)
            lines.append(f"    {name} = {value}\n")
        return "".join(lines)

    def _write_enum_class(self, class_name: str, values: list) -> None:
        # null can't be a member. A property that allows it is `Optional` instead.
        values = [value for value in values if value is not None]
        base = "enum.Enum"
        for value_class in (str, int):
            if all(type(value) is value_class for value in values):
                base = f"{value_class.__name__}, enum.Enum"
        properties = self.generate_enum_properties(
            {str(v): utils.string_literal(v) if isinstance(v, str) else repr(v) for v in values}
        )
        self.write_class(class_name, properties, base=base)
        self.plain_types.add(class_name)

    def write_root_model(self, class_name: str, root_type: str) -> None:
        self.write_class(class_name, "", base=f"pydantic.RootModel[{root_type}]")

    def write_class(self, class_name: str, properties: str, base: str) -> None:
        self.schemas[class_name] = properties
        template = self.writer.templates.get_template("schema_class.jinja2")
        content = template.render(class_name=class_name, properties=properties, base=base)
        self.writer.write_to_schemas(content, output_dir=self.output_dir)

    def write_type_alias(self, class_name: str, aliased_type: str) -> None:
        self.schemas[class_name] = ""
        template = self.writer.templates.get_template("schema_type_alias.jinja2")
        content = template.render(class_name=class_name, union_type=aliased_type)
        self.writer.write_to_schemas(content, output_dir=self.output_dir)

    def generate_headers_class(self, properties: dict, func_name: str) -> str:
        template = self.writer.templates.get_template("schema_class.jinja2")
        class_name = f"{utils.class_name_titled(func_name)}Headers"
        self.sources[class_name] = properties
        string_props = "\n".join(
            f"    {utils.model_field_name(k)}: {v} = pydantic.Field(serialization_alias={utils.string_literal(k)})"
            for k, v in properties.items()
        )
        content = template.render(class_name=class_name, properties=string_props, base=self.model_base)
        self.writer.write_to_schemas(content, output_dir=self.output_dir)
        return f"typing.Optional[schemas.{utils.class_name_titled(func_name)}Headers]"

    @staticmethod
    def _field_names(properties: dict) -> dict[str, str]:
        """Map each API property to a unique field name. A property that needs no change keeps its name."""
        names = {arg: arg for arg in properties if utils.model_field_name(arg) == arg}
        taken = set(names)
        for arg in properties:
            if arg not in names:
                names[arg] = utils.unique_name(utils.model_field_name(arg), taken)
                taken.add(names[arg])
        return names

    def generate_class_properties(self, properties: dict, required: typing.Optional[list] = None) -> str:
        names = self._field_names(properties)
        types = {arg: _json_type(arg_details, use_limits=self.use_limits) for arg, arg_details in properties.items()}
        # Names the class body needs to keep their meaning, e.g. `uuid` in `uuid: uuid.UUID | None = None`.
        # A field with a default is a class attribute, so it would hide the module of the same name.
        type_names = {"pydantic", "typing"}
        for arg_type in types.values():
            type_names.update(re.findall(r"(?<![\w.])[A-Za-z_]\w*\b(?!=)", re.sub(r"'[^']*'", "", arg_type)))

        lines = []
        has_aliases = False

        for arg, arg_details in properties.items():
            arg_type = types[arg]
            # Per OpenAPI, a property is required only if it is listed in `required`.
            # A missing or empty `required` array means every property is optional.
            is_optional = arg not in (required or [])

            default = None
            if "default" in arg_details:
                default = repr(arg_details["default"])
            elif is_optional and not arg_type.startswith("typing.Optional["):
                # Don't wrap a type that already admits None (e.g. `int | None`) in Optional again
                arg_type = arg_type if _admits_null(arg_details) else f"typing.Optional[{arg_type}]"
                default = "None"
            elif arg_type.startswith("typing.Optional["):
                default = "None"

            name = names[arg]
            if name in type_names and (default is not None or name != arg):
                name = utils.unique_name(f"{name}_", set(names.values()))

            if name != arg:
                has_aliases = True
                alias = f"alias={utils.string_literal(arg)}"
                field_arguments = alias if default is None else f"default={default}, {alias}"
                lines.append(f"    {name}: {arg_type} = pydantic.Field({field_arguments})\n")
            elif default is not None:
                lines.append(f"    {name}: {arg_type} = {default}\n")
            else:
                lines.append(f"    {name}: {arg_type}\n")

        if has_aliases:
            lines.append("\n    model_config = pydantic.ConfigDict(populate_by_name=True, serialize_by_alias=True)\n")

        return "".join(lines)

    def _object_properties(self, schema: dict, seen: frozenset[str] = frozenset()) -> tuple[dict, list]:
        """
        The properties and required names of an object schema, with everything it gets from
        `allOf`, at any depth. A later definition of a property replaces an earlier one.
        """
        properties: dict = {}
        required: list = []
        for part in schema.get("allOf") or []:
            if ref := part.get("$ref"):
                if ref in seen:
                    continue
                part_schema, part_seen = utils.get_schema_from_ref(spec=self.spec, ref=ref), seen | {ref}
            else:
                part_schema, part_seen = part, seen
            part_properties, part_required = self._object_properties(part_schema, part_seen)
            properties.update(part_properties)
            required.extend(part_required)
        properties.update(schema.get("properties") or {})
        required.extend(schema.get("required") or [])
        return properties, required

    def generate_input_class(self, schema: dict, func_name: str, input_class: str | None = None) -> None:
        if content := schema.get("content"):
            for encoding, input_schema in content.items():
                class_name = ""
                if ref := input_schema["schema"].get("$ref", False):
                    class_name = utils.class_name_titled(utils.schema_ref(ref))
                elif title := input_schema["schema"].get("title", False):
                    class_name = utils.class_name_titled(title)
                else:
                    class_name = utils.class_name_titled(f"{func_name}_{encoding}")

                if input_class is not None and class_name != input_class:
                    continue

                self.make_schema_class(class_name, schema=input_schema["schema"], inline=True)

    def _create_union_type_alias(
        self,
        schema_key: str,
        schema_options: list[dict],
        discriminator: typing.Optional[str] = None,
    ) -> None:
        union_type = build_union_type_string(schema_options, discriminator=discriminator, use_limits=self.use_limits)
        self.write_type_alias(schema_key, union_type)

    def make_schema_class(self, schema_key: str, schema: dict, inline: bool = False) -> None:
        """
        Write the definition of a schema: a model, an enum, a list model or a type alias.

        `inline` marks the body of a request or response rather than a component. It always gets a
        class, never a plain type, because `response_map` and `data` are matched by class.
        """
        self.write_schema(utils.class_name_titled(schema_key), schema, inline=inline)

    def write_schema(self, schema_key: str, schema: dict, inline: bool = False) -> None:
        """`make_schema_class` for a name that is already the name of a class."""
        if inline:
            self.sources[schema_key] = schema

        if one_of := schema.get("oneOf"):
            discriminator = None
            if disc := schema.get("discriminator"):
                discriminator = disc.get("propertyName")
            self._create_union_type_alias(schema_key, one_of, discriminator=discriminator)
            return

        if any_of := schema.get("anyOf"):
            self._create_union_type_alias(schema_key, any_of)
            return

        if schema.get("type") == "array":
            # Emit a pydantic.RootModel subclass rather than a plain type alias.
            # list[...] is a GenericAlias, not a type, so pydantic rejects it
            # when it appears in response_map: dict[int, type[Any]].  A RootModel
            # subclass is a proper class and satisfies that constraint.
            items_schema = schema.get("items") or {}
            item_type = _json_type(items_schema, use_limits=self.use_limits) if items_schema else "typing.Any"
            item_type = utils.remove_forward_ref_quotes(item_type)
            list_type = f"list[{item_type}]"
            limited_type = limits.with_limits(list_type, schema) if self.use_limits else list_type
            template = self.writer.templates.get_template("schema_root_model.jinja2")
            content = template.render(
                class_name=schema_key,
                inner_type=item_type,
                root_type=limited_type if limited_type != list_type else None,
            )
            self.writer.write_to_schemas(content, output_dir=self.output_dir)
            self.schemas[schema_key] = ""
            return

        if plain_type := value_type(schema, use_limits=self.use_limits):
            if inline:
                self.write_root_model(schema_key, plain_type)
                return
            self.write_type_alias(schema_key, plain_type)
            self.plain_types.add(schema_key)
            return

        if schema.get("enum"):
            self._write_enum_class(schema_key, schema["enum"])
            return

        properties, required = self._with_discriminators(schema_key, *self._object_properties(schema))
        self.write_class(
            schema_key, self.generate_class_properties(properties, required=required), base=self.model_base
        )

    def write_helpers(self) -> None:
        template = self.writer.templates.get_template("schema_helpers.jinja2")
        content = template.render()
        self.writer.write_to_schemas(content, output_dir=self.output_dir)

    def generate_schema_classes(self) -> None:
        if not self.spec.components:
            console.log("No components found in spec, skipping schema generation...")
            return

        if not self.spec.components.schemas:
            console.log("No schemas found in components, skipping schema generation...")
            return

        schema_dicts = {
            schema_key: cicerone_compat.schema_to_dict(schema)
            for schema_key, schema in self.spec.components.schemas.items()
        }
        for schema_key, component_writer in self.component_writers.items():
            schema_dicts[schema_key] = {"oneOf": [{"$ref": name} for name in component_writer.refers_to]}
        # Aliases and array models are evaluated at import time, so define what they reference first
        for schema_key in order_by_eager_refs(schema_dicts):
            if schema_key in self.component_writers:
                self.component_writers[schema_key].write()
            else:
                self.make_schema_class(schema_key=schema_key, schema=schema_dicts[schema_key])
        console.log(f"Generated {len(self.schemas.items())} schemas...")
