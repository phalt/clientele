import ast
import dataclasses
import heapq
import re
import typing

import cicerone
from rich import console as rich_console

from clientele.generators.shared import utils

console = rich_console.Console()

Properties = dict[str, utils.AnySchema]


def _json_type(schema: utils.AnySchema | None, spec: cicerone.OpenAPI) -> str:
    """The type of a value inside a JSON body, where a decimal must be a number."""
    return utils.get_type(schema, spec).replace("decimal.Decimal", "DecimalNumber")


def build_union_type_string(
    members: list[utils.AnySchema], spec: cicerone.OpenAPI, discriminator: typing.Optional[str] = None
) -> str:
    """
    Build a union type string from the members of `oneOf` or `anyOf`.

    Returns "Cat | Dog", or with the name of a discriminator property
    "typing.Annotated[Cat | Dog, pydantic.Field(discriminator='type')]".
    """
    # The union is evaluated at import time, after its members are defined, so names need no quotes
    union_str = utils.union_for_py_ver(
        [utils.remove_forward_ref_quotes(_json_type(member, spec)) for member in members]
    )
    return utils.discriminated_union(union_str, members, discriminator, spec) if discriminator else union_str


# The types whose values aren't JSON objects or arrays
SCALAR_TYPES = (
    utils.DataType.STRING,
    utils.DataType.INTEGER,
    utils.DataType.NUMBER,
    utils.DataType.BOOLEAN,
    utils.DataType.NULL,
)


def value_type(schema: cicerone.Schema, spec: cicerone.OpenAPI) -> typing.Optional[str]:
    """
    The Python type of a schema that a model class can't represent: a scalar, a map
    (`additionalProperties` and no properties of its own), or a schema with no type at all.

    Returns None for everything else, which is generated as a class or a union alias.
    """
    if not schema.ref:
        if schema.enum or schema.all_of or schema.one_of or utils.union_members(schema) or schema.properties:
            return None
        if utils.is_binary(schema):
            # As the body of a response. The runtime reads that as text.
            return "str"
    if schema.ref or schema.has_const or utils.single_type(schema) in SCALAR_TYPES:
        return utils.remove_forward_ref_quotes(_json_type(schema, spec))
    if schema.additional_properties:
        item_type = _json_type(schema.additional_properties, spec)
        return f"dict[str, {utils.remove_forward_ref_quotes(item_type)}]"
    return None if schema.types else "typing.Any"


def _eager_refs(schema: cicerone.Schema, spec: cicerone.OpenAPI) -> set[str]:
    """
    Class names a `oneOf`/`anyOf` alias or `type: array` RootModel needs defined before it.

    These are evaluated at import time, so every component that ends up in the generated
    expression counts. Other components have none: plain classes use forward references and
    `model_rebuild()`, and `allOf` inlines properties.
    """
    if schema.ref:
        expression = value_type(schema, spec) or ""
    elif schema.one_of or utils.union_members(schema):
        expression = build_union_type_string(schema.one_of or utils.union_members(schema), spec)
    elif utils.single_type(schema) == utils.DataType.ARRAY:
        expression = utils.remove_forward_ref_quotes(_json_type(schema.items, spec))
    else:
        expression = value_type(schema, spec) or ""
    return {node.id for node in ast.walk(ast.parse(expression)) if isinstance(node, ast.Name)}


def order_by_eager_refs(eager_refs: dict[str, set[str]]) -> list[str]:
    """
    Order component keys so each alias / array model comes after the classes it needs (see `_eager_refs`).

    Stable: keeps spec order, except that a component moves just after its last eager
    dependency. Components with no eager dependencies keep their relative order, so specs
    that already imported generate the same file. A cycle among eager definitions can't be
    expressed as module-level aliases; it falls back to spec order with a warning.
    """
    keys = list(eager_refs)
    index_by_name: dict[str, list[int]] = {}
    for i, key in enumerate(keys):
        index_by_name.setdefault(utils.class_name_titled(key), []).append(i)

    pending: list[set[int]] = []
    dependents: list[list[int]] = [[] for _ in keys]
    for i, key in enumerate(keys):
        deps = {j for name in eager_refs[key] for j in index_by_name.get(name, [])}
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


def _admits_null(schema: cicerone.Schema) -> bool:
    """True if the schema itself allows null: `type: "null"` or a null member of `anyOf`/`oneOf`."""
    return any(
        isinstance(each, cicerone.Schema) and each.types == [utils.DataType.NULL]
        for each in [schema, *(schema.any_of or schema.one_of)]
    )


@dataclasses.dataclass(frozen=True)
class ComponentWriter:
    """Writes a component that gets another class than its schema usually does."""

    write: typing.Callable[[], None]
    # The class names of the components that must be defined before this one
    refers_to: set[str]


class SchemasGenerator:
    """
    Handles all the content generated in the schemas.py file.
    Shared between api and any future generators.
    """

    spec: cicerone.OpenAPI
    schemas: dict[str, str]
    output_dir: str
    writer: typing.Any
    base_class: typing.Optional[str]

    def __init__(
        self,
        spec: cicerone.OpenAPI,
        output_dir: str,
        writer: typing.Any,
        base_class: typing.Optional[str] = None,
    ) -> None:
        self.spec = spec
        self.schemas = {}
        self.output_dir = output_dir
        self.writer = writer
        # Dotted path (`my_pkg.models.Base`) of a user-supplied base class for generated models.
        # schemas_py.jinja2 imports it as `_ClienteleBase` so it can't clash with a component name.
        self.base_class = base_class
        # Class names that aren't models: enums, and aliases of a plain type (see `value_type`)
        self.plain_types: set[str] = set()
        # The schema of each component and each inline class, by class name
        self.sources: dict[str, typing.Any] = {
            utils.class_name_titled(name): schema for name, schema in spec.components.schemas.items()
        }
        # The components that `make_schema_class` doesn't write, by name
        self.component_writers: dict[str, ComponentWriter] = {}
        self.discriminator_tags = self._collect_discriminator_tags()

    def _collect_discriminator_tags(self) -> dict[str, dict[str, list[str]]]:
        """
        Find the discriminator values of each component used in a discriminated union, as
        `{class name: {property name: [values]}}`.

        In OpenAPI the values can be in the union's `mapping`, or be the component names, while the
        component itself only says `type: string`. pydantic needs a `Literal` there, so the
        component's class is generated with these values.
        """
        tags: dict[str, dict[str, list[str]]] = {}
        # Components first, so that a component's own union gives the order of the values
        nodes = sorted(self.spec.walk(), key=lambda found: not found[0].startswith("#/components/"))
        for _, node in nodes:
            if not isinstance(node, cicerone.Schema) or not node.discriminator:
                continue
            # A mapping value is a reference, or the name of a component
            mapping = {
                tag: utils.component_class(target, self.spec) or utils.class_name_titled(target)
                for tag, target in node.discriminator.mapping.items()
            }
            for member in node.one_of if utils.discriminated_components(node.one_of, self.spec) else []:
                ref = typing.cast(cicerone.Schema, member).ref or ""
                class_name = utils.component_class(ref, self.spec) or ""
                component = self.spec.component_name(ref) or ("", "")
                values = [tag for tag, target in mapping.items() if target == class_name] or [component[1]]
                known = tags.setdefault(class_name, {}).setdefault(node.discriminator.property_name, [])
                known.extend(value for value in values if value not in known)
        return tags

    def _with_discriminators(self, class_name: str, properties: Properties, required: list) -> tuple[Properties, list]:
        """Make a union member's discriminator property a required `Literal`, as pydantic needs."""
        for name, values in self.discriminator_tags.get(class_name, {}).items():
            definition = utils.usable_schema(properties.get(name), self.spec)
            if definition.ref or not (definition.has_const or definition.enum):
                definition = cicerone.Schema.model_validate({"type": "string", "enum": values})
            else:
                # Without `nullable`
                keep = {
                    key: value for key, value in definition.to_dict().items() if key in ("const", "enum", "default")
                }
                definition = cicerone.Schema.model_validate(keep)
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
    def _field_names(properties: Properties) -> dict[str, str]:
        """Map each API property to a unique field name. A property that needs no change keeps its name."""
        names = {arg: arg for arg in properties if utils.model_field_name(arg) == arg}
        taken = set(names)
        for arg in properties:
            if arg not in names:
                names[arg] = utils.unique_name(utils.model_field_name(arg), taken)
                taken.add(names[arg])
        return names

    def generate_class_properties(self, properties: Properties, required: typing.Optional[list] = None) -> str:
        names = self._field_names(properties)
        types = {arg: _json_type(arg_details, self.spec) for arg, arg_details in properties.items()}
        # Names the class body needs to keep their meaning, e.g. `uuid` in `uuid: uuid.UUID | None = None`.
        # A field with a default is a class attribute, so it would hide the module of the same name.
        type_names = {"pydantic", "typing"}
        for arg_type in types.values():
            type_names.update(re.findall(r"(?<![\w.])[A-Za-z_]\w*", re.sub(r"'[^']*'", "", arg_type)))

        lines = []
        has_aliases = False

        for arg in properties:
            arg_details = utils.usable_schema(properties[arg], self.spec)
            arg_type = types[arg]
            # Per OpenAPI, a property is required only if it is listed in `required`.
            # A missing or empty `required` array means every property is optional.
            is_optional = arg not in (required or [])

            default = None
            if utils.has_usable_default(arg_details):
                default = repr(arg_details.default)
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

    def _object_properties(
        self, schema: utils.AnySchema, seen: frozenset[str] = frozenset()
    ) -> tuple[Properties, list[str]]:
        """
        The properties and required names of an object schema, with everything it gets from
        `allOf`, at any depth. A later definition of a property replaces an earlier one.
        """
        if isinstance(schema, bool):
            return {}, []
        properties: Properties = {}
        required: list[str] = []
        parts = schema.all_of
        if schema.ref and self.spec.openapi.startswith("3.0"):
            # OpenAPI 3.0 ignores the keywords next to a reference
            schema = cicerone.Schema.model_validate({"$ref": schema.ref})
        if schema.ref and schema.ref not in seen:
            seen |= {schema.ref}
            parts = [utils.follow(schema, self.spec)]
        for part in parts:
            part_properties, part_required = self._object_properties(part, seen)
            properties.update(part_properties)
            required.extend(part_required)
        properties.update(schema.properties)
        required.extend(schema.required)
        return properties, required

    def generate_input_class(self, request_body: cicerone.RequestBody, func_name: str, input_class: str) -> None:
        for encoding, content in request_body.content.items():
            schema = utils.usable_schema(content.schema_, self.spec)
            if self.input_class_name(schema, func_name, encoding) == input_class:
                self.make_schema_class(input_class, schema=schema, inline=True)

    def input_class_name(self, schema: cicerone.Schema, func_name: str, encoding: str) -> str:
        return utils.component_class(schema.ref, self.spec) or utils.class_name_titled(
            schema.title or f"{func_name}_{encoding}"
        )

    def _create_union_type_alias(
        self,
        schema_key: str,
        members: list[utils.AnySchema],
        discriminator: typing.Optional[str] = None,
    ) -> None:
        self.write_type_alias(schema_key, build_union_type_string(members, self.spec, discriminator=discriminator))

    def make_schema_class(self, schema_key: str, schema: cicerone.Schema, inline: bool = False) -> None:
        """
        Write the definition of a schema: a model, an enum, a list model or a type alias.

        `inline` marks the body of a request or response rather than a component. It always gets a
        class, never a plain type, because `response_map` and `data` are matched by class.
        """
        self.write_schema(utils.class_name_titled(schema_key), schema, inline=inline)

    def write_schema(self, schema_key: str, schema: cicerone.Schema, inline: bool = False) -> None:
        """`make_schema_class` for a name that is already the name of a class."""
        if inline:
            self.sources[schema_key] = schema

        if not schema.ref and schema.one_of:
            discriminator = schema.discriminator.property_name if schema.discriminator else None
            self._create_union_type_alias(schema_key, schema.one_of, discriminator=discriminator)
            return

        if not schema.ref and (members := utils.union_members(schema)):
            self._create_union_type_alias(schema_key, members)
            return

        if not schema.ref and utils.single_type(schema) == utils.DataType.ARRAY:
            # Emit a pydantic.RootModel subclass rather than a plain type alias.
            # list[...] is a GenericAlias, not a type, so pydantic rejects it
            # when it appears in response_map: dict[int, type[Any]].  A RootModel
            # subclass is a proper class and satisfies that constraint.
            item_type = utils.remove_forward_ref_quotes(_json_type(schema.items, self.spec))
            template = self.writer.templates.get_template("schema_root_model.jinja2")
            content = template.render(class_name=schema_key, inner_type=item_type)
            self.writer.write_to_schemas(content, output_dir=self.output_dir)
            self.schemas[schema_key] = ""
            return

        if plain_type := value_type(schema, self.spec):
            if inline:
                self.write_root_model(schema_key, plain_type)
                return
            self.write_type_alias(schema_key, plain_type)
            self.plain_types.add(schema_key)
            return

        if schema.enum:
            self._write_enum_class(schema_key, schema.enum)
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
        if not self.spec.components.schemas:
            console.log("No schemas found in components, skipping schema generation...")
            return

        components = {
            schema_key: utils.usable_schema(schema, self.spec)
            for schema_key, schema in self.spec.components.schemas.items()
        }
        # Aliases and array models are evaluated at import time, so define what they reference first
        eager_refs = {
            schema_key: self.component_writers[schema_key].refers_to
            if schema_key in self.component_writers
            else _eager_refs(schema, self.spec)
            for schema_key, schema in components.items()
        }
        for schema_key in order_by_eager_refs(eager_refs):
            if schema_key in self.component_writers:
                self.component_writers[schema_key].write()
            else:
                self.make_schema_class(schema_key=schema_key, schema=components[schema_key])
        console.log(f"Generated {len(self.schemas.items())} schemas...")
